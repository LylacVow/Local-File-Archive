"""
Local File Archive 全局主题配置
- 字体规范（统一使用 Microsoft YaHei UI，渲染最清晰）
- 颜色体系（浅色主题，高对比度）
- 控件样式预设

字体选择理由：
  - Microsoft YaHei UI：Windows 原生中文字体，ClearType 渲染质量最佳
  - Consolas：Windows 原生等宽字体，日志/代码显示专用
  - 不使用 CTkFont 默认字体（模糊、粗细不一致）

字号规范：
  - 标题：20px bold
  - 面板标题：18px bold
  - 区块标题：14px bold
  - 正文/标签：13px
  - 次级文字/说明：12px
  - 最小文字：11px
"""
import customtkinter as ctk

# ── 初始化主题 ──────────────────────────────────
ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

# ── 字体 ────────────────────────────────────────
FONT_FAMILY = "Microsoft YaHei UI"
FONT_MONO = "Consolas"

# 字号预设
def font_title():
    """页面大标题 20px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=20, weight="bold")

def font_panel():
    """面板标题 18px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold")

def font_section():
    """区块小标题 14px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold")

def font_body():
    """正文/标签 13px"""
    return ctk.CTkFont(family=FONT_FAMILY, size=13)

def font_body_bold():
    """正文加粗 13px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold")

def font_sub():
    """次级文字/说明 12px"""
    return ctk.CTkFont(family=FONT_FAMILY, size=12)

def font_small():
    """最小文字 11px"""
    return ctk.CTkFont(family=FONT_FAMILY, size=11)

def font_small_bold():
    """最小文字加粗 11px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold")

def font_mono(size=12):
    """等宽字体"""
    return ctk.CTkFont(family=FONT_MONO, size=size)

def font_btn():
    """按钮文字 13px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold")

def font_btn_large():
    """大按钮文字 14px bold"""
    return ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold")


# ── 颜色体系 ────────────────────────────────────
# 原则：背景和文字之间至少 4.5:1 对比度（WCAG AA）

# 背景
C_BG       = "#f8fafc"   # 主背景（极浅灰白）
C_SIDEBAR  = "#ffffff"   # 侧边栏
C_CARD     = "#ffffff"   # 卡片
C_CARD2    = "#f1f5f9"   # 二级背景（输入框底色、工具栏）

# 边框与分割（从 #e2e8f0 提亮到 #d1d5db，增加可见性）
C_BORDER   = "#d1d5db"

# 强调色
C_ACCENT   = "#3b82f6"   # 主强调（蓝色）
C_ACCENT_H = "#2563eb"   # 蓝色悬停/按压
C_ACCENT2  = "#10b981"   # 次强调（翠绿）
C_ACCENT2_H = "#059669"  # 绿色悬停

# 文字（对比度充足）
C_TEXT     = "#1e293b"   # 主文字（深灰蓝，对比度 12.6:1）
C_SUBTEXT  = "#475569"   # 次文字（中灰，对比度 6.9:1，原 #64748b 只有 4.5:1 勉强达标）
C_MUTED    = "#94a3b8"   # 极淡提示文字

# 语义色
C_SUCCESS  = "#16a34a"   # 成功绿
C_SUCCESS_BG = "#f0fdf4" # 成功背景
C_WARN     = "#d97706"   # 警告琥珀（从 #f59e0b 加深）
C_WARN_BG  = "#fffbeb"   # 警告背景
C_DANGER   = "#dc2626"   # 错误红
C_DANGER_BG = "#fef2f2"  # 错误背景
C_JUNK     = "#78859b"   # 垃圾灰（从 #94a3b8 加深，提升可见性）
C_JUNK_BG  = "#f1f5f9"   # 垃圾背景

# 标签色
C_TAG_BG   = "#eff6ff"   # 关键词标签背景

# 下拉框主题（OptionMenu）
C_DROPDOWN_FG      = C_CARD2          # 下拉框背景
C_DROPDOWN_BTN     = "#e2e8f0"        # 下拉按钮背景（稍深于框体）
C_DROPDOWN_HOVER   = C_BORDER         # 下拉按钮悬停
C_DROPDOWN_TEXT    = C_TEXT           # 下拉框文字
C_DROPDOWN_BORDER  = C_BORDER         # 下拉框边框

# 权限提升相关
C_PRIV_NONE    = C_WARN               # 未提权（警告色）
C_PRIV_GRANTED = C_SUCCESS            # 已提权（成功色）
C_PRIV_BG      = C_CARD2              # 权限按钮背景


# ── 无边框滚动条样式 ─────────────────────────────
# 用于 CTkScrollableFrame / CTkTextbox，去掉轨道轮廓线，仅保留圆角滑块
SCROLLBAR_STYLE = {
    "scrollbar_corner_radius": 6,
    "scrollbar_fg_color": "#c8ccd4",      # 滑块颜色
    "scrollbar_button_hover_color": "#8b8f97",  # 滑块悬停
}


def apply_borderless_scrollbar(widget):
    """
    将 CTkScrollableFrame 或 CTkTextbox 的滚动条设为无边框样式。
    在 widget 创建后调用，通过 after(50) 确保 Canvas/Text 已初始化。
    """
    def _apply():
        try:
            # CTkScrollableFrame
            if hasattr(widget, '_parent_canvas'):
                canvas = widget._parent_canvas
                sb_list = [c for c in canvas.winfo_children()
                           if isinstance(c, ctk.CTkScrollbar)]
                for sb in sb_list:
                    sb.configure(
                        fg_color="#c8ccd4",
                        button_hover_color="#8b8f97",
                    )
                # canvas 本身去掉 highlight
                canvas.configure(highlightthickness=0)
            # CTkTextbox
            elif hasattr(widget, '_textbox'):
                inner = widget._textbox
                sb_list = [c for c in inner.winfo_children()
                           if isinstance(c, ctk.CTkScrollbar)]
                for sb in sb_list:
                    sb.configure(
                        fg_color="#c8ccd4",
                        button_hover_color="#8b8f97",
                    )
        except Exception:
            pass
    widget.after(50, _apply)
