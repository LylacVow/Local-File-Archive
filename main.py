"""
Local File Archive GUI 启动入口
pythonw 兼容：无 stdout/stderr 时安全重定向，异常时弹窗报错
"""
import os
import sys
import traceback
from pathlib import Path

# 确保项目根目录在 Python 路径中
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

# ─────────────────────────────────────────────
# pythonw 模式下安全重定向 stdout / stderr
# ─────────────────────────────────────────────
def _safe_redirect(file_name: str, mode: str = "a"):
    """安全地将 sys.stdout 或 sys.stderr 重定向到日志文件。
    如果日志目录不存在则自动创建；创建失败则静默忽略（不崩溃）。"""
    try:
        log_dir = ROOT / "logs"
        log_dir.mkdir(exist_ok=True)
        handle = open(log_dir / file_name, mode, encoding="utf-8", errors="replace")
        return handle
    except Exception:
        # 极端情况：连日志都写不了，返回 DevNull 级别的黑洞
        try:
            return open(os.devnull, "w")
        except Exception:
            return None

if sys.stdout is None:
    sys.stdout = _safe_redirect("stdout.log")

if sys.stderr is None:
    sys.stderr = _safe_redirect("stderr.log")


# ─────────────────────────────────────────────
# 异常弹窗（pythonw 模式下用户看不到控制台输出）
# ─────────────────────────────────────────────
def _show_error(title: str, message: str):
    """尝试用 tkinter 弹窗显示错误信息，失败则写入 stderr"""
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()  # 隐藏主窗口
        root.attributes("-topmost", True)
        messagebox.showerror(title, message)
        root.destroy()
    except Exception:
        # tkinter 都不可用，写入 stderr（此时可能已重定向到日志）
        if sys.stderr:
            sys.stderr.write(f"[ERROR] {title}\n{message}\n")


def run_app():
    """启动 GUI 主应用，捕获所有异常并弹窗提示"""
    try:
        from gui.app import FileAIApp
        app = FileAIApp()
        app.mainloop()
    except SystemExit:
        # SystemExit 是正常退出（如权限提升后 sys.exit(0)），不弹窗
        raise
    except Exception as e:
        tb = traceback.format_exc()
        error_msg = (
            f"Local File Archive 启动失败：\n\n"
            f"{type(e).__name__}: {e}\n\n"
            f"详细信息已写入 logs/stderr.log\n\n"
            f"常见解决方法：\n"
            f"  1. 确认 Python 环境已安装（python --version）\n"
            f"  2. 安装依赖：pip install -r requirements.txt\n"
            f"  3. 确认 Ollama 已安装并运行\n"
            f"  4. 尝试用命令行启动查看详细错误：python main.py"
        )
        # 写入日志
        if sys.stderr:
            sys.stderr.write(f"\n{'='*60}\n{tb}\n{'='*60}\n")
            sys.stderr.flush()
        # 弹窗
        _show_error("Local File Archive 启动失败", error_msg)
        sys.exit(1)


if __name__ == "__main__":
    run_app()
