"""
内容提取器：从各种格式文件中提取文本内容
支持：PDF, DOCX, DOC(OLE), XLSX, PPTX, TEX
增强：从 DOCX/PPTX 中按需提取嵌入图片用于视觉模型识别
增强：低置信度时将文档转为视觉素材重试（纯 Python，不依赖外部软件）
增强：DOC 旧格式(OLE)支持，DOCX 损坏/空文件检测，图片自动压缩

性能优化：
- 图片提取惰性化：文本充足时不提取图片、不送视觉模型
- DOCX 单次遍历：同时收集正文和标题
- PDF 视觉阈值降低：减少不必要的 PDF→图片转换
"""
import io
import logging
import random
import zipfile
from pathlib import Path
from typing import List, Tuple, Optional

from config import get_config
from core.scanner import FileInfo

logger = logging.getLogger(__name__)

# OLE Compound 文件头（旧版 .doc, .xls, .ppt）
_OLE_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
# ZIP 文件头（.docx, .xlsx, .pptx, .zip 等）
_ZIP_MAGIC = b'PK\x03\x04'

# 图片发送给视觉模型前的最大尺寸（像素，长边）
_MAX_IMAGE_PIXELS = 1600

# 文本充足阈值（字符数）：超过此值认为文本足以分类，不需要视觉模型
_TEXT_SUFFICIENT_THRESHOLD = 800

# PDF 视觉识别阈值：文本少于此值才触发 PDF 转图片
_PDF_VISION_THRESHOLD = 200


