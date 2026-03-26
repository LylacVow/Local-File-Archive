"""
文件扫描器：递归扫描指定目录，收集支持的文档文件
"""
import os
from pathlib import Path
from typing import List, Generator
from dataclasses import dataclass, field
import logging

from config import get_config

logger = logging.getLogger(__name__)


@dataclass
class FileInfo:
    path: Path
    extension: str
    size_bytes: int
    is_large: bool = False
    relative_path: str = ""

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def stem(self) -> str:
        return self.path.stem

    def __repr__(self):
        size_str = f"{self.size_bytes / 1024:.1f}KB"
        flag = " [大文件]" if self.is_large else ""
        return f"<FileInfo {self.name} ({size_str}){flag}>"


class FileScanner:
    def __init__(self):
        cfg = get_config()
        self.extensions = set(cfg["scan"]["extensions"])
        self.ignore_dirs = set(cfg["scan"]["ignore_dirs"])
        self.min_size = cfg["scan"]["min_file_size"]
        self.large_threshold = cfg["sampling"]["large_file_threshold"]

    def scan(self, source_dirs: List[str]) -> Generator[FileInfo, None, None]:
        """扫描所有源目录，生成 FileInfo 对象"""
        for source_dir in source_dirs:
            base = Path(source_dir)
            if not base.exists():
                logger.warning(f"源目录不存在，跳过: {source_dir}")
                continue
            logger.info(f"正在扫描: {source_dir}")
            yield from self._scan_dir(base, base)

    def _scan_dir(self, base: Path, current: Path) -> Generator[FileInfo, None, None]:
        try:
            entries = list(current.iterdir())
        except PermissionError:
            logger.warning(f"无权限访问: {current}")
            return

        for entry in entries:
            if entry.is_dir():
                if entry.name in self.ignore_dirs or entry.name.startswith("."):
                    continue
                yield from self._scan_dir(base, entry)
            elif entry.is_file():
                ext = entry.suffix.lower()
                if ext not in self.extensions:
                    continue
                try:
                    size = entry.stat().st_size
                except OSError:
                    continue
                if size < self.min_size:
                    continue
                yield FileInfo(
                    path=entry,
                    extension=ext,
                    size_bytes=size,
                    is_large=(size > self.large_threshold),
                    relative_path=str(entry.relative_to(base)),
                )

    def count(self, source_dirs: List[str]) -> int:
        """快速统计文件总数（用于进度条）"""
        return sum(1 for _ in self.scan(source_dirs))
