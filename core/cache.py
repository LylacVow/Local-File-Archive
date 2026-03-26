"""
文件元数据库（统一 SQLite）
存储：分类结果、AI摘要、关键词、垃圾判断、文件名建议
单一 fileai.db，无零碎缓存文件
"""
import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from config import get_config

logger = logging.getLogger(__name__)


@dataclass
class FileRecord:
    # 基础信息
    file_hash: str = ""
    file_path: str = ""
    file_size: int = 0

    # 分类
    category_path: str = "其他/待确认"
    category_name: str = "待确认"
    confidence: float = 0.0
    needs_review: bool = True

    # AI 产出
    summary: str = ""           # 文档摘要（100-200字）
    keywords: List[str] = field(default_factory=list)   # 关键词列表
    language: str = "unknown"   # zh / en / mixed

    # 质量控制
    is_junk: bool = False
    junk_reason: str = ""

    # 文件名
    original_name: str = ""
    clean_name: str = ""        # 去乱码后的文件名（无扩展名）
    suggested_name: str = ""    # AI建议名（乱码时）
    final_name: str = ""        # 最终使用的名字（含扩展名）

    # 状态
    status: str = "pending"     # pending/processing/done/skipped/error
    reasoning: str = ""
    error_msg: str = ""

    @property
    def display_name(self) -> str:
        return self.final_name or self.original_name

    @property
    def keywords_list(self) -> List[str]:
        if isinstance(self.keywords, list):
            return self.keywords
        try:
            return json.loads(self.keywords) if self.keywords else []
        except Exception:
            return []


class MetadataDB:
    def __init__(self):
        cfg = get_config()
        db_path_str = cfg["paths"].get("cache_db", "")
        if not db_path_str:
            # 默认：项目根目录/logs/cache.db
            db_path = Path(__file__).parent.parent / "logs" / "cache.db"
        else:
            db_path = Path(db_path_str)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._migrate()

    # ─────────────────────────────────────────────
    # 初始化 / 迁移
    # ─────────────────────────────────────────────
    def _migrate(self):
        """建表（幂等），支持增量迁移"""
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS file_records (
                file_hash       TEXT PRIMARY KEY,
                file_path       TEXT,
                file_size       INTEGER DEFAULT 0,

                category_path   TEXT DEFAULT '其他/待确认',
                category_name   TEXT DEFAULT '待确认',
                confidence      REAL DEFAULT 0.0,
                needs_review    INTEGER DEFAULT 1,

                summary         TEXT DEFAULT '',
                keywords        TEXT DEFAULT '[]',
                language        TEXT DEFAULT 'unknown',

                is_junk         INTEGER DEFAULT 0,
                junk_reason     TEXT DEFAULT '',

                original_name   TEXT DEFAULT '',
                clean_name      TEXT DEFAULT '',
                suggested_name  TEXT DEFAULT '',
                final_name      TEXT DEFAULT '',

                status          TEXT DEFAULT 'pending',
                reasoning       TEXT DEFAULT '',
                error_msg       TEXT DEFAULT '',

                created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # 统计视图（方便查询）
        self.conn.execute("""
            CREATE VIEW IF NOT EXISTS v_summary AS
            SELECT
                status,
                COUNT(*) as cnt,
                AVG(confidence) as avg_conf,
                SUM(is_junk) as junk_cnt
            FROM file_records
            GROUP BY status
        """)
        self.conn.commit()

    # ─────────────────────────────────────────────
    # 哈希
    # ─────────────────────────────────────────────
    def _hash(self, path: Path) -> str:
        try:
            stat = path.stat()
            key = f"{path}{stat.st_size}{stat.st_mtime}"
        except OSError:
            key = str(path)
        return hashlib.md5(key.encode()).hexdigest()

    # ─────────────────────────────────────────────
    # CRUD
    # ─────────────────────────────────────────────
    def get(self, path: Path) -> Optional[FileRecord]:
        h = self._hash(path)
        row = self.conn.execute(
            "SELECT * FROM file_records WHERE file_hash=?", (h,)
        ).fetchone()
        return self._row_to_record(row) if row else None

    def get_by_hash(self, file_hash: str) -> Optional[FileRecord]:
        row = self.conn.execute(
            "SELECT * FROM file_records WHERE file_hash=?", (file_hash,)
        ).fetchone()
        return self._row_to_record(row) if row else None

    def upsert(self, path: Path, record: FileRecord):
        h = self._hash(path)
        record.file_hash = h
        kw_json = json.dumps(record.keywords, ensure_ascii=False) \
            if isinstance(record.keywords, list) else (record.keywords or "[]")
        self.conn.execute("""
            INSERT OR REPLACE INTO file_records
            (file_hash, file_path, file_size,
             category_path, category_name, confidence, needs_review,
             summary, keywords, language,
             is_junk, junk_reason,
             original_name, clean_name, suggested_name, final_name,
             status, reasoning, error_msg, updated_at)
            VALUES (?,?,?, ?,?,?,?, ?,?,?, ?,?, ?,?,?,?, ?,?,?, CURRENT_TIMESTAMP)
        """, (
            h, str(path), record.file_size,
            record.category_path, record.category_name,
            record.confidence, int(record.needs_review),
            record.summary, kw_json, record.language,
            int(record.is_junk), record.junk_reason,
            record.original_name, record.clean_name,
            record.suggested_name, record.final_name,
            record.status, record.reasoning, record.error_msg,
        ))
        self.conn.commit()

    def update_status(self, file_hash: str, status: str, error_msg: str = ""):
        self.conn.execute(
            "UPDATE file_records SET status=?, error_msg=?, updated_at=CURRENT_TIMESTAMP "
            "WHERE file_hash=?",
            (status, error_msg, file_hash)
        )
        self.conn.commit()

    def all_records(self) -> List[FileRecord]:
        rows = self.conn.execute(
            "SELECT * FROM file_records ORDER BY updated_at DESC"
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def stats(self) -> dict:
        row = self.conn.execute("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) as done,
                SUM(CASE WHEN is_junk=1 THEN 1 ELSE 0 END) as junk,
                SUM(CASE WHEN needs_review=1 AND is_junk=0 THEN 1 ELSE 0 END) as review,
                SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) as error
            FROM file_records
        """).fetchone()
        return dict(row) if row else {}

    def clear(self):
        self.conn.execute("DELETE FROM file_records")
        self.conn.commit()

    def close(self):
        self.conn.close()

    # ─────────────────────────────────────────────
    # 辅助
    # ─────────────────────────────────────────────
    def _row_to_record(self, row: sqlite3.Row) -> FileRecord:
        d = dict(row)
        try:
            kw = json.loads(d.get("keywords", "[]"))
        except Exception:
            kw = []
        return FileRecord(
            file_hash=d.get("file_hash", ""),
            file_path=d.get("file_path", ""),
            file_size=d.get("file_size", 0),
            category_path=d.get("category_path", "其他/待确认"),
            category_name=d.get("category_name", "待确认"),
            confidence=d.get("confidence", 0.0),
            needs_review=bool(d.get("needs_review", 1)),
            summary=d.get("summary", ""),
            keywords=kw,
            language=d.get("language", "unknown"),
            is_junk=bool(d.get("is_junk", 0)),
            junk_reason=d.get("junk_reason", ""),
            original_name=d.get("original_name", ""),
            clean_name=d.get("clean_name", ""),
            suggested_name=d.get("suggested_name", ""),
            final_name=d.get("final_name", ""),
            status=d.get("status", "pending"),
            reasoning=d.get("reasoning", ""),
            error_msg=d.get("error_msg", ""),
        )
