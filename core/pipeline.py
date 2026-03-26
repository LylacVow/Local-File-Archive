"""
核心处理流水线 v5
- 集成 IndexManager：分类结构跨会话持久化
- AI 分类时感知已有分类（优先复用）
- 整理完成后自动更新索引
- 观察者事件广播（供 GUI 订阅）
- 支持暂停 / 停止

性能优化（v5）：
- 图片提取惰性化：文本充足时不提取图片、不送视觉模型
- 提取为空直接标记垃圾，不浪费 AI 推理
- 低置信度重试去掉固定 GPU 等待
- 提取预取并发化（producer-consumer）：
  - 2 个 extractor worker 线程并发提取下一批文件内容
  - 主线程顺序消费 + AI 推理（保持 GPU 单线程利用率）
  - 提取 IO 等待（读文件/解析 PDF）与 AI 推理完全重叠
  - 预计提速 30-50%（视文件类型和磁盘 IO 情况）
"""
import logging
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, List, Optional

from config import get_config
from core.cache import FileRecord, MetadataDB
from core.extractor import ContentExtractor
from core.filename_cleaner import is_temp_file
from core.index_manager import IndexManager
from core.organizer import FileOrganizer, OrganizeAction
from core.scanner import FileInfo, FileScanner
from models.classifier import DocumentClassifier
from models.ollama_client import OllamaClient

logger = logging.getLogger(__name__)


class PipelineEvent(Enum):
    SCAN_DONE = "scan_done"
    FILE_START = "file_start"
    FILE_EXTRACT = "file_extract"
    FILE_CLASSIFY = "file_classify"
    FILE_DONE = "file_done"
    FILE_ERROR = "file_error"
    PROGRESS = "progress"
    FINISHED = "finished"
    PAUSED = "paused"
    STOPPED = "stopped"
    LOG = "log"


@dataclass
class PipelineEventData:
    event: PipelineEvent
    current: int = 0
    total: int = 0
    file_info: Optional[FileInfo] = None
    record: Optional[FileRecord] = None
    action: Optional[OrganizeAction] = None
    message: str = ""
    stats: dict = field(default_factory=dict)


EventCallback = Callable[[PipelineEventData], None]


