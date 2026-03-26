"""
配置面板（浅色主题 + Microsoft YaHei UI）
设置源目录、输出目录、模型等参数
操作模式固定为 copy（仅复制，不修改源文件）

源文件安全：
  - 源目录仅用于读取文件内容，程序不会修改任何源文件
  - 所有文件操作（复制、目录创建）仅在输出目录进行
"""
import threading
from pathlib import Path
from tkinter import filedialog
from typing import Callable, List

import customtkinter as ctk

from gui.theme import (
    C_BG, C_CARD, C_CARD2, C_BORDER,
    C_ACCENT, C_ACCENT_H, C_TEXT, C_SUBTEXT, C_MUTED,
    C_SUCCESS, C_DANGER, C_WARN,
    C_DANGER_BG,
    C_DROPDOWN_FG, C_DROPDOWN_BTN, C_DROPDOWN_HOVER,
    C_DROPDOWN_TEXT, C_DROPDOWN_BORDER,
    font_title, font_section, font_body, font_body_bold, font_sub, font_small, font_small_bold,
    font_btn, font_btn_large, font_mono,
    apply_borderless_scrollbar,
)


class ConfigPanel(ctk.CTkFrame):
    def __init__(self, master, app, on_start: Callable):
        super().__init__(master, fg_color=C_BG, corner_radius=0)
        self.app = app
        self.on_start = on_start

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self._source_vars: List[ctk.StringVar] = []
        self._build()
        self._load_config()

    def _build(self):
        scroll = ctk.CTkScrollableFrame(self, fg_color=C_BG, corner_radius=0)
        scroll.grid(row=0, column=0, sticky="nsew", padx=0, pady=0)
        scroll.grid_columnconfigure(0, weight=1)
        apply_borderless_scrollbar(scroll)

        # ── 标题 ──
        ctk.CTkLabel(
            scroll, text="运行配置",
            font=font_title(),
            text_color=C_TEXT,
        ).grid(row=0, column=0, sticky="w", padx=36, pady=(28, 2))
        ctk.CTkLabel(
            scroll,
            text="设置源目录和输出目录，然后点击下方按钮开始处理。",
            font=font_sub(),
            text_color=C_SUBTEXT,
            wraplength=700,
        ).grid(row=1, column=0, sticky="w", padx=36, pady=(0, 4))

        # 源文件安全提示
        safety_badge = ctk.CTkFrame(
            scroll, fg_color=C_CARD2, corner_radius=8, height=32
        )
        safety_badge.grid(row=2, column=0, sticky="ew", padx=36, pady=(0, 20))
        safety_badge.grid_propagate(False)
        ctk.CTkLabel(
            safety_badge,
            text="🔒  源文件只读保护：仅读取源文件内容，所有操作均为复制，不会修改任何源文件",
            font=font_sub(),
            text_color=C_ACCENT,
        ).pack(side="left", padx=14, pady=6)

        row = 3

        # ── 源目录 ──
        row = self._section(scroll, row, "📁  源目录（仅读取）")
        src_card = ctk.CTkFrame(scroll, fg_color=C_CARD, corner_radius=12,
                                border_width=1, border_color=C_BORDER)
        src_card.grid(row=row, column=0, sticky="ew", padx=36, pady=(0, 4))
        src_card.grid_columnconfigure(0, weight=1)
        row += 1

        self._source_rows_frame = ctk.CTkFrame(src_card, fg_color="transparent")
        self._source_rows_frame.grid(row=0, column=0, sticky="ew", padx=12, pady=8)
        self._source_rows_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkButton(
            src_card,
            text="+ 添加目录",
            width=100, height=32,
            fg_color=C_CARD2, hover_color=C_BORDER,
            text_color=C_ACCENT,
            border_width=1, border_color=C_BORDER,
            font=font_body(),
            command=self._add_source_row,
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 10))

        # ── 输出目录 ──
        row = self._section(scroll, row, "📂  输出目录（复制目标）")
        out_card = ctk.CTkFrame(scroll, fg_color=C_CARD, corner_radius=12,
                                border_width=1, border_color=C_BORDER)
        out_card.grid(row=row, column=0, sticky="ew", padx=36, pady=(0, 4))
        out_card.grid_columnconfigure(0, weight=1)
        row += 1

        self.output_var = ctk.StringVar()
        self._path_row(out_card, self.output_var, "选择输出目录")

        # ── 模型配置 ──
        row = self._section(scroll, row, "🤖  模型配置")
        model_card = ctk.CTkFrame(scroll, fg_color=C_CARD, corner_radius=12,
                                  border_width=1, border_color=C_BORDER)
        model_card.grid(row=row, column=0, sticky="ew", padx=36, pady=(0, 4))
        model_card.grid_columnconfigure(1, weight=1)
        row += 1

        self._available_models = self._get_models()

        ctk.CTkLabel(model_card, text="主分类模型（多模态）",
                     font=font_body(),
                     text_color=C_SUBTEXT,
                     ).grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="w")
        self.vision_model_var = ctk.StringVar()
        ctk.CTkOptionMenu(
            model_card,
            values=self._available_models or ["qwen3-vl:8b"],
            variable=self.vision_model_var,
            font=font_body(),
            fg_color=C_DROPDOWN_FG, button_color=C_DROPDOWN_BTN,
            button_hover_color=C_DROPDOWN_HOVER,
            text_color=C_DROPDOWN_TEXT,
            corner_radius=8,
            dropdown_fg_color=C_CARD,
            dropdown_text_color=C_TEXT,
            dropdown_font=font_body(),
        ).grid(row=0, column=1, padx=(0, 16), pady=(14, 6), sticky="ew")

        ctk.CTkLabel(model_card, text="文本快速模型",
                     font=font_body(),
                     text_color=C_SUBTEXT,
                     ).grid(row=1, column=0, padx=(16, 8), pady=(0, 14), sticky="w")
        self.text_model_var = ctk.StringVar()
        ctk.CTkOptionMenu(
            model_card,
            values=self._available_models or ["qwen3:latest"],
            variable=self.text_model_var,
            font=font_body(),
            fg_color=C_DROPDOWN_FG, button_color=C_DROPDOWN_BTN,
            button_hover_color=C_DROPDOWN_HOVER,
            text_color=C_DROPDOWN_TEXT,
            corner_radius=8,
            dropdown_fg_color=C_CARD,
            dropdown_text_color=C_TEXT,
            dropdown_font=font_body(),
        ).grid(row=1, column=1, padx=(0, 16), pady=(0, 14), sticky="ew")

        # ── 高级选项 ──
        row = self._section(scroll, row, "⚙️  高级选项")
        opt_card = ctk.CTkFrame(scroll, fg_color=C_CARD, corner_radius=12,
                                border_width=1, border_color=C_BORDER)
        opt_card.grid(row=row, column=0, sticky="ew", padx=36, pady=(0, 4))
        opt_card.grid_columnconfigure(1, weight=1)
        row += 1

        # 置信度阈值
        ctk.CTkLabel(opt_card, text="置信度阈值",
                     font=font_body(),
                     text_color=C_SUBTEXT,
                     ).grid(row=0, column=0, padx=(16, 8), pady=(14, 6), sticky="w")
        threshold_inner = ctk.CTkFrame(opt_card, fg_color="transparent")
        threshold_inner.grid(row=0, column=1, padx=(0, 16), pady=(14, 6), sticky="w")
        self.threshold_var = ctk.DoubleVar(value=0.65)
        self.threshold_label = ctk.CTkLabel(
            threshold_inner, text="0.65",
            font=font_body_bold(),
            text_color=C_ACCENT, width=40,
        )
        self.threshold_label.pack(side="left", padx=(0, 8))
        ctk.CTkSlider(
            threshold_inner,
            from_=0.3, to=0.95, number_of_steps=13,
            variable=self.threshold_var,
            width=180,
            button_color=C_ACCENT,
            button_hover_color=C_ACCENT_H,
            progress_color=C_ACCENT,
            command=lambda v: self.threshold_label.configure(text=f"{v:.2f}"),
        ).pack(side="left")
        ctk.CTkLabel(
            threshold_inner, text="低于此值标记待确认",
            font=font_small(),
            text_color=C_SUBTEXT,
        ).pack(side="left", padx=(8, 0))

        # 跳过缓存
        ctk.CTkLabel(opt_card, text="缓存策略",
                     font=font_body(),
                     text_color=C_SUBTEXT,
                     ).grid(row=1, column=0, padx=(16, 8), pady=(6, 6), sticky="w")
        self.skip_cached_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            opt_card,
            text="跳过已处理文件（使用缓存结果）",
            variable=self.skip_cached_var,
            font=font_body(),
            text_color=C_TEXT,
            checkbox_width=20, checkbox_height=20,
        ).grid(row=1, column=1, padx=(0, 16), pady=(6, 6), sticky="w")

        # 自动修改文件名
        ctk.CTkLabel(opt_card, text="文件名",
                     font=font_body(),
                     text_color=C_SUBTEXT,
                     ).grid(row=2, column=0, padx=(16, 8), pady=(6, 14), sticky="w")
        self.auto_rename_var = ctk.BooleanVar(value=False)
        rename_cb = ctk.CTkCheckBox(
            opt_card,
            text="自动修改文件名（文件名与内容无关时重命名）",
            variable=self.auto_rename_var,
            font=font_body(),
            text_color=C_TEXT,
            checkbox_width=20, checkbox_height=20,
        )
        rename_cb.grid(row=2, column=1, padx=(0, 16), pady=(6, 14), sticky="w")
        ctk.CTkLabel(
            opt_card,
            text="默认保持原始文件名不变",
            font=font_small(),
            text_color=C_MUTED,
        ).grid(row=3, column=1, padx=(0, 16), pady=(0, 14), sticky="w")

        # ── 底部按钮 ──
        btn_frame = ctk.CTkFrame(scroll, fg_color="transparent")
        btn_frame.grid(row=row, column=0, sticky="ew", padx=36, pady=(24, 36))
        row += 1

        self.preview_btn = ctk.CTkButton(
            btn_frame,
            text="🔍  预览分类",
            font=font_btn_large(),
            height=48, width=240,
            fg_color=C_CARD, hover_color=C_CARD2,
            text_color=C_ACCENT,
            border_width=2, border_color=C_ACCENT,
            command=lambda: self._start(dry_run=True),
        )
        self.preview_btn.pack(side="left", padx=(0, 12))

        self.execute_btn = ctk.CTkButton(
            btn_frame,
            text="📋  复制到目标目录",
            font=font_btn_large(),
            height=48, width=240,
            fg_color=C_ACCENT, hover_color=C_ACCENT_H,
            text_color="#ffffff",
            command=lambda: self._start(dry_run=False),
        )
        self.execute_btn.pack(side="left")

    # ─────────────────────────────────────────────
    # 辅助方法
    # ─────────────────────────────────────────────
    def _section(self, parent, row, title):
        ctk.CTkLabel(
            parent, text=title,
            font=font_section(),
            text_color=C_TEXT,
        ).grid(row=row, column=0, sticky="w", padx=36, pady=(20, 6))
        return row + 1

    def _path_row(self, parent, var: ctk.StringVar, btn_text: str, is_dir=True):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="ew", padx=12, pady=10)
        frame.grid_columnconfigure(0, weight=1)

        entry = ctk.CTkEntry(
            frame, textvariable=var,
            placeholder_text="请选择目录...",
            font=font_body(),
            fg_color=C_CARD2, border_color=C_BORDER,
            text_color=C_TEXT,
            height=38,
        )
        entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        def browse():
            d = filedialog.askdirectory(title=btn_text)
            if d:
                var.set(d)

        ctk.CTkButton(
            frame, text="浏览", width=64, height=38,
            fg_color=C_CARD2, hover_color=C_BORDER,
            text_color=C_ACCENT,
            border_width=1, border_color=C_BORDER,
            font=font_body(),
            command=browse,
        ).grid(row=0, column=1)

    def _add_source_row(self, path: str = ""):
        idx = len(self._source_vars)
        var = ctk.StringVar(value=path)
        self._source_vars.append(var)

        row_frame = ctk.CTkFrame(self._source_rows_frame, fg_color="transparent")
        row_frame.grid(row=idx, column=0, sticky="ew", pady=3)
        row_frame.grid_columnconfigure(0, weight=1)

        entry = ctk.CTkEntry(
            row_frame, textvariable=var,
            placeholder_text=f"源目录 {idx+1}...",
            font=font_body(),
            fg_color=C_CARD2, border_color=C_BORDER,
            text_color=C_TEXT,
            height=38,
        )
        entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        def browse_src():
            d = filedialog.askdirectory(title="选择源目录")
            if d:
                var.set(d)

        ctk.CTkButton(
            row_frame, text="浏览", width=64, height=38,
            fg_color=C_CARD2, hover_color=C_BORDER,
            text_color=C_ACCENT,
            border_width=1, border_color=C_BORDER,
            font=font_body(),
            command=browse_src,
        ).grid(row=0, column=1, padx=(0, 8))

        def remove():
            self._source_vars.remove(var)
            row_frame.destroy()

        if idx > 0:
            ctk.CTkButton(
                row_frame, text="✕", width=38, height=38,
                fg_color=C_DANGER_BG, hover_color="#fee2e2",
                text_color=C_DANGER,
                font=font_body(),
                command=remove,
            ).grid(row=0, column=2)

    def _get_models(self):
        try:
            from models.ollama_client import OllamaClient
            return OllamaClient().list_models()
        except Exception:
            return []

    def _load_config(self):
        try:
            from config import get_config
            cfg = get_config()
            for d in cfg["paths"]["source_dirs"]:
                self._add_source_row(d)
            self.output_var.set(cfg["paths"]["output_dir"])
            self.vision_model_var.set(cfg["ollama"]["vision_model"])
            self.text_model_var.set(cfg["ollama"]["text_model"])
            t = cfg["classification"]["confidence_threshold"]
            self.threshold_var.set(t)
            self.threshold_label.configure(text=f"{t:.2f}")
        except Exception:
            if not self._source_vars:
                self._add_source_row()

    def _start(self, dry_run: bool):
        sources = [v.get() for v in self._source_vars if v.get().strip()]
        output = self.output_var.get().strip()

        if not sources:
            self._show_error("请至少添加一个源目录")
            return
        if not output:
            self._show_error("请设置输出目录")
            return

        # 固定 copy 模式，不暴露给用户
        config = {
            "source_dirs": sources,
            "output_dir": output,
            "vision_model": self.vision_model_var.get(),
            "text_model": self.text_model_var.get(),
            "mode": "copy",
            "confidence_threshold": self.threshold_var.get(),
            "skip_cached": self.skip_cached_var.get(),
            "auto_rename": self.auto_rename_var.get(),
            "dry_run": dry_run,
        }
        self.on_start(config)

    def _show_error(self, msg: str):
        import tkinter.messagebox as mb
        mb.showerror("配置错误", msg)
