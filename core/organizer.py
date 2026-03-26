"""
文件整理执行器 v3
- 完全基于 AI 输出的分类路径（不再依赖预设分类列表）
- 支持垃圾过滤（不迁移，只记录）
- 文件名净化 + AI建议名
- 重名自动处理
- dry-run 预览
- 延迟创建目录（首个文件归入时才创建）
"""
import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Set

from config import get_config
from core.cache import FileRecord
from core.filename_cleaner import (
    clean_filename, is_garbled, is_temp_file, make_final_name
)
from core.scanner import FileInfo

logger = logging.getLogger(__name__)


@dataclass
class OrganizeAction:
    source: Path
    destination: Optional[Path]   # None = 不迁移（垃圾/待确认）
    record: FileRecord
    action_type: str               # copy / move / skip_junk / skip_review
    executed: bool = False
    error: Optional[str] = None

    @property
    def skipped(self) -> bool:
        return self.action_type.startswith("skip")

    def to_dict(self) -> dict:
        return {
            "source": str(self.source),
            "destination": str(self.destination) if self.destination else None,
            "category": self.record.category_path,
            "final_name": self.record.final_name,
            "confidence": round(self.record.confidence, 3),
            "is_junk": self.record.is_junk,
            "junk_reason": self.record.junk_reason,
            "needs_review": self.record.needs_review,
            "action": self.action_type,
            "executed": self.executed,
            "error": self.error,
        }


class FileOrganizer:
    def __init__(self):
        cfg = get_config()
        self.output_root = Path(cfg["paths"]["output_dir"])
        self.mode = cfg["organizer"]["mode"]
        log_file_str = cfg["paths"].get("log_file", "")
        if not log_file_str:
            self.log_path = Path(__file__).parent.parent / "logs" / "fileai.log"
        else:
            self.log_path = Path(log_file_str)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # 已使用的目标文件名（按目录分组，避免重名）
        self._used_names: dict[str, Set[str]] = {}

    def plan(self, file_info: FileInfo, record: FileRecord,
             allow_rename: bool = True) -> OrganizeAction:
        """生成整理计划（不执行）"""

        # 1. 垃圾文件 → 跳过
        if record.is_junk or is_temp_file(file_info.name):
            if not record.is_junk:
                record.is_junk = True
                record.junk_reason = "临时文件（文件名特征）"
            return OrganizeAction(
                source=file_info.path,
                destination=None,
                record=record,
                action_type="skip_junk",
            )

        # 2. 计算目标目录
        dest_dir = self.output_root / record.category_path

        # 3. 文件名净化
        ext = file_info.extension
        stem = file_info.stem
        clean_stem = clean_filename(stem)

        # 如果净化后仍是乱码，用AI建议名
        suggested = record.suggested_name or ""
        if suggested:
            # 同样净化AI建议名
            suggested = clean_filename(suggested.replace(ext, "").strip())

        # 获取该目录下已用名字集合
        dir_key = str(dest_dir)
        if dir_key not in self._used_names:
            # 初始化时扫描目标目录已有文件
            self._used_names[dir_key] = set()
            if dest_dir.exists():
                self._used_names[dir_key] = {
                    f.name for f in dest_dir.iterdir() if f.is_file()
                }

        final_name = make_final_name(
            original_name=file_info.name,
            clean_stem=clean_stem,
            suggested_stem=suggested,
            ext=ext,
            existing_names=self._used_names[dir_key],
            allow_rename=allow_rename,
        )
        self._used_names[dir_key].add(final_name)

        # 填充 record 字段
        record.clean_name = clean_stem
        record.final_name = final_name

        dest = dest_dir / final_name

        # 低置信度 → 建议人工确认，但仍规划迁移路径
        action_type = self.mode  # copy / move

        return OrganizeAction(
            source=file_info.path,
            destination=dest,
            record=record,
            action_type=action_type,
        )

    def execute(self, action: OrganizeAction) -> bool:
        """执行单个动作"""
        if action.skipped or action.destination is None:
            return True  # 跳过类不需要执行

        try:
            action.destination.parent.mkdir(parents=True, exist_ok=True)
            if action.action_type == "copy":
                shutil.copy2(str(action.source), str(action.destination))
            else:
                shutil.move(str(action.source), str(action.destination))
            action.executed = True
            logger.info(f"✓ {action.source.name} → {action.destination}")
            return True
        except Exception as e:
            action.error = str(e)
            logger.error(f"✗ 整理失败 {action.source}: {e}")
            return False

    def save_report(self, actions: List[OrganizeAction], dry_run: bool) -> Path:
        """保存整理报告"""
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_dir = self.log_path.parent
        txt_path = report_dir / f"report_{ts}.txt"

        total = len(actions)
        done = sum(1 for a in actions if a.executed)
        junk = sum(1 for a in actions if a.record.is_junk)
        review = sum(1 for a in actions if a.record.needs_review and not a.record.is_junk)
        renamed = sum(
            1 for a in actions
            if not a.skipped and a.record.final_name != a.source.name
        )

        lines = [
            f"Local File Archive 整理报告  {'[预览]' if dry_run else '[已执行]'}",
            f"时间: {ts}  |  总文件: {total}  |  迁移: {done}  |  "
            f"垃圾跳过: {junk}  |  待确认: {review}  |  重命名: {renamed}",
            "=" * 70,
        ]

        normal = [a for a in actions if not a.skipped]
        junk_list = [a for a in actions if a.record.is_junk]

        lines.append(f"\n✅ 迁移文件 ({len(normal)}):")
        for a in normal:
            mark = "✓" if a.executed else ("·" if dry_run else "✗")
            rename_note = f" → {a.record.final_name}" if a.record.final_name != a.source.name else ""
            review_note = " ⚠️待确认" if a.record.needs_review else ""
            lines.append(
                f"  {mark} [{a.record.confidence:.0%}] {a.source.name}{rename_note}{review_note}"
            )
            lines.append(f"       📁 {a.record.category_path}")
            if a.record.summary:
                lines.append(f"       📝 {a.record.summary[:80]}...")

        if junk_list:
            lines.append(f"\n🚫 垃圾文件（已跳过，未删除）({len(junk_list)}):")
            for a in junk_list:
                lines.append(f"  - {a.source.name}  [{a.record.junk_reason}]")

        with open(txt_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        logger.info(f"报告已保存: {txt_path}")
        return txt_path

    def reset_used_names(self):
        self._used_names.clear()
