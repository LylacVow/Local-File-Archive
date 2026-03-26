"""
处理进度面板（浅色主题 + Microsoft YaHei UI）
实时显示：
- 总进度条 + 统计
- 当前文件状态
- 文件列表
- 当前文件详情卡片
- 实时日志
- 暂停/停止控制
"""
import threading
from typing import Callable, Optional

import customtkinter as ctk

from core.pipeline import Pipeline, PipelineEvent, PipelineEventData
from gui.theme import (
    C_BG, C_CARD, C_CARD2, C_BORDER,
    C_ACCENT, C_ACCENT2, C_ACCENT2_H, C_TEXT, C_SUBTEXT, C_MUTED,
    C_SUCCESS, C_SUCCESS_BG, C_WARN, C_WARN_BG, C_DANGER, C_DANGER_BG,
    C_JUNK, C_JUNK_BG, C_TAG_BG,
    font_panel, font_section, font_body, font_body_bold,
    font_sub, font_small, font_small_bold, font_mono,
    apply_borderless_scrollbar,
)

ICON_OK    = "✅"
ICON_WARN  = "⚠️"
ICON_JUNK  = "🚫"
ICON_ERR   = "❌"
ICON_PROC  = "⏳"
ICON_CACHE = "💾"


class ProgressPanel(ctk.CTkFrame):
    def __init__(self, master, app, on_finish: Callable):
        super().__init__(master, fg_color=C_BG, corner_radius=0)
        self.app = app
        self.on_finish = on_finish

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._pipeline: Optional[Pipeline] = None
        self._thread: Optional[threading.Thread] = None
        self._config: dict = {}
        self._total = 0
        self._current = 0
        self._paused = False

        self._build()

    def _build(self):
        # ── 顶部控制栏 ──
        ctrl = ctk.CTkFrame(self, fg_color=C_CARD, corner_radius=0, height=60,
                            border_width=0)
        ctrl.grid(row=0, column=0, sticky="ew")
        ctrl.grid_columnconfigure(3, weight=1)
        ctrl.grid_propagate(False)
        # 底部边框
        ctk.CTkFrame(ctrl, height=1, fg_color=C_BORDER, corner_radius=0).place(
            relx=0, rely=1, relwidth=1, relheight=1)

        ctk.CTkLabel(
            ctrl, text="处理进度",
            font=font_panel(),
            text_color=C_TEXT,
        ).grid(row=0, column=0, padx=(24, 0), pady=14, sticky="w")

        self.pause_btn = ctk.CTkButton(
            ctrl, text="⏸ 暂停", width=80, height=34,
            fg_color=C_CARD2, hover_color=C_BORDER,
            text_color=C_TEXT,
            border_width=1, border_color=C_BORDER,
            font=font_body(),
            command=self._toggle_pause,
        )
        self.pause_btn.grid(row=0, column=4, padx=(0, 6), pady=14)

        self.stop_btn = ctk.CTkButton(
            ctrl, text="⏹ 停止", width=80, height=34,
            fg_color=C_DANGER_BG, hover_color="#fee2e2",
            text_color=C_DANGER,
            border_width=1, border_color="#fecaca",
            font=font_body(),
            command=self._stop,
        )
        self.stop_btn.grid(row=0, column=5, padx=(0, 24), pady=14)

        # ── 主体（左/右等宽分栏） ──
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        # ── 左：进度 + 文件列表 ──
        left = ctk.CTkFrame(body, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=(24, 8), pady=16)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(2, weight=1)

        # 总进度卡片
        prog_card = ctk.CTkFrame(left, fg_color=C_CARD, corner_radius=12,
                                 border_width=1, border_color=C_BORDER)
        prog_card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        prog_card.grid_columnconfigure(0, weight=1)

        top_row = ctk.CTkFrame(prog_card, fg_color="transparent")
        top_row.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
        top_row.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top_row, text="总进度",
            font=font_body_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=0, column=0, sticky="w")

        self.progress_label = ctk.CTkLabel(
            top_row, text="0 / 0",
            font=font_body_bold(),
            text_color=C_ACCENT,
        )
        self.progress_label.grid(row=0, column=1, sticky="e")

        self.total_bar = ctk.CTkProgressBar(
            prog_card, height=10, corner_radius=5,
            progress_color=C_ACCENT,
            fg_color=C_CARD2,
        )
        self.total_bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        self.total_bar.set(0)

        # 统计行
        stat_row = ctk.CTkFrame(prog_card, fg_color="transparent")
        stat_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))

        self._stat_labels = {}
        for key, label, color in [
            ("done", "已完成", C_SUCCESS),
            ("junk", "垃圾", C_JUNK),
            ("review", "待确认", C_WARN),
            ("error", "错误", C_DANGER),
        ]:
            f = ctk.CTkFrame(stat_row, fg_color="transparent")
            f.pack(side="left", padx=(0, 20))
            lbl = ctk.CTkLabel(f, text="0", font=font_panel(),
                               text_color=color)
            lbl.pack()
            ctk.CTkLabel(f, text=label, font=font_small(),
                         text_color=C_SUBTEXT).pack()
            self._stat_labels[key] = lbl

        # 当前文件
        cur_card = ctk.CTkFrame(left, fg_color=C_CARD, corner_radius=12,
                                border_width=1, border_color=C_BORDER)
        cur_card.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        cur_card.grid_columnconfigure(0, weight=1)

        cur_inner = ctk.CTkFrame(cur_card, fg_color="transparent")
        cur_inner.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        cur_inner.grid_columnconfigure(0, weight=1)

        self.cur_filename = ctk.CTkLabel(
            cur_inner, text="等待开始...",
            font=font_body_bold(),
            text_color=C_TEXT, anchor="w", wraplength=700,
        )
        self.cur_filename.grid(row=0, column=0, sticky="ew")

        self.cur_stage = ctk.CTkLabel(
            cur_inner, text="",
            font=font_sub(),
            text_color=C_SUBTEXT, anchor="w",
        )
        self.cur_stage.grid(row=1, column=0, sticky="w", pady=(2, 8))

        self.cur_bar = ctk.CTkProgressBar(
            cur_card, height=6, corner_radius=3,
            progress_color=C_ACCENT2,
            fg_color=C_CARD2,
            mode="indeterminate",
        )
        self.cur_bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 12))

        # 文件列表
        ctk.CTkLabel(
            left, text="处理记录",
            font=font_body_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=2, column=0, sticky="w", pady=(0, 4))

        self.file_list = ctk.CTkScrollableFrame(
            left, fg_color=C_CARD, corner_radius=12,
        )
        self.file_list.grid(row=3, column=0, sticky="nsew")
        left.grid_rowconfigure(3, weight=1)
        apply_borderless_scrollbar(self.file_list)
        self._list_rows = []
        self._user_scrolled_up = False  # 用户是否手动向上滚动

        # 监听 canvas 滚动，用户向上滚动时暂停自动滚动到底部
        self.file_list._parent_canvas.bind(
            "<MouseWheel>",
            self._on_file_list_scroll
        )

        # ── 右：详情 + 日志 ──
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 24), pady=16)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            right, text="当前文件详情",
            font=font_body_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=0, column=0, sticky="w", pady=(0, 4))

        detail_card = ctk.CTkFrame(right, fg_color=C_CARD, corner_radius=12,
                                   border_width=1, border_color=C_BORDER)
        detail_card.grid(row=1, column=0, sticky="nsew")
        detail_card.grid_columnconfigure(0, weight=1)

        # 详情使用 ScrollableFrame（内容可能较长，需要滚动）
        scroll_detail = ctk.CTkScrollableFrame(
            detail_card, fg_color="transparent", corner_radius=0
        )
        scroll_detail.grid(row=0, column=0, sticky="nsew")
        detail_card.grid_rowconfigure(0, weight=1)
        apply_borderless_scrollbar(scroll_detail)

        inner = ctk.CTkFrame(scroll_detail, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=16, pady=14)
        inner.pack_propagate(False)
        inner.grid_columnconfigure(0, weight=1)

        self.detail_name = ctk.CTkLabel(
            inner, text="—",
            font=font_body_bold(),
            text_color=C_ACCENT, anchor="w",
        )
        self.detail_name.grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self.detail_category = ctk.CTkLabel(
            inner, text="",
            font=font_sub(),
            text_color=C_TEXT, anchor="w",
        )
        self.detail_category.grid(row=1, column=0, sticky="ew")

        self.detail_confidence = ctk.CTkLabel(
            inner, text="",
            font=font_sub(),
            text_color=C_SUBTEXT, anchor="w",
        )
        self.detail_confidence.grid(row=2, column=0, sticky="ew", pady=(2, 8))

        ctk.CTkFrame(inner, height=1, fg_color=C_BORDER).grid(
            row=3, column=0, sticky="ew", pady=6
        )

        ctk.CTkLabel(
            inner, text="📝 摘要",
            font=font_small_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=4, column=0, sticky="ew", pady=(0, 4))

        self.detail_summary = ctk.CTkLabel(
            inner, text="",
            font=font_sub(),
            text_color=C_TEXT,
            anchor="nw", justify="left",
        )
        self.detail_summary.grid(row=5, column=0, sticky="ew")

        ctk.CTkFrame(inner, height=1, fg_color=C_BORDER).grid(
            row=6, column=0, sticky="ew", pady=10
        )

        ctk.CTkLabel(
            inner, text="🏷  关键词",
            font=font_small_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=7, column=0, sticky="ew", pady=(0, 4))

        self.detail_keywords = ctk.CTkLabel(
            inner, text="",
            font=font_sub(),
            text_color=C_ACCENT,
            anchor="w", justify="left",
        )
        self.detail_keywords.grid(row=8, column=0, sticky="ew")

        ctk.CTkFrame(inner, height=1, fg_color=C_BORDER).grid(
            row=9, column=0, sticky="ew", pady=10
        )

        ctk.CTkLabel(
            inner, text="✏️  文件名优化",
            font=font_small_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=10, column=0, sticky="ew", pady=(0, 4))

        self.detail_rename = ctk.CTkLabel(
            inner, text="",
            font=font_sub(),
            text_color=C_WARN,
            anchor="w", justify="left",
        )
        self.detail_rename.grid(row=11, column=0, sticky="ew")

        # 所有需要动态 wraplength 的标签
        self._detail_wrap_labels = [
            self.detail_name, self.detail_category,
            self.detail_summary, self.detail_keywords,
            self.detail_rename,
        ]
        self._detail_wrap_parent = inner

        # 右栏详情动态 wraplength（双栏等宽，需响应窗口大小）
        self._detail_resize_after_id = None
        self._detail_last_width = 0
        detail_card.bind("<Configure>", self._schedule_detail_resize)
        self.after(200, self._apply_detail_wraplength)

        # 日志
        ctk.CTkLabel(
            right, text="实时日志",
            font=font_small_bold(),
            text_color=C_SUBTEXT,
        ).grid(row=2, column=0, sticky="w", pady=(12, 4))

        self.log_box = ctk.CTkTextbox(
            right, height=120, font=font_mono(12),
            fg_color=C_CARD2, text_color=C_SUBTEXT,
            border_width=1, border_color=C_BORDER,
            state="disabled", corner_radius=8,
        )
        self.log_box.grid(row=3, column=0, sticky="ew")
        apply_borderless_scrollbar(self.log_box)

        self._done_count = 0
        self._junk_count = 0
        self._review_count = 0
        self._error_count = 0

    # ─────────────────────────────────────────────
    # 启动
    # ─────────────────────────────────────────────
    def start(self, config: dict):
        self._config = config
        self._reset_ui()
        self._apply_config(config)

        self._pipeline = Pipeline()
        self._pipeline.subscribe(self._on_event)

        self._thread = threading.Thread(
            target=self._run_pipeline, args=(config,), daemon=True,
        )
        self._thread.start()
        self.cur_bar.start()

    def _apply_config(self, cfg: dict):
        from config import get_config
        c = get_config()
        c["paths"]["source_dirs"] = cfg["source_dirs"]
        c["paths"]["output_dir"] = cfg["output_dir"]
        c["ollama"]["vision_model"] = cfg["vision_model"]
        c["ollama"]["text_model"] = cfg["text_model"]
        c["organizer"]["mode"] = "copy"  # 固定 copy
        c["organizer"]["dry_run"] = cfg["dry_run"]
        c["organizer"]["auto_rename"] = cfg.get("auto_rename", False)
        c["classification"]["confidence_threshold"] = cfg["confidence_threshold"]
        c["classification"]["skip_cached"] = cfg["skip_cached"]

    def _run_pipeline(self, config: dict):
        try:
            self._pipeline.run(
                source_dirs=config["source_dirs"],
                dry_run=config.get("dry_run", True),
                skip_cached=config.get("skip_cached", True),
                auto_rename=config.get("auto_rename", False),
            )
        except Exception as e:
            self.after(0, lambda: self._log(f"❌ 严重错误: {e}"))
        finally:
            self._pipeline.close()

    def _reset_ui(self):
        self._done_count = 0
        self._junk_count = 0
        self._review_count = 0
        self._error_count = 0
        self.total_bar.set(0)
        self.cur_bar.set(0)
        self.progress_label.configure(text="0 / 0")
        for key in self._stat_labels:
            self._stat_labels[key].configure(text="0")
        self.file_list.clear() if hasattr(self.file_list, 'clear') else [
            w.destroy() for w in self.file_list.winfo_children()
        ]
        self._list_rows.clear()
        self._user_scrolled_up = False
        self._clear_log()
        self._update_detail(None, None)
        self.pause_btn.configure(text="⏸ 暂停", state="normal")
        self.stop_btn.configure(state="normal")
        self._paused = False

    # ─────────────────────────────────────────────
    # 事件处理
    # ─────────────────────────────────────────────
    def _on_event(self, data: PipelineEventData):
        self.after(0, lambda d=data: self._handle_event(d))

    def _handle_event(self, data: PipelineEventData):
        ev = data.event

        if ev == PipelineEvent.SCAN_DONE:
            self._total = data.total
            self.progress_label.configure(text=f"0 / {data.total}")
            self._log(f"扫描完成，共 {data.total} 个文件")

        elif ev == PipelineEvent.FILE_START:
            name = data.file_info.name if data.file_info else ""
            self.cur_filename.configure(text=f"📄 {name}")
            self.cur_stage.configure(text="准备中...")
            self._update_detail(data.file_info, None)

        elif ev == PipelineEvent.FILE_EXTRACT:
            self.cur_stage.configure(text="🔍 提取内容...")
            self.cur_bar.configure(mode="indeterminate")

        elif ev == PipelineEvent.FILE_CLASSIFY:
            self.cur_stage.configure(text="🤖 AI 分类中...")

        elif ev in (PipelineEvent.FILE_DONE, PipelineEvent.FILE_ERROR):
            self._current = data.current
            rec = data.record
            action = data.action

            if rec:
                if rec.is_junk:
                    self._junk_count += 1
                elif rec.needs_review:
                    self._review_count += 1
                else:
                    self._done_count += 1
            if ev == PipelineEvent.FILE_ERROR:
                self._error_count += 1

            self._update_stat_labels()
            self._update_total_progress()
            self._update_detail(data.file_info, rec, action)
            self._add_list_row(data.file_info, rec, action)

            if rec and not rec.is_junk:
                name = data.file_info.name if data.file_info else ""
                self.cur_filename.configure(text=f"📄 {name}")
                cat = rec.category_path if rec else ""
                self.cur_stage.configure(
                    text=f"{'✅' if not rec.needs_review else '⚠️'} {cat}"
                )

        elif ev == PipelineEvent.PROGRESS:
            self._current = data.current
            self._update_total_progress()

        elif ev == PipelineEvent.FINISHED:
            self.cur_bar.stop()
            self.cur_bar.configure(mode="determinate")
            self.cur_bar.set(1.0)
            self.cur_filename.configure(text="✅ 处理完成")
            self.cur_stage.configure(text="")
            self.pause_btn.configure(state="disabled")
            self.stop_btn.configure(state="disabled")
            stats = data.stats
            self._log(
                f"全部完成！完成:{stats.get('done',0)} "
                f"垃圾:{stats.get('junk',0)} "
                f"待确认:{stats.get('review',0)}"
            )
            self.after(1500, self.on_finish)

        elif ev == PipelineEvent.LOG:
            self._log(data.message)

        elif ev == PipelineEvent.STOPPED:
            self.cur_bar.stop()
            self.cur_bar.configure(mode="determinate")
            self.cur_bar.set(0)
            self.cur_filename.configure(text="⏹ 已停止")
            self.cur_stage.configure(text="")
            self.pause_btn.configure(state="disabled", text="⏸ 暂停")
            self.stop_btn.configure(state="disabled")
            self._log("⏹ 处理已停止")

    # ─────────────────────────────────────────────
    # UI 更新
    # ─────────────────────────────────────────────
    def _update_total_progress(self):
        if self._total > 0:
            ratio = self._current / self._total
            self.total_bar.set(ratio)
            self.progress_label.configure(text=f"{self._current} / {self._total}")

    def _update_stat_labels(self):
        self._stat_labels["done"].configure(text=str(self._done_count))
        self._stat_labels["junk"].configure(text=str(self._junk_count))
        self._stat_labels["review"].configure(text=str(self._review_count))
        self._stat_labels["error"].configure(text=str(self._error_count))

    def _update_detail(self, fi, rec, action=None):
        if fi is None:
            self.detail_name.configure(text="—")
            self.detail_category.configure(text="")
            self.detail_confidence.configure(text="")
            self.detail_summary.configure(text="")
            self.detail_keywords.configure(text="")
            self.detail_rename.configure(text="")
            return

        self.detail_name.configure(text=fi.name)
        if rec:
            self.detail_category.configure(text=f"📁 {rec.category_path}")
            conf_text = f"置信度: {rec.confidence:.0%}"
            if rec.is_junk:
                conf_text = f"🚫 垃圾文件: {rec.junk_reason}"
            elif rec.needs_review:
                conf_text += "  ⚠️ 建议人工确认"
            self.detail_confidence.configure(text=conf_text)
            self.detail_summary.configure(
                text=rec.summary[:200] if rec.summary else "（无摘要）"
            )
            kws = rec.keywords_list
            self.detail_keywords.configure(
                text="  ".join(f"#{k}" for k in kws[:8]) if kws else ""
            )
            if action and action.record.final_name and \
                    action.record.final_name != fi.name:
                self.detail_rename.configure(
                    text=f"{fi.name}\n→ {action.record.final_name}"
                )
            else:
                self.detail_rename.configure(text="")

    def _offset_scrollbar(self):
        """已移除：ScrollList 自带独立滚动条，无需手动偏移"""
        pass

    def _schedule_detail_resize(self, event=None):
        if self._detail_resize_after_id is not None:
            self.after_cancel(self._detail_resize_after_id)
        self._detail_resize_after_id = self.after(100, self._apply_detail_wraplength)

    def _apply_detail_wraplength(self):
        self._detail_resize_after_id = None
        try:
            w = self._detail_wrap_parent.winfo_width()
            if w <= 100 or abs(w - self._detail_last_width) < 2:
                return
            self._detail_last_width = w
            wl = w - 24
            if wl < 50:
                return
            for lbl in self._detail_wrap_labels:
                lbl.configure(wraplength=wl)
        except Exception:
            pass

    def _add_list_row(self, fi, rec, action):
        if not fi:
            return
        idx = len(self._list_rows)

        if rec and rec.is_junk:
            icon, color = ICON_JUNK, C_JUNK
        elif rec and rec.needs_review:
            icon, color = ICON_WARN, C_WARN
        elif rec:
            icon, color = ICON_OK, C_SUCCESS
        else:
            icon, color = ICON_ERR, C_DANGER

        bg = C_BG if idx % 2 == 0 else C_CARD2
        row_frame = ctk.CTkFrame(self.file_list, fg_color=bg, corner_radius=6, height=36)
        row_frame.grid(row=idx, column=0, sticky="ew", pady=1, padx=(6, 6))
        row_frame.grid_columnconfigure(1, weight=1)
        row_frame.grid_propagate(False)

        # 图标
        ctk.CTkLabel(
            row_frame, text=icon, width=32,
            font=font_sub(),
        ).grid(row=0, column=0, padx=(12, 6), pady=4)

        # 文件名（占满剩余宽度，单行截断用 ...）
        display = fi.name
        if action and action.record.final_name and action.record.final_name != fi.name:
            display = f"{fi.name} → {action.record.final_name}"
        ctk.CTkLabel(
            row_frame, text=display,
            font=font_sub(),
            text_color=color, anchor="w",
        ).grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=4)

        self._list_rows.append(row_frame)
        # 仅当用户未向上滚动时才自动滚到底部
        if not self._user_scrolled_up:
            self.after(50, lambda: self.file_list._parent_canvas.yview_moveto(1.0))

    def _on_file_list_scroll(self, event):
        """用户在文件列表中滚动时，检测方向"""
        canvas = self.file_list._parent_canvas
        if event.delta < 0:
            # Windows: delta < 0 = 向下滚，无需处理
            self._user_scrolled_up = False
        else:
            # delta > 0 = 向上滚
            # 检查是否已经在底部附近（容差 5%），避免微小回弹触发
            yview = canvas.yview()
            if yview[1] - yview[0] > 0:
                if yview[1] < 0.95:
                    self._user_scrolled_up = True

    # ─────────────────────────────────────────────
    # 日志
    # ─────────────────────────────────────────────
    def _log(self, msg: str):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    # ─────────────────────────────────────────────
    # 控制
    # ─────────────────────────────────────────────
    def _toggle_pause(self):
        if not self._pipeline:
            return
        if self._paused:
            self._pipeline.resume()
            self._paused = False
            self.pause_btn.configure(text="⏸ 暂停")
            self.cur_bar.start()
            self._log("▶ 继续处理")
        else:
            self._pipeline.pause()
            self._paused = True
            self.pause_btn.configure(text="▶ 继续")
            self.cur_bar.stop()
            self._log("⏸ 已暂停")

    def _stop(self):
        if self._pipeline:
            self._pipeline.stop()
            self.stop_btn.configure(state="disabled")
            self._log("⏹ 停止请求已发送...")