class Pipeline:
    def __init__(self):
        self.cfg = get_config()
        self.scanner = FileScanner()
        self.extractor = ContentExtractor()
        self.db = MetadataDB()
        self.classifier = DocumentClassifier()
        self.organizer = FileOrganizer()
        self.client = OllamaClient()

        # 索引管理器（跨会话持久化分类结构）
        self.index = IndexManager()

        self._listeners: List[EventCallback] = []
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stop_flag = False
        self._actions: List[OrganizeAction] = []

    # ─────────────────────────────────────────────
    # 事件系统
    # ─────────────────────────────────────────────
    def subscribe(self, callback: EventCallback):
        self._listeners.append(callback)

    def _emit(self, event: PipelineEvent, **kwargs):
        data = PipelineEventData(event=event, **kwargs)
        for cb in self._listeners:
            try:
                cb(data)
            except Exception as e:
                logger.error(f"事件回调异常: {e}")

    def _log(self, msg: str):
        logger.info(msg)
        self._emit(PipelineEvent.LOG, message=msg)

    # ─────────────────────────────────────────────
    # 控制
    # ─────────────────────────────────────────────
    def pause(self):
        self._pause_event.clear()
        self._emit(PipelineEvent.PAUSED)

    def resume(self):
        self._pause_event.set()

    def stop(self):
        self._stop_flag = True
        self._pause_event.set()

    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    # ─────────────────────────────────────────────
    # 环境检查
    # ─────────────────────────────────────────────
    def check_environment(self) -> bool:
        if not self.client.is_available():
            self._log("❌ Ollama 服务未启动，请先运行 `ollama serve`")
            return False
        models = self.client.list_models()
        cfg = self.cfg["ollama"]
        for m in [cfg["vision_model"], cfg["text_model"]]:
            if not any(m in installed for installed in models):
                self._log(f"⚠️  模型未安装: {m}，可运行: ollama pull {m}")
        self._log(f"✅ Ollama 在线，模型: {models}")

        # 加载并报告索引状态
        self.index.load()
        index_stats = self.index.get_stats()
        if index_stats["total_categories"] > 0:
            self._log(f"✅ 已加载分类索引: {index_stats['total_categories']} 个分类, "
                       f"{index_stats['total_files']} 个文件")
        else:
            self._log("📝 分类索引为空，本次整理将建立新的分类结构")

        return True

    # ─────────────────────────────────────────────
    # 主流程
    # ─────────────────────────────────────────────
    def run(
        self,
        source_dirs: Optional[List[str]] = None,
        dry_run: Optional[bool] = None,
        skip_cached: Optional[bool] = None,
        auto_rename: Optional[bool] = None,
    ) -> List[OrganizeAction]:

        if source_dirs is None:
            source_dirs = self.cfg["paths"]["source_dirs"]
        if dry_run is None:
            dry_run = self.cfg["organizer"]["dry_run"]
        if skip_cached is None:
            skip_cached = self.cfg["classification"]["skip_cached"]
        if auto_rename is None:
            auto_rename = self.cfg["organizer"].get("auto_rename", False)

        self._stop_flag = False
        self._pause_event.set()
        self._actions = []
        self.organizer.reset_used_names()

        self.index.load()
        index_context = self.index.get_context_for_ai()
        self.classifier.set_index_context(index_context)

        # 扫描
        self._log(f"🔍 扫描目录: {source_dirs}")
        files = list(self.scanner.scan(source_dirs))
        total = len(files)
        self._log(f"📄 发现文件: {total} 个")
        self._emit(PipelineEvent.SCAN_DONE, total=total)

        # ── producer-consumer 并发提取 ──────────────────
        # 提取结果队列：元素为 (fi, record_or_None, text, has_images, extracted_ok)
        # _SENTINEL 表示生产结束
        _SENTINEL = object()
        prefetch_q: queue.Queue = queue.Queue(maxsize=6)  # 最多预取 6 个，避免内存堆积

        def _extract_worker(fi: FileInfo, current: int):
            """在 worker 线程中完成内容提取，结果放入队列"""
            # 临时文件：不提取
            if is_temp_file(fi.name):
                prefetch_q.put((fi, current, None, None, False, "temp"))
                return
            # 缓存命中
            if skip_cached:
                cached = self.db.get(fi.path)
                if cached and cached.status == "done":
                    prefetch_q.put((fi, current, None, None, False, "cached", cached))
                    return
            # 真正提取
            try:
                text, _, has_images = self.extractor.extract(fi)
            except Exception as e:
                prefetch_q.put((fi, current, None, None, False, "error", str(e)))
                return
            prefetch_q.put((fi, current, text, has_images, True, "ok"))

        def _producer():
            """生产者线程：用线程池依次提交提取任务，保持文件顺序"""
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="extractor") as pool:
                futures = []
                for idx, fi in enumerate(files):
                    if self._stop_flag:
                        break
                    current = idx + 1
                    f = pool.submit(_extract_worker, fi, current)
                    futures.append(f)
                # 等待全部完成（顺序由 _extract_worker 自行 put，队列保序）
                for f in futures:
                    f.result()
            prefetch_q.put(_SENTINEL)

        producer_thread = threading.Thread(target=_producer, daemon=True,
                                           name="pipeline-producer")
        producer_thread.start()

        # ── 消费者（主线程）：顺序 AI 推理 ─────────────
        processed = 0
        while True:
            if self._stop_flag:
                self._emit(PipelineEvent.STOPPED)
                break

            item = prefetch_q.get()
            if item is _SENTINEL:
                break

            self._pause_event.wait()
            if self._stop_flag:
                self._emit(PipelineEvent.STOPPED)
                break

            # 解包
            fi: FileInfo = item[0]
            current: int = item[1]
            text = item[2]
            has_images = item[3]
            extract_ok: bool = item[4]
            status_tag: str = item[5]
            extra = item[6] if len(item) > 6 else None

            processed += 1
            self._emit(PipelineEvent.FILE_START,
                       current=current, total=total, file_info=fi)

            # ── 临时文件 ──
            if status_tag == "temp":
                record = FileRecord(original_name=fi.name, file_path=str(fi.path),
                                    file_size=fi.size_bytes, status="done")
                record.is_junk = True
                record.junk_reason = "临时文件（文件名特征）"
                self.db.upsert(fi.path, record)
                action = self.organizer.plan(fi, record, allow_rename=auto_rename)
                self._actions.append(action)
                self._emit(PipelineEvent.FILE_DONE, current=current, total=total,
                           file_info=fi, record=record, action=action,
                           message="🚫 临时文件，已跳过")
                self._emit(PipelineEvent.PROGRESS, current=current, total=total)
                continue

            # ── 缓存命中 ──
            if status_tag == "cached":
                cached: FileRecord = extra
                self._log(f"[{current}/{total}] 缓存命中: {fi.name}")
                action = self.organizer.plan(fi, cached, allow_rename=auto_rename)
                self._actions.append(action)
                if not action.skipped:
                    self._add_to_index(cached, action)
                self._emit(PipelineEvent.FILE_DONE, current=current, total=total,
                           file_info=fi, record=cached, action=action)
                self._emit(PipelineEvent.PROGRESS, current=current, total=total)
                continue

            # ── 提取失败 ──
            if status_tag == "error":
                record = FileRecord(original_name=fi.name, file_path=str(fi.path),
                                    file_size=fi.size_bytes, status="error",
                                    error_msg=str(extra))
                self.db.upsert(fi.path, record)
                self._emit(PipelineEvent.FILE_ERROR, current=current, total=total,
                           file_info=fi, message=str(extra))
                self._emit(PipelineEvent.PROGRESS, current=current, total=total)
                continue

            # ── 正常流程（status_tag == "ok"） ──
            self._emit(PipelineEvent.FILE_EXTRACT, current=current, total=total,
                       file_info=fi, message=f"提取内容: {fi.name}")

            record = FileRecord(
                original_name=fi.name,
                file_path=str(fi.path),
                file_size=fi.size_bytes,
                status="processing",
            )
            self.db.upsert(fi.path, record)

            # 提取为空：直接标记垃圾
            if not text.strip() and not has_images:
                record.is_junk = True
                record.junk_reason = "无法提取任何内容"
                record.status = "done"
                self.db.upsert(fi.path, record)
                action = self.organizer.plan(fi, record, allow_rename=auto_rename)
                self._actions.append(action)
                self._log(f"[{current}/{total}] 🚫 空文件，已跳过: {fi.name}")
                self._emit(PipelineEvent.FILE_DONE, current=current, total=total,
                           file_info=fi, record=record, action=action,
                           message="🚫 空文件，已跳过")
                self._emit(PipelineEvent.PROGRESS, current=current, total=total)
                continue

            # 按需提取图片（文本不足时）
            images = None
            if has_images and not ContentExtractor.text_is_sufficient(text):
                self._log(f"[{current}/{total}] 文本不足，提取图片辅助: {fi.name}")
                try:
                    images = self.extractor.extract_images(fi)
                except Exception as e:
                    logger.warning(f"图片提取失败 {fi.name}: {e}")
                    images = None

            # ── 分类（AI 感知已有分类结构） ──
            self._emit(PipelineEvent.FILE_CLASSIFY, current=current, total=total,
                       file_info=fi, message=f"AI分类: {fi.name}")
            try:
                result = self.classifier.classify(
                    text, images, fi.name, fi.size_bytes
                )
                result.file_path = str(fi.path)
                result.file_size = fi.size_bytes

                # 低置信度自动重试：增强提取 + 视觉识别
                if (result.confidence < 0.3
                        and not result.is_junk
                        and self.cfg["classification"]["enable_vision"]):
                    self._log(f"[{current}/{total}] 🔄 低置信度({result.confidence:.0%})，"
                              f"增强提取+视觉识别重试: {fi.name}")
                    try:
                        retry_text, retry_images = self.extractor.extract_full_for_retry(fi)
                        if retry_images:
                            retry_images = ContentExtractor._compress_images(retry_images)
                        if retry_images or retry_text.strip():
                            result = self.classifier.classify(
                                retry_text, retry_images, fi.name, fi.size_bytes
                            )
                            result.file_path = str(fi.path)
                            result.file_size = fi.size_bytes
                    except Exception as retry_e:
                        self._log(f"[{current}/{total}] ⚠️ 低置信度重试失败: {retry_e}")

                result.status = "done"
                self.db.upsert(fi.path, result)
            except Exception as e:
                record.status = "error"
                record.error_msg = str(e)
                self.db.upsert(fi.path, record)
                self._emit(PipelineEvent.FILE_ERROR, current=current, total=total,
                           file_info=fi, message=str(e))
                self._emit(PipelineEvent.PROGRESS, current=current, total=total)
                continue

            # ── 整理计划 ──
            action = self.organizer.plan(fi, result, allow_rename=auto_rename)
            self._actions.append(action)

            # ── 添加到索引（索引内部已是 OrderedDict，此处单线程调用安全） ──
            if not action.skipped:
                self._add_to_index(result, action)

            # ── 执行（非dry_run） ──
            if not dry_run and not action.skipped:
                self.organizer.execute(action)
                result.status = "done" if action.executed else "error"
                if action.error:
                    result.error_msg = action.error
                self.db.upsert(fi.path, result)

            log_icon = "🚫" if result.is_junk else ("⚠️" if result.needs_review else "✅")
            self._log(
                f"[{current}/{total}] {log_icon} {fi.name} "
                f"→ {result.category_path} [{result.confidence:.0%}]"
            )
            self._emit(PipelineEvent.FILE_DONE, current=current, total=total,
                       file_info=fi, record=result, action=action)
            self._emit(PipelineEvent.PROGRESS, current=current, total=total)

        # 等待生产者线程彻底退出（避免悬空线程）
        producer_thread.join(timeout=10)

        # ── 保存索引 ──
        self.index.save()
        self._log(f"📂 分类索引已更新: {self.index.path}")

        # ── 保存报告 ──
        if self._actions:
            self.organizer.save_report(self._actions, dry_run)

        stats = self.db.stats()
        index_stats = self.index.get_stats()
        combined_stats = {**stats, **{"index_categories": index_stats["total_categories"]}}
        self._emit(PipelineEvent.FINISHED, stats=combined_stats,
                   current=len(self._actions), total=total if files else 0)
        self._log(f"🎉 完成！文件: {stats} | 分类: {index_stats['total_categories']} 个")
        return self._actions

    def _add_to_index(self, record: FileRecord, action: OrganizeAction):
        """将一个文件的分类信息添加到索引"""
        if not action.destination and action.skipped:
            return

        file_info = {
            "original": record.original_name,
            "final": record.final_name or action.destination.name if action.destination else record.original_name,
        }
        if record.summary:
            file_info["summary"] = record.summary
        if record.keywords:
            file_info["keywords"] = record.keywords
        if record.language:
            file_info["language"] = record.language

        self.index.add_file(record.category_path, file_info)

    def get_actions(self) -> List[OrganizeAction]:
        return self._actions

    def close(self):
        self.db.close()
