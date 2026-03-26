"""
分类索引管理器
- 持久化的分类目录索引（index.yaml）
- 支持增量更新：每次整理在前一次基础上合并
- 支持分类复用：AI优先使用已有分类路径
- 索引与实际目录结构完全对应
"""
import logging
import re
import yaml
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set

from config import get_config

logger = logging.getLogger(__name__)


class IndexManager:
    """管理分类目录索引的读写和增量更新"""

    def __init__(self, index_path: Optional[str] = None):
        cfg = get_config()
        if index_path:
            self._path = Path(index_path)
        else:
            # 默认索引放在输出目录下
            self._path = Path(cfg["paths"]["output_dir"]) / "index.yaml"
        self._data: OrderedDict = OrderedDict()
        self._dirty = False
        self._all_paths: Set[str] = set()  # 所有已存在的分类路径
        self._dup_cache: Optional[List[List[str]]] = None  # 懒计算的重复路径缓存

    @property
    def path(self) -> Path:
        return self._path

    @property
    def exists(self) -> bool:
        return self._path.exists()

    # ─────────────────────────────────────────────
    # 读写
    # ─────────────────────────────────────────────

    def load(self) -> OrderedDict:
        """加载索引文件"""
        if not self._path.exists():
            self._data = self._empty_index()
            self._rebuild_all_paths()
            return self._data

        try:
            with open(self._path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
            # 恢复有序
            self._data = OrderedDict()
            meta = raw.get("_meta", {})
            self._data["_meta"] = {
                "generated_at": meta.get("generated_at", ""),
                "last_updated": meta.get("last_updated", ""),
                "total_files": meta.get("total_files", 0),
                "total_categories": meta.get("total_categories", 0),
                "version": meta.get("version", 1),
            }
            # 加载 categories
            cats = raw.get("categories", {})
            if isinstance(cats, dict):
                self._data["categories"] = self._ordered_from_dict(cats)
            else:
                self._data["categories"] = OrderedDict()
            self._rebuild_all_paths()
            logger.info(f"索引加载完成: {self._path}")
            return self._data
        except Exception as e:
            logger.error(f"索引加载失败: {e}")
            self._data = self._empty_index()
            self._rebuild_all_paths()
            return self._data

    @staticmethod
    def _to_plain_dict(obj):
        """递归将 OrderedDict 转为普通 dict（确保 YAML 兼容）"""
        if isinstance(obj, OrderedDict):
            return {k: IndexManager._to_plain_dict(v) for k, v in obj.items()}
        elif isinstance(obj, dict):
            return {k: IndexManager._to_plain_dict(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [IndexManager._to_plain_dict(v) for v in obj]
        return obj

    def save(self):
        """保存索引到文件"""
        if not self._dirty:
            return
        now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        meta = self._data.setdefault("_meta", {})
        meta["last_updated"] = now
        meta["total_files"] = self._count_files(self._data.get("categories", {}))
        meta["total_categories"] = len(self._all_paths)

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            # 递归转为普通 dict，避免 YAML 写入 Python 特有 tag
            plain = self._to_plain_dict(self._data)
            yaml.dump(
                plain,
                f,
                default_flow_style=False,
                allow_unicode=True,
                sort_keys=False,
                width=120,
            )
        self._dirty = False
        logger.info(f"索引已保存: {self._path}（{meta['total_files']} 文件, "
                     f"{meta['total_categories']} 分类）")

    # ─────────────────────────────────────────────
    # 查询
    # ─────────────────────────────────────────────

    def get_all_paths(self) -> Set[str]:
        """获取所有已存在的分类路径（含所有层级）"""
        return self._all_paths

    def get_leaf_paths(self) -> Set[str]:
        """获取所有叶子分类路径（实际存放文件的最低层级）"""
        leaves = set()
        self._collect_leaves(self._data.get("categories", {}), "", leaves)
        return leaves

    def get_existing_paths_at_level(self, level: int) -> List[str]:
        """获取指定层级的所有分类路径"""
        results = []
        self._collect_at_level(self._data.get("categories", {}), "", 1, level, results)
        return results

    def find_similar_paths(self, target_path: str, top_n: int = 10) -> List[str]:
        """查找与目标路径最相似的已有分类路径（用于AI参考）

        匹配逻辑：
        1. 完全匹配的路径前缀越长，相似度越高
        2. 共享的层级节点越多，相似度越高
        """
        if not self._all_paths or not target_path:
            return []

        target_parts = target_path.strip("/").split("/")
        scored = []
        for existing in self._all_paths:
            if existing == target_path:
                scored.append((existing, 999))  # 完全一致
                continue
            exist_parts = existing.strip("/").split("/")
            # 计算共同前缀层级数
            common = 0
            for i in range(min(len(target_parts), len(exist_parts))):
                if target_parts[i] == exist_parts[i]:
                    common += 1
                else:
                    break
            if common > 0:
                scored.append((existing, common))

        scored.sort(key=lambda x: -x[1])
        return [p for p, s in scored[:top_n]]

    def get_category_files(self, category_path: str) -> List[dict]:
        """获取某分类路径下的所有文件记录"""
        parts = category_path.strip("/").split("/")
        node = self._data.get("categories", {})
        for part in parts:
            if isinstance(node, dict):
                node = node.get(part)
            else:
                return []
        if isinstance(node, dict):
            return node.get("_files", [])
        return []

    def search_files(self, keyword: str) -> List[dict]:
        """按关键词搜索文件（搜索文件名和摘要）"""
        results = []
        keyword = keyword.lower()
        self._search_recursive(
            self._data.get("categories", {}), "", keyword, results
        )
        return results

    def get_stats(self) -> dict:
        """获取索引统计信息"""
        cats = self._data.get("categories", {})
        return {
            "total_files": self._count_files(cats),
            "total_categories": len(self._all_paths),
            "leaf_categories": len(self.get_leaf_paths()),
            "index_path": str(self._path),
        }

    # ─────────────────────────────────────────────
    # 增量更新
    # ─────────────────────────────────────────────

    def add_file(self, category_path: str, file_info: dict):
        """添加一个文件到索引中（分类路径不存在则自动创建）

        Args:
            category_path: 如 "技术/电磁学与微波/计算电磁学/有限元法"
            file_info: 文件信息字典，包含：
                - original: 原始文件名
                - final: 最终文件名
                - summary: 摘要（可选）
                - keywords: 关键词列表（可选）
        """
        parts = category_path.strip("/").split("/")
        cats = self._data.setdefault("categories", OrderedDict())

        # 逐层创建/获取节点
        node = cats
        for part in parts:
            if part not in node or not isinstance(node[part], OrderedDict):
                node[part] = OrderedDict()
            node = node[part]
            self._all_paths.add("/".join(parts[: parts.index(part) + 1]))

        # 确保 _all_paths 包含完整路径
        for i in range(1, len(parts) + 1):
            self._all_paths.add("/".join(parts[:i]))

        # 添加文件
        files = node.setdefault("_files", [])
        files.append(file_info)
        self._dirty = True
        self._dup_cache = None  # 索引变更，使重复缓存失效

    def merge_new_path(self, category_path: str):
        """仅注册新分类路径（不添加文件），用于AI探索新分类时"""
        parts = category_path.strip("/").split("/")
        cats = self._data.setdefault("categories", OrderedDict())

        node = cats
        for part in parts:
            if part not in node or not isinstance(node[part], OrderedDict):
                node[part] = OrderedDict()
            node = node[part]
            self._all_paths.add("/".join(parts[: parts.index(part) + 1]))

        for i in range(1, len(parts) + 1):
            self._all_paths.add("/".join(parts[:i]))
        self._dirty = True
        self._dup_cache = None  # 索引变更，使重复缓存失效

    def remove_file(self, category_path: str, final_name: str) -> bool:
        """从索引中移除一个文件记录"""
        parts = category_path.strip("/").split("/")
        node = self._data.get("categories", {})
        for part in parts:
            if isinstance(node, dict):
                node = node.get(part)
            else:
                return False

        if not isinstance(node, dict):
            return False

        files = node.get("_files", [])
        new_files = [f for f in files if f.get("final") != final_name]
        if len(new_files) < len(files):
            node["_files"] = new_files
            self._dirty = True
            return True
        return False

    # ─────────────────────────────────────────────
    # 为AI生成上下文（已有分类的紧凑表示）
    # ─────────────────────────────────────────────

    def get_context_for_ai(self, max_items: int = 60) -> str:
        """生成给AI看的已有分类树摘要，用于"优先复用已有分类"

        在路径列表后附加同级相似路径的警告，提示 AI 不要重复创建变体。

        Returns:
            格式化的分类路径列表 + 相似路径警告
        """
        paths = sorted(self._all_paths)

        if not paths:
            return "尚未建立任何分类，请自由创建新的分类路径。"

        lines = ["已有分类（优先使用以下路径，如无匹配则可创建新路径）："]
        for p in paths[:max_items]:
            depth = p.count("/")
            lines.append(f"{'  ' * depth}├─ {p}")

        if len(paths) > max_items:
            lines.append(f"  ... 还有 {len(paths) - max_items} 个分类")

        # 附加同级相似路径警告
        dup_groups = self.find_duplicate_paths(similarity_threshold=0.6)
        if dup_groups:
            lines.append("")
            lines.append("⚠️ 以下同级路径高度相似，请优先选用其中一条，不要再新建变体：")
            for group in dup_groups[:15]:  # 最多展示15组，避免prompt过长
                lines.append(f"  相似组：{' | '.join(group)}")

        return "\n".join(lines)

    def find_duplicate_paths(self, similarity_threshold: float = 0.6) -> List[List[str]]:
        """检测索引中同级节点里高度相似的分类路径对（用于去重提示和 CLI 报告）。

        结果被缓存，仅当索引内容变更（add_file / merge_new_path）时才重新计算。

        Args:
            similarity_threshold: 相似度阈值（0-1），默认 0.6

        Returns:
            相似路径分组列表，每组包含 2+ 条路径，例如：
            [
                ["工作与行政/财务与报销", "工作与行政/财务报销"],
                ["工作与行政/会议管理", "工作与行政/会议与活动"],
            ]
        """
        # 使用缓存（注意：阈值变化时缓存仍旧有效，CLI 调用时阈值固定，可接受）
        if self._dup_cache is not None:
            return self._dup_cache

        groups = []
        # 按父路径分组同级节点
        parent_to_children: Dict[str, List] = {}
        for p in self._all_paths:
            if "/" in p:
                parent = p.rsplit("/", 1)[0]
                child_name = p.rsplit("/", 1)[1]
            else:
                parent = ""
                child_name = p
            parent_to_children.setdefault(parent, []).append((child_name, p))

        seen_in_group: set = set()
        for parent, children in parent_to_children.items():
            if len(children) < 2:
                continue
            # 两两比较
            for i in range(len(children)):
                name_i, path_i = children[i]
                if path_i in seen_in_group:
                    continue
                group = [path_i]
                for j in range(i + 1, len(children)):
                    name_j, path_j = children[j]
                    if path_j in seen_in_group:
                        continue
                    sim = self._node_similarity(name_i, name_j)
                    if sim >= similarity_threshold:
                        group.append(path_j)
                if len(group) >= 2:
                    for gp in group:
                        seen_in_group.add(gp)
                    groups.append(group)

        self._dup_cache = groups
        return groups

    @staticmethod
    def _node_similarity(a: str, b: str) -> float:
        """计算两个节点名称的相似度（0-1）。
        综合：包含关系 + 归一化编辑距离。
        """
        def norm(s: str) -> str:
            s = s.lower()
            s = re.sub(r"[与和及的\s]", "", s)
            s = re.sub(r"(系统|方法|技术|工具|应用|理论|研究|分析|管理|工程|科学)$", "", s)
            return s.strip()

        na, nb = norm(a), norm(b)
        if not na or not nb:
            return 0.0
        if na == nb:
            return 1.0

        # 包含关系
        shorter, longer = (na, nb) if len(na) <= len(nb) else (nb, na)
        if shorter in longer and len(shorter) / max(len(longer), 1) >= 0.5:
            return 0.85

        # 编辑距离相似度
        max_len = max(len(na), len(nb))
        if max_len == 0:
            return 1.0
        dist = IndexManager._levenshtein(na, nb)
        edit_sim = 1.0 - dist / max_len
        return edit_sim

    @staticmethod
    def _levenshtein(a: str, b: str) -> int:
        """Levenshtein 编辑距离"""
        if len(a) < len(b):
            a, b = b, a
        if not b:
            return len(a)
        prev = list(range(len(b) + 1))
        for ca in a:
            curr = [prev[0] + 1]
            for j, cb in enumerate(b):
                curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (0 if ca == cb else 1)))
            prev = curr
        return prev[-1]

    def get_full_index_text(self) -> str:
        """获取完整索引的纯文本表示（用于展示/搜索）"""
        lines = []
        self._format_tree(self._data.get("categories", {}), "", lines)
        return "\n".join(lines)

    # ─────────────────────────────────────────────
    # 内部方法
    # ─────────────────────────────────────────────

    @staticmethod
    def _empty_index() -> OrderedDict:
        return OrderedDict([
            ("_meta", OrderedDict([
                ("generated_at", datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
                ("last_updated", datetime.now().strftime("%Y-%m-%dT%H:%M:%S")),
                ("total_files", 0),
                ("total_categories", 0),
                ("version", 1),
            ])),
            ("categories", OrderedDict()),
        ])

    def _rebuild_all_paths(self):
        """从索引数据重建所有路径集合"""
        self._all_paths = set()
        self._collect_all_paths(self._data.get("categories", {}), "")

    def _collect_all_paths(self, node, prefix: str):
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key.startswith("_"):
                continue
            full = f"{prefix}/{key}" if prefix else key
            self._all_paths.add(full)
            self._collect_all_paths(value, full)

    def _collect_leaves(self, node, prefix: str, leaves: Set[str]):
        """收集叶子路径（有文件的最低层节点）"""
        if not isinstance(node, dict):
            return
        has_files = "_files" in node and len(node["_files"]) > 0
        has_children = any(
            isinstance(v, dict) and k != "_files" for k, v in node.items()
        )
        if has_files and not has_children:
            if prefix:
                leaves.add(prefix)

        for key, value in node.items():
            if key.startswith("_") or not isinstance(value, dict):
                continue
            full = f"{prefix}/{key}" if prefix else key
            self._collect_leaves(value, full, leaves)

    def _collect_at_level(self, node, prefix: str, current: int,
                          target: int, results: List[str]):
        if current == target and prefix:
            results.append(prefix)
            return
        if current > target:
            return
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key.startswith("_") or not isinstance(value, dict):
                continue
            full = f"{prefix}/{key}" if prefix else key
            self._collect_at_level(value, full, current + 1, target, results)

    def _count_files(self, node) -> int:
        if not isinstance(node, dict):
            return 0
        count = len(node.get("_files", []))
        for key, value in node.items():
            if key != "_files" and isinstance(value, dict):
                count += self._count_files(value)
        return count

    def _search_recursive(self, node, prefix: str, keyword: str,
                          results: List[dict]):
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key == "_files" and isinstance(value, list):
                for f in value:
                    name = f.get("final", "") or f.get("original", "")
                    summary = f.get("summary", "") or ""
                    if keyword in name.lower() or keyword in summary.lower():
                        results.append({**f, "_category": prefix})
            elif isinstance(value, dict):
                full = f"{prefix}/{key}" if prefix else key
                self._search_recursive(value, full, keyword, results)

    def _format_tree(self, node, prefix: str, lines: List[str]):
        if not isinstance(node, dict):
            return
        for key, value in node.items():
            if key == "_files":
                if isinstance(value, list):
                    for f in value:
                        name = f.get("final", "") or f.get("original", "")
                        summary = f.get("summary", "")
                        if summary:
                            lines.append(f"    📄 {name}  — {summary[:60]}...")
                        else:
                            lines.append(f"    📄 {name}")
                continue
            if not isinstance(value, dict):
                continue
            depth = (prefix.count("/") + 1) if prefix else 0
            indent = "  " * depth
            file_count = self._count_files(value)
            lines.append(f"{indent}📁 {key}/ ({file_count} 文件)")
            full = f"{prefix}/{key}" if prefix else key
            self._format_tree(value, full, lines)

    @staticmethod
    def _ordered_from_dict(d: dict) -> OrderedDict:
        """递归将普通 dict 转为 OrderedDict（保持 YAML 加载顺序）"""
        result = OrderedDict()
        for k, v in d.items():
            if isinstance(v, dict):
                result[k] = IndexManager._ordered_from_dict(v)
            else:
                result[k] = v
        return result
