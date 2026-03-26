"""
Local File Archive GUI 主应用
浅色主题，三面板布局：
  左：导航侧边栏
  右：配置面板 / 处理面板 / 结果面板

安全原则：
  - 源文件只读保护：程序仅读取源文件内容用于分类，不修改任何源文件
  - 所有文件操作（复制）仅发生在输出目录
"""
import ctypes
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import customtkinter as ctk

from gui.theme import (
    C_BG, C_SIDEBAR, C_CARD2, C_BORDER,
    C_ACCENT, C_TEXT, C_SUBTEXT, C_MUTED,
    C_SUCCESS, C_DANGER,
    font_title, font_section, font_body, font_sub, font_small, font_small_bold,
    font_btn,
)
from gui.panels.config_panel import ConfigPanel
from gui.panels.progress_panel import ProgressPanel
from gui.panels.result_panel import ResultPanel
from core.cache import MetadataDB


def is_admin() -> bool:
    """检查当前进程是否具有管理员权限"""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def request_admin_and_restart():
    """请求管理员权限并重启进程（UAC 提示框）"""
    try:
        # 使用 ShellExecuteW 触发 UAC 提升对话框
        # 参数: hwnd=0, operation="runas", file=sys.executable, params=命令行参数, directory=工作目录, show=0(隐藏)
        params = " ".join(f'"{a}"' for a in sys.argv)
        work_dir = str(Path(__file__).parent.parent)
        ret = ctypes.windll.shell32.ShellExecuteW(
            0, "runas", sys.executable, params, work_dir, 0
        )
        # 返回值 > 32 表示成功（用户同意了 UAC）
        if ret > 32:
            sys.exit(0)  # 关闭当前普通权限进程
        else:
            return False  # 用户拒绝了 UAC
    except Exception:
        return False


class FileAIApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Local File Archive — 智能文档整理")
        self.geometry("1200x760")
        self.minsize(960, 640)
        self.configure(fg_color=C_BG)

        # 当前激活面板
        self._active_panel = None
        self._panels = {}
        self._is_admin = is_admin()

        self._build_layout()
        self._show_panel("config")

        # 窗口居中
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

    # ─────────────────────────────────────────────
    # 布局搭建
    # ─────────────────────────────────────────────
    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ── 侧边栏 ──
        self.sidebar = ctk.CTkFrame(
            self, width=210, corner_radius=0, fg_color=C_SIDEBAR
        )
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_rowconfigure(10, weight=1)
        # 右边框
        border = ctk.CTkFrame(self.sidebar, width=1, fg_color=C_BORDER, corner_radius=0)
        border.place(relx=1, rely=0, relwidth=1, relheight=1)
        self._build_sidebar()

        # ── 主内容区 ──
        self.content = ctk.CTkFrame(self, corner_radius=0, fg_color=C_BG)
        self.content.grid(row=0, column=1, sticky="nsew", padx=0, pady=0)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        # 创建所有面板
        self._panels["config"] = ConfigPanel(
            self.content, app=self,
            on_start=self._on_start_processing
        )
        self._panels["progress"] = ProgressPanel(
            self.content, app=self,
            on_finish=lambda: self._show_panel("result")
        )
        self._panels["result"] = ResultPanel(
            self.content, app=self,
            on_rerun=lambda: self._show_panel("config")
        )

        for panel in self._panels.values():
            panel.grid(row=0, column=0, sticky="nsew")

    def _build_sidebar(self):
        # Logo / 标题
        logo_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        logo_frame.grid(row=0, column=0, padx=18, pady=(24, 8), sticky="ew")

        ctk.CTkLabel(
            logo_frame,
            text="Local File Archive",
            font=font_title(),
            text_color=C_ACCENT,
        ).pack(anchor="w")
        ctk.CTkLabel(
            logo_frame,
            text="智能文档整理",
            font=font_body(),
            text_color=C_SUBTEXT,
        ).pack(anchor="w", pady=(2, 0))

        # 分割线
        ctk.CTkFrame(self.sidebar, height=1, fg_color=C_BORDER).grid(
            row=1, column=0, sticky="ew", padx=14, pady=12
        )

        # 导航按钮
        nav_items = [
            ("config",   "⚙️  配置"),
            ("progress", "📋  处理"),
            ("result",   "📊  结果"),
        ]
        self._nav_buttons = {}
        for i, (key, label) in enumerate(nav_items):
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                anchor="w",
                font=font_body(),
                fg_color="transparent",
                hover_color=C_CARD2,
                text_color=C_SUBTEXT,
                height=44,
                corner_radius=8,
                command=lambda k=key: self._show_panel(k),
            )
            btn.grid(row=i + 2, column=0, padx=10, pady=2, sticky="ew")
            self._nav_buttons[key] = btn

        # 底部分割线
        ctk.CTkFrame(self.sidebar, height=1, fg_color=C_BORDER).grid(
            row=5, column=0, sticky="ew", padx=14, pady=12
        )

        # 底部信息
        info_frame = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        info_frame.grid(row=10, column=0, padx=18, pady=(0, 8), sticky="sw")

        # Ollama 状态
        self.ollama_status = ctk.CTkLabel(
            info_frame,
            text="● Ollama 检查中...",
            font=font_small(),
            text_color=C_SUBTEXT,
        )
        self.ollama_status.pack(anchor="w")

        # 异步检查 Ollama
        threading.Thread(target=self._check_ollama, daemon=True).start()

        # 清理缓存按钮
        clear_btn = ctk.CTkButton(
            self.sidebar,
            text="🗑️  清理缓存",
            anchor="w",
            font=font_body(),
            fg_color="transparent",
            hover_color=C_CARD2,
            text_color=C_SUBTEXT,
            height=44,
            corner_radius=8,
            command=self._clear_cache,
        )
        clear_btn.grid(row=11, column=0, padx=10, pady=(0, 16), sticky="ew")

    def _check_ollama(self):
        from models.ollama_client import OllamaClient
        ok = OllamaClient().is_available()
        color = C_SUCCESS if ok else C_DANGER
        text = "● Ollama 在线" if ok else "● Ollama 未就绪"
        self.after(0, lambda: self.ollama_status.configure(text=text, text_color=color))

    def _request_elevation(self):
        """请求管理员权限提升"""
        import tkinter.messagebox as mb
        result = mb.askyesno(
            "提升读取权限",
            "点击「是」将请求 Windows 管理员权限（UAC 提示）。\n\n"
            "提升权限后，程序可以读取受保护的文件夹\n"
            "（如其他用户目录、系统目录等）。\n\n"
            "源文件只读保护仍然有效，程序不会修改任何源文件。\n\n"
            "请求授权后当前窗口将关闭并自动重启。",
            icon="info",
        )
        if result:
            request_admin_and_restart()

    def _clear_cache(self):
        """清理 AI 分类缓存（元数据库记录），不影响源文件"""
        import tkinter.messagebox as mb
        result = mb.askyesno(
            "清理缓存",
            "此操作将清空所有已缓存的 AI 分类结果，包括：\n\n"
            "  • 文件分类、摘要、关键词\n"
            "  • 垃圾判断、文件名建议\n\n"
            "下次处理相同文件时，将重新调用 AI 推理。\n\n"
            "⚠️ 不会删除或修改任何源文件。\n\n"
            "确定要清理吗？",
            icon="warning",
        )
        if not result:
            return
        try:
            db = MetadataDB()
            count_before = len(db.all_records())
            db.clear()
            db.close()
            msg = f"已清理 {count_before} 条缓存记录。"
            mb.showinfo("清理完成", msg)
        except Exception as e:
            mb.showerror("清理失败", f"清理缓存时出错：\n{e}")

    # ─────────────────────────────────────────────
    # 面板切换
    # ─────────────────────────────────────────────
    def _show_panel(self, key: str):
        for k, panel in self._panels.items():
            panel.grid_remove()
            # 切换离开 result 面板时停止自动刷新
            if k == "result" and key != "result":
                panel.stop_auto_refresh()
        if key in self._panels:
            self._panels[key].grid()
            self._active_panel = key
            # 切换到 result 面板时启动自动刷新
            if key == "result":
                self._panels["result"].refresh()

        # 更新导航按钮高亮
        for k, btn in self._nav_buttons.items():
            if k == key:
                btn.configure(fg_color=C_CARD2, text_color=C_ACCENT)
            else:
                btn.configure(fg_color="transparent", text_color=C_SUBTEXT)

    # ─────────────────────────────────────────────
    # 开始处理回调
    # ─────────────────────────────────────────────
    def _on_start_processing(self, config: dict):
        self._show_panel("progress")
        self._panels["progress"].start(config)


def run_app():
    app = FileAIApp()
    app.mainloop()
