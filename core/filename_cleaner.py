"""
文件名净化模块
- 检测乱码字符并去除
- 处理临时文件前缀（~$、.~等）
- 保持语言风格（中文/英文）
- 避免重名（追加序号）
"""
import re
import unicodedata
from pathlib import Path
from typing import Set


# 系统临时文件前缀特征
_TEMP_PREFIXES = ("~$", ".~", "._", "tmp_", "temp_", "~wrl")

# 无意义字符模式（保留中文、英文字母、数字、常用标点）
_KEEP_PATTERN = re.compile(
    u'[^\u4e00-\u9fff\u3000-\u303f\uff00-\uffef'
    u'a-zA-Z0-9'
    u'\\s\\-_\\.\\(\\)\\[\\]\uff08\uff09\u3010\u3011\u300a\u300b'
    u'\u3001\u3002\uff01\uff1f\uff1a\uff1b]'
)

# 连续空白/分隔符
_MULTI_SEP = re.compile(r'[\s_\-]{2,}')


def is_temp_file(name: str) -> bool:
    """判断是否为系统临时文件"""
    lower = name.lower()
    # Windows Office 临时文件名实际带 ~$ 前缀（如 ~$Report.docx）
    if name.startswith("~$") or name.startswith("~"):
        return True
    return any(lower.startswith(p) for p in _TEMP_PREFIXES)


def is_garbled(stem: str) -> bool:
    """
    判断文件名（不含扩展名）是否为乱码
    策略：随机ASCII串 / 含大量奇异Unicode / 极短无意义
    """
    if not stem or len(stem.strip()) == 0:
        return True
    stem = stem.strip()

    # 极短（1-2字符且不是正常缩写）
    if len(stem) <= 2 and not re.match(r'^[a-zA-Z\u4e00-\u9fff]{1,2}$', stem):
        return True

    # 检测奇异Unicode（不在常用中文/英文/数字/标点范围）
    total = len(stem)
    weird = sum(
        1 for c in stem
        if (
            ord(c) > 127
            and not (0x4e00 <= ord(c) <= 0x9fff)   # 中文
            and not (0x3000 <= ord(c) <= 0x303f)   # 中文标点
            and not (0xff00 <= ord(c) <= 0xffef)   # 全角
            and not unicodedata.category(c).startswith('L')  # 其他字母
        )
    )
    if total > 3 and weird / total > 0.35:
        return True

    # 纯ASCII随机串判断（无元音，过长）
    ascii_only = re.sub(r'[^a-zA-Z]', '', stem)
    if len(ascii_only) >= 10:
        vowel_ratio = sum(1 for c in ascii_only.lower() if c in 'aeiou') / len(ascii_only)
        if vowel_ratio < 0.08:
            return True

    return False


def clean_filename(stem: str) -> str:
    """
    清理文件名（不含扩展名）：
    1. 去除临时文件前缀
    2. 去除乱码字符
    3. 规范化空白和分隔符
    """
    # 去除临时前缀
    lower = stem.lower()
    for prefix in _TEMP_PREFIXES:
        if lower.startswith(prefix):
            stem = stem[len(prefix):]
            break

    # 去除乱码字符（保留有意义字符）
    stem = _KEEP_PATTERN.sub('', stem)

    # 规范化分隔符
    stem = _MULTI_SEP.sub('_', stem)
    stem = stem.strip('_-. ')

    return stem or "unnamed"


def make_final_name(
    original_name: str,
    clean_stem: str,
    suggested_stem: str,
    ext: str,
    existing_names: Set[str],
    allow_rename: bool = True,
) -> str:
    """
    决定最终文件名：
    - allow_rename=False → 保持原始文件名不变（仅处理重名冲突）
    - allow_rename=True（默认）→
      - 如果 clean_stem 有效 → 使用
      - 如果 clean_stem 仍是乱码 → 使用 suggested_stem（AI建议）
      - 确保不与 existing_names 重名（追加 _01, _02 ...）
    """
    if allow_rename:
        # 决定基础名
        if clean_stem and not is_garbled(clean_stem):
            base = clean_stem
        elif suggested_stem and not is_garbled(suggested_stem):
            base = clean_filename(suggested_stem)  # 也要净化AI建议名
        else:
            base = "document"

        # 截断过长文件名
        if len(base) > 80:
            base = base[:80].rstrip('_- ')
    else:
        # 不重命名：直接用原始文件名（去掉扩展名再拼回去）
        from pathlib import Path as P
        base = P(original_name).stem
        if not base:
            base = "document"

    # 避免重名
    candidate = f"{base}{ext}"
    if candidate.lower() not in {n.lower() for n in existing_names}:
        return candidate

    counter = 1
    while True:
        candidate = f"{base}_{counter:02d}{ext}"
        if candidate.lower() not in {n.lower() for n in existing_names}:
            return candidate
        counter += 1