class ContentExtractor:
    def __init__(self):
        cfg = get_config()
        sp = cfg["sampling"]
        self.head_pages = sp["head_pages"]
        self.random_middle = sp["random_middle_pages"]
        self.tail_pages = sp["tail_pages"]
        self.max_chars = sp["max_chars_per_page"]
        self.large_threshold = sp["large_file_threshold"]

    def extract(self, file_info: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        """提取文件内容（不含图片）。

        返回：(文本内容, None, has_embedded_images)
        - text: 提取的文本
        - images: 始终为 None（图片由 extract_images 按需提取）
        - has_embedded_images: 文件中是否包含可提取的嵌入图片

        调用方根据文本长度决定是否调用 extract_images()。
        """
        ext = file_info.extension
        try:
            if ext == ".pdf":
                return self._extract_pdf(file_info)
            elif ext == ".doc":
                return self._extract_doc(file_info)
            elif ext in (".docx",):
                return self._extract_docx(file_info)
            elif ext in (".xlsx", ".xls"):
                return self._extract_xlsx(file_info)
            elif ext in (".pptx", ".ppt"):
                return self._extract_pptx(file_info)
            elif ext == ".tex":
                return self._extract_tex(file_info)
            else:
                return "", None, False
        except Exception as e:
            logger.error(f"提取失败 {file_info.path}: {e}")
            return "", None, False

    def extract_images(self, file_info: FileInfo, max_count: int = 5) -> List[bytes]:
        """按需提取文件中的嵌入图片（惰性提取）。

        仅当文本不足、需要视觉模型辅助时才调用。
        返回压缩后的图片 bytes 列表。
        """
        ext = file_info.extension
        try:
            if ext == ".pdf":
                return self._extract_pdf_images(file_info, max_count)
            elif ext == ".doc":
                return self._extract_docx_images_from_path(file_info.path, max_count)
            elif ext in (".docx",):
                return self._extract_docx_images_from_path(file_info.path, max_count)
            elif ext in (".pptx", ".ppt"):
                return self._extract_pptx_images(file_info, max_count)
            else:
                return []
        except Exception as e:
            logger.error(f"图片提取失败 {file_info.path}: {e}")
            return []

    @staticmethod
    def text_is_sufficient(text: str) -> bool:
        """判断文本是否足够丰富，不需要视觉模型辅助分类"""
        stripped = text.strip()
        return len(stripped) >= _TEXT_SUFFICIENT_THRESHOLD

    # ──────────────────────────────────────────────
    # PDF
    # ──────────────────────────────────────────────
    def _extract_pdf(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        import pdfplumber

        texts = []
        total = 0

        with pdfplumber.open(fi.path) as pdf:
            total = len(pdf.pages)
            page_indices = self._sample_indices(total)

            for idx in page_indices:
                page = pdf.pages[idx]
                text = page.extract_text() or ""
                texts.append(f"[第{idx+1}页]\n{text[:self.max_chars]}")

        text_result = "\n\n".join(texts)
        # PDF 总是有页面可以转图片
        has_images = total > 0
        return text_result, None, has_images

    def _extract_pdf_images(self, fi: FileInfo, max_count: int) -> List[bytes]:
        """将 PDF 页面转为图片 bytes"""
        try:
            import fitz  # PyMuPDF
            images = []
            doc = fitz.open(str(fi.path))
            cfg = get_config()
            dpi = cfg["sampling"]["image_dpi"]
            mat = fitz.Matrix(dpi / 72, dpi / 72)

            # 如果文本极少，多取几页；否则只取抽样页
            total = len(doc)
            if total == 0:
                doc.close()
                return []

            indices = self._sample_indices(total)
            for idx in indices[:max_count]:
                if idx < len(doc):
                    page = doc[idx]
                    pix = page.get_pixmap(matrix=mat)
                    images.append(pix.tobytes("png"))

            doc.close()
            return self._compress_images(images)
        except ImportError:
            logger.warning("PyMuPDF未安装，无法转换PDF为图片")
            return []
        except Exception as e:
            logger.error(f"PDF转图片失败: {e}")
            return []

    def _pdf_to_images(self, path: Path, indices: List[int]) -> List[bytes]:
        """将PDF指定页面转为图片bytes（低置信度重试用）"""
        try:
            import fitz  # PyMuPDF
            images = []
            doc = fitz.open(str(path))
            cfg = get_config()
            dpi = cfg["sampling"]["image_dpi"]
            mat = fitz.Matrix(dpi / 72, dpi / 72)
            for idx in indices[:3]:
                if idx < len(doc):
                    page = doc[idx]
                    pix = page.get_pixmap(matrix=mat)
                    images.append(pix.tobytes("png"))
            doc.close()
            return images
        except ImportError:
            logger.warning("PyMuPDF未安装，无法转换PDF为图片")
            return []
        except Exception as e:
            logger.error(f"PDF转图片失败: {e}")
            return []

    # ──────────────────────────────────────────────
    # DOC（旧版 OLE 格式）
    # ──────────────────────────────────────────────
    def _extract_doc(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        """提取 .doc 文件内容。

        检测实际格式：
        - ZIP → 当作 .docx 处理
        - OLE → 用 olefile 提取原始文本
        """
        try:
            with open(fi.path, 'rb') as f:
                header = f.read(8)
        except Exception:
            return "", None, False

        if header[:4] == _ZIP_MAGIC:
            logger.info(f"{fi.name}: 检测到ZIP格式，尝试按DOCX提取")
            return self._extract_docx(fi)

        if header[:8] == _OLE_MAGIC:
            return self._extract_doc_ole(fi)

        logger.warning(f"{fi.name}: 未知的 .doc 格式 (header={header[:8].hex()})")
        return "", None, False

    def _extract_doc_ole(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        """用 olefile 从 OLE 格式 .doc 中提取文本。"""
        try:
            import olefile
        except ImportError:
            logger.warning("olefile 未安装，无法读取旧版 .doc 文件")
            return "", None, False

        try:
            ole = olefile.OleFileIO(str(fi.path))
        except Exception as e:
            logger.error(f"olefile 打开失败 {fi.name}: {e}")
            return "", None, False

        try:
            if not ole.exists('WordDocument'):
                logger.warning(f"{fi.name}: OLE 文件中无 WordDocument stream")
                return "", None, False

            doc_stream = ole.openstream('WordDocument').read()

            text_parts = []

            # 策略1：提取 UTF-16LE 编码的文本
            try:
                raw_str = doc_stream.decode('utf-16-le', errors='ignore')
                import re as _re
                readable = _re.findall(r'[\u0020-\u007e\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]{4,}', raw_str)
                if readable:
                    text_parts.append("\n".join(readable))
            except Exception:
                pass

            # 策略2：ASCII/Latin-1
            if not text_parts:
                try:
                    raw_str = doc_stream.decode('latin-1', errors='ignore')
                    import re as _re
                    readable = _re.findall(r'[\u0020-\u007e\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]{6,}', raw_str)
                    if readable:
                        text_parts.append("\n".join(readable))
                except Exception:
                    pass

            # 也从 Data stream 尝试提取
            if not text_parts and ole.exists('Data'):
                try:
                    data_stream = ole.openstream('Data').read()
                    raw_str = data_stream.decode('utf-16-le', errors='ignore')
                    import re as _re
                    readable = _re.findall(r'[\u0020-\u007e\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]{4,}', raw_str)
                    if readable:
                        text_parts.append("\n".join(readable))
                except Exception:
                    pass

            ole.close()

            text = "\n\n".join(text_parts)[:5000] if text_parts else ""
            # OLE 格式无法提取嵌入图片
            return text, None, False
        except Exception as e:
            logger.error(f"OLE 文本提取失败 {fi.name}: {e}")
            return "", None, False

    # ──────────────────────────────────────────────
    # DOCX
    # ──────────────────────────────────────────────
    def _extract_docx(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        """提取 .docx 文件内容（仅文本，不提取图片）。

        单次遍历 doc.paragraphs 同时收集正文和标题。
        """
        from docx import Document

        # 先检查是否是有效的 ZIP
        try:
            with open(fi.path, 'rb') as f:
                header = f.read(4)
            if header[:4] != _ZIP_MAGIC:
                logger.warning(f"{fi.name}: 不是有效的ZIP/DOCX文件")
                return "", None, False
        except Exception:
            return "", None, False

        # 检查 ZIP 内是否包含 word/document.xml
        try:
            with zipfile.ZipFile(fi.path, 'r') as zf:
                names = zf.namelist()
                if 'word/document.xml' not in names:
                    logger.warning(f"{fi.name}: ZIP中无 word/document.xml，可能是普通压缩包")
                    return "", None, False
        except Exception as e:
            logger.error(f"{fi.name}: ZIP读取失败: {e}")
            return "", None, False

        try:
            doc = Document(str(fi.path))
        except Exception as e:
            logger.error(f"{fi.name}: python-docx 打开失败: {e}")
            return "", None, False

        # 单次遍历：同时收集正文和标题
        paragraphs = []
        headings = []
        for p in doc.paragraphs:
            try:
                text = p.text.strip()
                if not text:
                    continue
                # 收集标题
                try:
                    style_name = p.style.name if p.style else None
                    if style_name and style_name.startswith("Heading"):
                        headings.append(text)
                except (AttributeError, TypeError):
                    pass
                paragraphs.append(text)
            except Exception:
                continue

        # 判断是否有嵌入图片（不实际提取）
        has_images = False
        try:
            for rel in doc.part.rels.values():
                if "image" in rel.reltype:
                    try:
                        blob = rel.target_part.blob
                        if blob and len(blob) > 1000:
                            has_images = True
                            break
                    except Exception:
                        continue
        except Exception:
            pass

        if fi.is_large:
            total = len(paragraphs)
            sampled = self._sample_list(paragraphs, total)
        else:
            sampled = paragraphs

        result_parts = []
        if headings:
            result_parts.append("【标题结构】\n" + "\n".join(headings[:15]))
        result_parts.append("【正文抽样】\n" + "\n".join(sampled)[:3000])

        text_result = "\n\n".join(result_parts)
        return text_result, None, has_images

    @staticmethod
    def _extract_docx_images_from_path(path: Path, max_count: int = 5) -> List[bytes]:
        """从 DOCX 路径提取嵌入图片（按需调用）"""
        from docx import Document

        try:
            doc = Document(str(path))
        except Exception as e:
            logger.error(f"DOCX 打开失败（图片提取）: {e}")
            return []

        images = []
        try:
            for rel in doc.part.rels.values():
                if "image" in rel.reltype:
                    blob = rel.target_part.blob
                    if blob and len(blob) > 1000:
                        images.append(blob)
                        if len(images) >= max_count:
                            break
        except Exception as e:
            logger.debug(f"DOCX 图片提取异常: {e}")
        return ContentExtractor._compress_images(images)

    # ──────────────────────────────────────────────
    # XLSX
    # ──────────────────────────────────────────────
    def _extract_xlsx(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        import openpyxl

        wb = openpyxl.load_workbook(str(fi.path), read_only=True, data_only=True)
        parts = []

        for sheet_name in wb.sheetnames[:3]:
            ws = wb[sheet_name]
            rows = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 20:
                    break
                row_text = "\t".join(str(c) if c is not None else "" for c in row)
                if row_text.strip():
                    rows.append(row_text)
            if rows:
                parts.append(f"【Sheet: {sheet_name}】\n" + "\n".join(rows))

        wb.close()
        return "\n\n".join(parts), None, False

    # ──────────────────────────────────────────────
    # PPTX
    # ──────────────────────────────────────────────
    def _extract_pptx(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        """提取 PPTX 文本内容（不提取图片）。"""
        from pptx import Presentation

        prs = Presentation(str(fi.path))
        total = len(prs.slides)
        slide_indices = self._sample_indices(total)

        texts = []
        has_images = False

        for idx in slide_indices:
            slide = prs.slides[idx]
            slide_texts = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        t = para.text.strip()
                        if t:
                            slide_texts.append(t)
                # 检测是否有嵌入图片（不提取）
                if not has_images and hasattr(shape, "image"):
                    try:
                        blob = shape.image.blob
                        if blob and len(blob) > 1000:
                            has_images = True
                    except Exception:
                        pass
            if slide_texts:
                texts.append(f"[幻灯片{idx+1}]\n" + "\n".join(slide_texts[:10]))

        return "\n\n".join(texts), None, has_images

    @staticmethod
    def _extract_pptx_images(fi: FileInfo, max_count: int = 5) -> List[bytes]:
        """从 PPTX 提取嵌入图片（按需调用）"""
        from pptx import Presentation

        try:
            prs = Presentation(str(fi.path))
        except Exception as e:
            logger.error(f"PPTX 打开失败（图片提取）: {e}")
            return []

        images = []
        seen = set()
        for slide in prs.slides:
            for shape in slide.shapes:
                if hasattr(shape, "image"):
                    try:
                        blob = shape.image.blob
                        if blob and len(blob) > 1000:
                            h = hash(blob[:64])
                            if h not in seen:
                                seen.add(h)
                                images.append(blob)
                                if len(images) >= max_count:
                                    return ContentExtractor._compress_images(images)
                    except Exception:
                        pass

        return ContentExtractor._compress_images(images)

    # ──────────────────────────────────────────────
    # TEX
    # ──────────────────────────────────────────────
    def _extract_tex(self, fi: FileInfo) -> Tuple[str, Optional[List[bytes]], bool]:
        """TeX文件：直接读取源码，提取标题/摘要/section"""
        try:
            content = fi.path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            content = fi.path.read_text(encoding="gbk", errors="ignore")

        import re
        parts = []

        title_match = re.search(r"\\title\{([^}]{1,200})\}", content, re.DOTALL)
        if title_match:
            parts.append(f"【标题】{title_match.group(1).strip()}")

        abstract_match = re.search(
            r"\\begin\{abstract\}(.*?)\\end\{abstract\}", content, re.DOTALL
        )
        if abstract_match:
            parts.append(f"【摘要】{abstract_match.group(1).strip()[:800]}")

        sections = re.findall(r"\\(?:section|chapter|subsection)\{([^}]{1,100})\}", content)
        if sections:
            parts.append("【章节】\n" + "\n".join(sections[:20]))

        if not parts:
            parts.append(content[:2000])

        return "\n\n".join(parts), None, False

    # ──────────────────────────────────────────────
    # 图片工具
    # ──────────────────────────────────────────────
    @staticmethod
    def _maybe_resize_image(image_bytes: bytes, max_pixels: int = _MAX_IMAGE_PIXELS) -> bytes:
        """如果图片过大（长边超过 max_pixels），等比缩小后返回 PNG。"""
        try:
            from PIL import Image
            import io as _io

            img = Image.open(_io.BytesIO(image_bytes))
            w, h = img.size

            if max(w, h) <= max_pixels:
                return image_bytes

            ratio = max_pixels / max(w, h)
            new_w = max(int(w * ratio), 100)
            new_h = max(int(h * ratio), 100)

            img_resized = img.resize((new_w, new_h), Image.LANCZOS)

            buf = _io.BytesIO()
            fmt = img.format or 'PNG'
            if fmt.upper() in ('JPEG', 'JPG', 'PNG', 'WEBP', 'GIF', 'BMP'):
                save_fmt = 'JPEG' if fmt.upper() in ('JPEG', 'JPG') else 'PNG'
            else:
                save_fmt = 'PNG'

            if save_fmt == 'JPEG':
                img_resized = img_resized.convert('RGB')
                img_resized.save(buf, format=save_fmt, quality=85)
            else:
                img_resized.save(buf, format=save_fmt)

            result = buf.getvalue()
            logger.debug(f"图片压缩: {w}x{h} → {new_w}x{new_h}, "
                         f"{len(image_bytes)//1024}KB → {len(result)//1024}KB")
            return result
        except ImportError:
            return image_bytes
        except Exception as e:
            logger.debug(f"图片压缩失败: {e}")
            return image_bytes

    @staticmethod
    def _compress_images(images: List[bytes], max_pixels: int = _MAX_IMAGE_PIXELS) -> List[bytes]:
        """批量压缩图片列表"""
        return [ContentExtractor._maybe_resize_image(img, max_pixels) for img in images]

    # ──────────────────────────────────────────────
    # 抽样工具
    # ──────────────────────────────────────────────
    def _sample_indices(self, total: int) -> List[int]:
        """生成抽样页面索引：头部+随机中间+尾部"""
        if total == 0:
            return []

        indices = set()

        for i in range(min(self.head_pages, total)):
            indices.add(i)

        for i in range(max(0, total - self.tail_pages), total):
            indices.add(i)

        middle_start = self.head_pages
        middle_end = total - self.tail_pages
        if middle_end > middle_start:
            middle_pool = list(range(middle_start, middle_end))
            k = min(self.random_middle, len(middle_pool))
            indices.update(random.sample(middle_pool, k))

        return sorted(indices)

    def _sample_list(self, items: List, total: int) -> List:
        """从列表中抽样"""
        indices = self._sample_indices(total)
        return [items[i] for i in indices if i < len(items)]

    # ──────────────────────────────────────────────
    # 通用转图片（低置信度视觉识别补救）
    # ──────────────────────────────────────────────
    def extract_full_for_retry(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """低置信度时进行全量提取或转图片重试，返回 (增强文本, 图片列表)。

        策略（纯 Python，不依赖外部软件）：
        - PDF → PyMuPDF 渲染页面截图 + 文本上下文
        - DOCX → 全量文本（不抽样）+ 提取所有嵌入图片（最多10张）
        - PPTX → 全量文本 + 提取所有嵌入图片（最多10张）
        - XLSX → openpyxl 全量数据 + matplotlib 渲染表格图片
        - TEX → 全量文本
        """
        ext = fi.extension
        if ext == ".pdf":
            return self._retry_pdf(fi)
        elif ext == ".doc":
            return self._retry_doc(fi)
        elif ext in (".docx",):
            return self._retry_docx(fi)
        elif ext in (".pptx", ".ppt"):
            return self._retry_pptx(fi)
        elif ext in (".xlsx", ".xls"):
            return self._retry_xlsx(fi)
        elif ext == ".tex":
            return self._retry_tex(fi)
        else:
            return "", []

    def _retry_pdf(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """PDF 低置信度重试：用 PyMuPDF 渲染页面截图"""
        try:
            import pdfplumber
            with pdfplumber.open(fi.path) as pdf:
                total = len(pdf.pages)
            indices = self._sample_indices(total)
        except Exception:
            indices = [0]

        images = self._pdf_to_images(fi.path, indices)
        text = ""
        try:
            import pdfplumber
            texts = []
            with pdfplumber.open(fi.path) as pdf:
                for idx in indices[:3]:
                    page = pdf.pages[idx]
                    t = page.extract_text() or ""
                    texts.append(f"[第{idx+1}页]\n{t[:self.max_chars]}")
            text = "\n\n".join(texts)
        except Exception:
            pass
        return text, images

    def _retry_doc(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """DOC 旧格式低置信度重试"""
        text, _, _ = self._extract_doc(fi)
        return text, []

    def _retry_docx(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """DOCX 低置信度重试：全量文本 + 全部嵌入图片"""
        from docx import Document

        try:
            doc = Document(str(fi.path))
        except Exception as e:
            logger.error(f"DOCX重试打开失败 {fi.name}: {e}")
            return "", []

        # 全量文本（不抽样），防护样式异常
        all_paragraphs = []
        headings = []
        for p in doc.paragraphs:
            try:
                text = p.text.strip()
                if not text:
                    continue
                try:
                    style_name = p.style.name if p.style else None
                    if style_name and style_name.startswith("Heading"):
                        headings.append(text)
                except (AttributeError, TypeError):
                    pass
                all_paragraphs.append(text)
            except Exception:
                continue

        # 也提取表格内容
        tables_text = []
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                row_text = " | ".join(cells)
                if row_text.strip():
                    tables_text.append(row_text)

        result_parts = []
        if headings:
            result_parts.append("【标题结构】\n" + "\n".join(headings[:20]))
        result_parts.append("【完整正文】\n" + "\n".join(all_paragraphs)[:5000])
        if tables_text:
            result_parts.append("【表格内容】\n" + "\n".join(tables_text[:2000]))

        text = "\n\n".join(result_parts)

        # 全部嵌入图片（提高到 10 张）
        images = self._extract_docx_images_full(doc, max_count=10)

        return text, images

    def _retry_pptx(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """PPTX 低置信度重试：全量文本 + 全部嵌入图片"""
        from pptx import Presentation

        prs = Presentation(str(fi.path))
        texts = []
        images = []

        for idx, slide in enumerate(prs.slides):
            slide_texts = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        t = para.text.strip()
                        if t:
                            slide_texts.append(t)
                if hasattr(shape, "image"):
                    try:
                        blob = shape.image.blob
                        if blob and len(blob) > 1000:
                            images.append(blob)
                    except Exception:
                        pass
            if slide_texts:
                texts.append(f"[幻灯片{idx+1}]\n" + "\n".join(slide_texts[:15]))

        seen = set()
        unique_images = []
        for img in images:
            h = hash(img[:64])
            if h not in seen:
                seen.add(h)
                unique_images.append(img)
                if len(unique_images) >= 10:
                    break

        text = "\n\n".join(texts)[:5000]
        return text, unique_images

    def _retry_xlsx(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """XLSX 低置信度重试：全量数据 + matplotlib 渲染表格图片"""
        import openpyxl

        wb = openpyxl.load_workbook(str(fi.path), read_only=True, data_only=True)
        parts = []

        for sheet_name in wb.sheetnames[:5]:
            ws = wb[sheet_name]
            rows = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 50:
                    break
                row_text = "\t".join(str(c) if c is not None else "" for c in row)
                if row_text.strip():
                    rows.append(row_text)
            if rows:
                parts.append(f"【Sheet: {sheet_name}】\n" + "\n".join(rows))

        wb.close()
        text = "\n\n".join(parts)
        images = self._xlsx_render_matplotlib(fi)
        return text, images

    def _retry_tex(self, fi: FileInfo) -> Tuple[str, List[bytes]]:
        """TEX 低置信度重试：全量文本"""
        try:
            content = fi.path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            content = fi.path.read_text(encoding="gbk", errors="ignore")
        return content[:5000], []

    def _xlsx_render_matplotlib(self, fi: FileInfo) -> List[bytes]:
        """使用 openpyxl + matplotlib 将表格渲染为图片（纯 Python）"""
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            import openpyxl

            wb = openpyxl.load_workbook(str(fi.path), read_only=True, data_only=True)
            images = []
            buf = io.BytesIO()

            for i, sheet_name in enumerate(wb.sheetnames):
                if i >= 3:
                    break
                ws = wb[sheet_name]
                rows = []
                for j, row in enumerate(ws.iter_rows(values_only=True)):
                    if j >= 25:
                        break
                    rows.append([str(c)[:50] if c is not None else "" for c in row])

                if not rows or (len(rows) == 1 and all(not c for c in rows[0])):
                    continue

                fig, ax = plt.subplots(figsize=(14, max(4, min(10, len(rows) * 0.4))))
                ax.axis("off")
                ax.set_title(sheet_name, fontsize=10, fontweight="bold", pad=8)

                table = ax.table(
                    cellText=rows,
                    cellLoc="left",
                    loc="center",
                )
                table.auto_set_font_size(False)
                table.set_fontsize(7)
                table.scale(1, 1.4)

                for (r, c), cell in table.get_celld().items():
                    if r == 0:
                        cell.set_facecolor("#4472C4")
                        cell.set_text_props(color="white", fontweight="bold")
                    elif r % 2 == 0:
                        cell.set_facecolor("#D6E4F0")

                plt.tight_layout()
                fig.savefig(buf, format="png", dpi=120, bbox_inches="tight")
                plt.close(fig)
                buf.seek(0)
                images.append(buf.getvalue())
                buf = io.BytesIO()

            wb.close()
            return images
        except ImportError:
            logger.debug("matplotlib 未安装，跳过 XLSX 表格渲染")
            return []
        except Exception as e:
            logger.error(f"matplotlib 渲染 XLSX 失败 {fi.name}: {e}")
            return []

    @staticmethod
    def _extract_docx_images_full(doc, max_count: int = 10) -> List[bytes]:
        """从 DOCX 中提取嵌入的图片（完整版，用于低置信度重试）"""
        images = []
        try:
            for rel in doc.part.rels.values():
                if "image" in rel.reltype:
                    blob = rel.target_part.blob
                    if blob and len(blob) > 500:
                        images.append(blob)
                        if len(images) >= max_count:
                            break
        except Exception as e:
            logger.debug(f"DOCX 全量图片提取异常: {e}")
        return images
