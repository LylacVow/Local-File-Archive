"""
结果浏览面板（浅色主题 + Microsoft YaHei UI）
展示处理完成后的所有文件记录
支持：筛选、搜索、点击查看详情
双栏宽度 50%:50% 均分

性能优化：
  - 搜索防抖：300ms 延迟，避免快速输入时频繁重渲染
  - 增量刷新：仅数据变化时重建列表
  - DB 查询放后台线程，不阻塞 UI
"""
import threading
from typing import Callable, List, Optional

import customtkinter as ctk

from core.cache import FileRecord, MetadataDB
from gui.theme import (
    C_BG, C_CARD, C_CARD2, C_BORDER,
    C_ACCENT, C_ACCENT_H, C_TEXT, C_SUBTEXT, C_MUTED,
    C_SUCCESS, C_WARN, C_DANGER,
    C_JUNK, C_TAG_BG,
    font_panel, font_section, font_body, font_body_bold,
    font_sub, font_small, font_small_bold,
    apply_borderless_scrollbar,
)


class ResultPanel(ctk.CTkFrame):
    def __init__(self, master, app, on_rerun: Callable):
        super().__init__(master, fg_color=C_BG, corner_radius=0)
        self.app = app
        self.on_rerun = on_rerun

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._all_records: List[FileRecord] = []
        self._filtered: List[FileRecord] = []
        self._rendered_records: List[FileRecord] = []  # 当前已渲染的数据快照
        self._selected: Optional[FileRecord] = None
        self._search_after_id = None  # 搜索防抖
        self._auto_refresh_id = None
        self._last_record_count = -1  # 上次渲染的记录数，用于增量判断
        self._refresh_lock = threading.Lock()  # 防止并发 refresh

        self._build()

    def _build(self):
        # ── 顶部栏 ──
        top = ctk.CTkFrame(self, fg_color=C_CARD, corner_radius=0, height=60)
        top.grid(row=0, column=0, sticky="ew")
        top.grid_columnconfigure(2, weight=1)
        top.grid_propagate(False)
        ctk.CTkFrame(top, height=1, fg_color=C_BORDER, corner_radius=0).place(
            relx=0, rely=1, relwidth=1, relheight=1)

        ctk.CTkLabel(
            top, text="整理结果",
            font=font_panel(), text_color=C_TEXT,
        ).grid(row=0, column=0, padx=24, pady=14, sticky="w")

        # 筛选按钮组
        filter_frame = ctk.CTkFrame(top, fg_color="transparent")
        filter_frame.grid(row=0, column=1, padx=16, pady=14)
        self._filter_var = ctk.StringVar(value="all")
        for label, val in [
            ("全部", "all"), ("已完成", "done"),
            ("待确认", "review"), ("垃圾", "junk"),
        ]:
            ctk.CTkRadioButton(
                filter_frame, text=label, value=val,
                variable=self._filter_var,
                font=font_sub(), text_color=C_TEXT,
                command=self._apply_filter,
            ).pack(side="left", padx=6)

        # 搜索框
        self._search_var = ctk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._debounce_filter())
        ctk.CTkEntry(
            top, textvariable=self._search_var,
            placeholder_text="搜索文件名 / 分类 / 关键词...",
            font=font_body(), fg_color=C_CARD2, border_color=C_BORDER,
            text_color=C_TEXT, height=36, width=240,
        ).grid(row=0, column=2, padx=(0, 24), pady=14, sticky="e")

        # ── 主体 ──
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        # ── 左：文件列表 ──
        left = ctk.CTkFrame(body, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(24, 8), pady=16)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)

        header = ctk.CTkFrame(left, fg_color=C_CARD2, corner_radius=8, height=34)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        header.grid_columnconfigure(1, weight=1)
        header.grid_propagate(False)
        for col, text, w in [
            (0, "状态", 36), (1, "文件名 → 新名", 0),
            (2, "分类", 90), (3, "置信度", 50),
        ]:
            ctk.CTkLabel(
                header, text=text, font=font_small_bold(),
                text_color=C_SUBTEXT, width=w if w else 0,
            ).grid(row=0, column=col, padx=6, pady=6,
                   sticky="w" if col == 1 else "")

        # 文件列表
        self.file_list = ctk.CTkScrollableFrame(
            left, fg_color=C_CARD, corner_radius=12,
        )
        self.file_list.grid(row=1, column=0, sticky="nsew")
        self.file_list.grid_columnconfigure(1, weight=1)
        apply_borderless_scrollbar(self.file_list)

        self._list_rows: List[dict] = []  # [{"frame": CTkFrame, "icon": Label, ...}, ...]

        # ── 右：详情 ──
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 24), pady=16)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)

        detail_card = ctk.CTkFrame(right, fg_color=C_CARD, corner_radius=12)
        detail_card.grid(row=0, column=0, sticky="nsew")
        detail_card.grid_columnconfigure(0, weight=1)

        scroll_detail = ctk.CTkScrollableFrame(
            detail_card, fg_color="transparent", corner_radius=0,
        )
        scroll_detail.grid(row=0, column=0, sticky="nsew")
        detail_card.grid_rowconfigure(0, weight=1)
        apply_borderless_scrollbar(scroll_detail)

        inner = ctk.CTkFrame(scroll_detail, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=16, pady=14)

        self.d_title = ctk.CTkLabel(
            inner, text="← 点击左侧文件查看详情",
            font=font_body_bold(), text_color=C_SUBTEXT, anchor="w",
        )
        self.d_title.pack(anchor="w", pady=(0, 8))

        self._detail_fields = {}
        self._detail_wrap_labels = [self.d_title]
        for field_key, label in [
            ("category", "📁 分类路径"),
            ("confidence", "📊 置信度"),
            ("language", "🌐 语言"),
            ("original_name", "📄 原始文件名"),
            ("final_name", "✏️  整理后文件名"),
        ]:
            ctk.CTkLabel(inner, text=label, font=font_small_bold(),
                         text_color=C_SUBTEXT).pack(anchor="w", pady=(8, 1))
            lbl = ctk.CTkLabel(inner, text="", font=font_sub(),
                               text_color=C_TEXT, anchor="w", justify="left")
            lbl.pack(anchor="w")
            self._detail_fields[field_key] = lbl
            self._detail_wrap_labels.append(lbl)

        # 摘要
        ctk.CTkLabel(inner, text="📝 AI摘要", font=font_small_bold(),
                     text_color=C_SUBTEXT).pack(anchor="w", pady=(12, 1))
        self.d_summary = ctk.CTkTextbox(
            inner, height=120, font=font_sub(),
            fg_color=C_CARD2, text_color=C_TEXT,
            border_width=0,
            state="disabled", corner_radius=8,
        )
        self.d_summary.pack(fill="x", pady=(0, 8))
        apply_borderless_scrollbar(self.d_summary)

        # 关键词
        ctk.CTkLabel(inner, text="🏷  关键词", font=font_small_bold(),
                     text_color=C_SUBTEXT).pack(anchor="w", pady=(4, 4))
        self.d_keywords_frame = ctk.CTkFrame(inner, fg_color="transparent")
        self.d_keywords_frame.pack(anchor="w")

        # 垃圾原因
        ctk.CTkLabel(inner, text="🚫 垃圾原因", font=font_small_bold(),
                     text_color=C_SUBTEXT).pack(anchor="w", pady=(8, 1))
        self.d_junk = ctk.CTkLabel(inner, text="", font=font_sub(),
                                    text_color=C_JUNK, anchor="w")
        self.d_junk.pack(anchor="w")
        self._detail_wrap_labels.append(self.d_junk)

        # 动态 wraplength
        self._detail_resize_after_id = None
        self._detail_last_width = 0
        self.bind("<Configure>", self._schedule_detail_resize)
        self.after(200, self._apply_detail_wraplength)

        # 底部统计栏
        self.summary_bar = ctk.CTkLabel(
            self, text="", font=font_sub(),
            text_color=C_SUBTEXT, fg_color=C_CARD2,
        )
        self.summary_bar.grid(row=2, column=0, sticky="ew")

    # ─────────────────────────────────────────────
    # 数据加载（后台线程）
    # ─────────────────────────────────────────────
    def refresh(self):
        """在后台线程加载数据，完成后在主线程更新 UI"""
        if not self._refresh_lock.acquire(blocking=False):
            return  # 上一次 refresh 还在跑，跳过
        try:
            threading.Thread(target=self._bg_refresh, daemon=True).start()
        except Exception:
            self._refresh_lock.release()

    def _bg_refresh(self):
        """后台线程：查询数据库"""
        try:
            db = MetadataDB()
            records = db.all_records()
            stats = db.stats()
            db.close()
            # 回到主线程更新 UI
            self.after(0, self._on_data_loaded, records, stats)
        except Exception as e:
            self.after(0, lambda: self.summary_bar.configure(text=f"加载失败: {e}"))
        finally:
            self._refresh_lock.release()

    def _on_data_loaded(self, records: List[FileRecord], stats: dict):
        """主线程：数据加载完成，判断是否需要重建列表"""
        self._all_records = records

        # 更新统计栏（轻量操作）
        self.summary_bar.configure(
            text=f"  总计 {stats.get('total',0)} 个文件  |  "
                 f"✅ 完成 {stats.get('done',0)}  |  "
                 f"⚠️ 待确认 {stats.get('review',0)}  |  "
                 f"🚫 垃圾 {stats.get('junk',0)}  |  "
                 f"❌ 错误 {stats.get('error',0)}"
        )

        # 应用筛选并渲染
        self._apply_filter()

        # 调度下一次自动刷新
        self._schedule_auto_refresh()

    def _schedule_auto_refresh(self):
        """取消已有定时器，3 秒后重新 refresh"""
        if self._auto_refresh_id is not None:
            self.after_cancel(self._auto_refresh_id)
        self._auto_refresh_id = self.after(3000, self.refresh)

    def stop_auto_refresh(self):
        """面板隐藏时停止自动刷新"""
        if self._auto_refresh_id is not None:
            self.after_cancel(self._auto_refresh_id)
            self._auto_refresh_id = None

    # ─────────────────────────────────────────────
    # 筛选 & 搜索
    # ─────────────────────────────────────────────
    def _debounce_filter(self):
        if self._search_after_id is not None:
            self.after_cancel(self._search_after_id)
        self._search_after_id = self.after(300, self._apply_filter)

    def _apply_filter(self):
        self._search_after_id = None
        filt = self._filter_var.get()
        query = self._search_var.get().lower()

        result = []
        for r in self._all_records:
            if filt == "done" and (r.is_junk or r.needs_review):
                continue
            if filt == "review" and (r.is_junk or not r.needs_review):
                continue
            if filt == "junk" and not r.is_junk:
                continue
            if query:
                searchable = " ".join([
                    r.original_name, r.final_name,
                    r.category_path, " ".join(r.keywords_list),
                    r.summary,
                ]).lower()
                if query not in searchable:
                    continue
            result.append(r)

        self._filtered = result

        # 智能渲染：数量和内容都没变就跳过
        if self._rendered_records == result:
            # 只更新选中项的详情（可能数据变了但列表顺序没变）
            return

        self._smart_render()

    # ─────────────────────────────────────────────
    # 智能渲染：复用已有 widget，只更新文本
    # ─────────────────────────────────────────────
    def _smart_render(self):
        """智能渲染：尽量复用已有行 widget"""
        filtered = self._filtered
        existing = self._list_rows
        new_count = len(filtered)
        old_count = len(existing)

        # 隐藏多余的旧行
        if new_count < old_count:
            for i in range(new_count, old_count):
                existing[i]["frame"].grid_forget()

        # 更新或创建行
        for i in range(new_count):
            rec = filtered[i]
            if i < old_count:
                # 复用旧行：只更新文本和颜色
                self._update_row(existing[i], rec, i)
                existing[i]["frame"].grid(row=i, column=0, sticky="ew",
                                          pady=1, padx=6)
            else:
                # 创建新行
                row = self._create_row(rec, i)
                row["frame"].grid(row=i, column=0, sticky="ew", pady=1, padx=6)
                existing.append(row)

        self._rendered_records = filtered

    def _create_row(self, rec: FileRecord, idx: int) -> dict:
        """创建一个新行 widget"""
        icon, color, bg = self._row_style(rec, idx)

        row = ctk.CTkFrame(self.file_list, fg_color=bg, corner_radius=6,
                           height=36)
        row.grid_columnconfigure(1, weight=1)
        row.grid_propagate(False)

        icon_lbl = ctk.CTkLabel(row, text=icon, width=36, font=font_sub(),
                                text_color=color)
        icon_lbl.grid(row=0, column=0, padx=(6, 0))

        display = self._display_name(rec)
        name_lbl = ctk.CTkLabel(row, text=display, font=font_sub(),
                                text_color=self._name_color(rec), anchor="w")
        name_lbl.grid(row=0, column=1, sticky="ew", padx=4)

        short_cat = self._short_category(rec)
        cat_lbl = ctk.CTkLabel(row, text=short_cat, width=90,
                               font=font_small(), text_color=C_SUBTEXT)
        cat_lbl.grid(row=0, column=2, padx=4)

        conf_text = self._conf_text(rec)
        conf_lbl = ctk.CTkLabel(row, text=conf_text, width=50,
                                font=font_small(), text_color=C_ACCENT)
        conf_lbl.grid(row=0, column=3, padx=(0, 8))

        # 绑定点击
        for w in [row, icon_lbl, name_lbl, cat_lbl, conf_lbl]:
            w.bind("<Button-1>", lambda e, r=rec: self._select_record(r))

        return {
            "frame": row, "icon": icon_lbl, "name": name_lbl,
            "cat": cat_lbl, "conf": conf_lbl, "rec": rec,
        }

    def _update_row(self, rw: dict, rec: FileRecord, idx: int):
        """更新已有行的数据（复用 widget，只改文本/颜色）"""
        icon, color, bg = self._row_style(rec, idx)

        rw["frame"].configure(fg_color=bg)
        rw["icon"].configure(text=icon, text_color=color)
        rw["name"].configure(text=self._display_name(rec), text_color=self._name_color(rec))
        rw["cat"].configure(text=self._short_category(rec))
        rw["conf"].configure(text=self._conf_text(rec))
        rw["rec"] = rec  # 更新绑定

        # 重新绑定点击事件
        for w in [rw["frame"], rw["icon"], rw["name"], rw["cat"], rw["conf"]]:
            w.bind("<Button-1>", lambda e, r=rec: self._select_record(r))

    # ─────────────────────────────────────────────
    # 行数据辅助
    # ─────────────────────────────────────────────
    @staticmethod
    def _row_style(rec: FileRecord, idx: int):
        """返回 (icon, color, bg)"""
        if rec.is_junk:
            icon, color = "🚫", C_JUNK
        elif rec.needs_review:
            icon, color = "⚠️", C_WARN
        elif rec.status == "error":
            icon, color = "❌", C_DANGER
        else:
            icon, color = "✅", C_SUCCESS
        bg = C_BG if idx % 2 == 0 else C_CARD2
        return icon, color, bg

    @staticmethod
    def _name_color(rec: FileRecord) -> str:
        """文件名列颜色：重命名时绿色，否则用主文字色"""
        if rec.final_name and rec.final_name != rec.original_name:
            return C_SUCCESS
        return C_TEXT

    @staticmethod
    def _display_name(rec: FileRecord) -> str:
        display = rec.final_name or rec.original_name
        if rec.final_name and rec.final_name != rec.original_name:
            display = f"{rec.original_name}  →  {rec.final_name}"
        return display

    @staticmethod
    def _short_category(rec: FileRecord) -> str:
        if "/" in rec.category_path:
            return rec.category_path.split("/")[-1]
        return rec.category_path

    @staticmethod
    def _conf_text(rec: FileRecord) -> str:
        return "—" if rec.is_junk else f"{rec.confidence:.0%}"

    # ─────────────────────────────────────────────
    # 详情
    # ─────────────────────────────────────────────
    def _select_record(self, rec: FileRecord):
        self._selected = rec
        self._show_detail(rec)

    def _schedule_detail_resize(self, event=None):
        if self._detail_resize_after_id:
            self.after_cancel(self._detail_resize_after_id)
        self._detail_resize_after_id = self.after(100, self._apply_detail_wraplength)

    def _apply_detail_wraplength(self):
        self._detail_resize_after_id = None
        try:
            inner = self.d_title.master
            w = inner.winfo_width()
            if w <= 100 or abs(w - self._detail_last_width) < 2:
                return
            self._detail_last_width = w
            wl = w - 32
            if wl < 50:
                return
            for lbl in self._detail_wrap_labels:
                lbl.configure(wraplength=wl)
        except Exception:
            pass

    def _show_detail(self, rec: FileRecord):
        self.d_title.configure(text=rec.original_name, text_color=C_ACCENT)

        conf_text = f"{rec.confidence:.0%}"
        if rec.is_junk:
            conf_text = "垃圾文件"
        elif rec.needs_review:
            conf_text += "  ⚠️ 建议确认"

        lang_map = {"zh": "中文", "en": "English", "mixed": "中英混合", "unknown": "未知"}

        self._detail_fields["category"].configure(text=rec.category_path or "—")
        self._detail_fields["confidence"].configure(text=conf_text)
        self._detail_fields["language"].configure(
            text=lang_map.get(rec.language, rec.language))
        self._detail_fields["original_name"].configure(
            text=rec.original_name or "—")
        self._detail_fields["final_name"].configure(
            text=rec.final_name or "—",
            text_color=C_WARN if rec.final_name and rec.final_name != rec.original_name else C_TEXT,
        )

        self.d_summary.configure(state="normal")
        self.d_summary.delete("1.0", "end")
        self.d_summary.insert("end", rec.summary or "（无摘要）")
        self.d_summary.configure(state="disabled")

        # 关键词
        for w in self.d_keywords_frame.winfo_children():
            w.destroy()
        for kw in rec.keywords_list[:10]:
            ctk.CTkLabel(
                self.d_keywords_frame, text=f" #{kw} ",
                font=font_small(), text_color=C_ACCENT,
                fg_color=C_TAG_BG, corner_radius=10,
            ).pack(side="left", padx=3, pady=2)

        self.d_junk.configure(text=rec.junk_reason if rec.is_junk else "")
