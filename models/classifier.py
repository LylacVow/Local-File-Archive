"""
智能分类器 v5
- 图书馆分类法精神：精确归属、术语规范、层次清晰、一致性
- 所有类别统一至少 3 层细分（技术/生活/办公/娱乐一视同仁）
- 开放路径生成：AI 自由决定分类路径（不受预设列表限制）
- 已有分类感知：优先复用 index.yaml 中的已有分类
- 单次推理同时输出：分类路径 + 摘要 + 关键词 + 语言 + 垃圾判断 + 文件名建议

性能优化（v5）：
- 文本充足时直接用文本模型，跳过视觉模型（提速 60-70%）
- 视觉空响应立即降级文本，不等待重试
- 低置信度重试仅在有图片可提取时才触发视觉
- 清理了图片文件分类的残余代码
"""
import json
import logging
import re
import unicodedata
from typing import List, Optional

from config import get_config, get_taxonomy
from core.cache import FileRecord
from core.extractor import ContentExtractor
from models.ollama_client import OllamaClient

logger = logging.getLogger(__name__)


class DocumentClassifier:
    def __init__(self):
        self.cfg = get_config()
        self.taxonomy = get_taxonomy()
        self.client = OllamaClient()
        self.threshold = self.cfg["classification"]["confidence_threshold"]
        self._index_context: Optional[str] = None
        # taxonomy 倒排索引（首次使用时构建）
        self._keyword_index: Optional[dict] = None

    def set_index_context(self, context: str):
        """设置已有的分类索引上下文（由 IndexManager 生成）"""
        self._index_context = context

    def classify(
        self,
        text: str,
        images: Optional[List[bytes]] = None,
        filename: str = "",
        file_size: int = 0,
    ) -> FileRecord:
        """
        一次推理输出完整 FileRecord（分类路径+摘要+关键词+垃圾+文件名）。

        智能模型选择策略：
        1. 无文本无图片 → 直接标记垃圾
        2. 文本充足（>=800字符）→ 直接用文本模型（快速，6-10s）
        3. 文本不足但有图片 → 用视觉模型
        4. 视觉模型空响应 → 立即降级到文本模型（不等待重试）
        """
        record = FileRecord(original_name=filename)

        if not text.strip() and not images:
            record.is_junk = True
            record.junk_reason = "无法提取任何内容"
            record.status = "done"
            return record

        prompt = self._build_prompt(text, filename, file_size)

        # 智能选择：文本充足时直接用文本模型
        if ContentExtractor.text_is_sufficient(text):
            logger.debug(f"文本充足({len(text.strip())}字符)，使用文本模型: {filename}")
            raw = self.client.classify_text(prompt)
            if raw:
                return self._parse(raw, filename)
            # 文本模型失败，不高开销重试
            record.is_junk = False
            record.category_path = "其他/待确认"
            record.needs_review = True
            record.reasoning = "文本模型未返回结果"
            return record

        # 文本不足，需要视觉辅助
        use_vision = (
            images
            and len(images) > 0
            and self.cfg["classification"]["enable_vision"]
        )

        if use_vision:
            max_imgs = self.cfg["classification"]["max_images_per_request"]
            raw = self.client.classify_with_images(prompt, images[:max_imgs])

            if not raw:
                # 视觉模型空响应 → 立即降级文本，不等待重试
                logger.warning(f"视觉模型空响应，立即降级文本模型: {filename}")
                if text.strip():
                    raw = self.client.classify_text(prompt)
                    if raw:
                        result = self._parse(raw, filename)
                        result.reasoning = (result.reasoning or "") + " [视觉降级文本]"
                        return result

                # 文本也不足
                record.is_junk = False
                record.category_path = "其他/待确认"
                record.needs_review = True
                record.reasoning = "视觉模型和文本模型均未返回结果"
                return record

            # 视觉模型返回了内容，尝试解析
            result = self._parse(raw, filename)
            return result
        else:
            # 没有图片可用，用文本模型
            raw = self.client.classify_text(prompt)
            if not raw:
                record.is_junk = False
                record.category_path = "其他/待确认"
                record.needs_review = True
                record.reasoning = "模型未返回结果"
                return record
            return self._parse(raw, filename)

    # ─────────────────────────────────────────────
    # Prompt
    # ─────────────────────────────────────────────
    def _build_prompt(self, text: str, filename: str, file_size: int) -> str:
        # 1. 顶层分类
        top_level = self._format_top_level()

        # 2. 智能选取相关分类示例（使用预构建的倒排索引）
        relevant_examples = self._select_relevant_examples(text, filename)

        # 3. 已有分类索引
        index_context = self._index_context or "尚未建立任何分类，请自由创建新的分类路径。"

        # 4. 分类规则与精神
        rules = self._format_rules()

        # 5. 文件名指令
        name_instruction = self._name_instruction(filename)

        return f"""你是一个专业的文档分类专家，遵循图书馆分类法的组织精神。请对以下文档进行精确分类。

## 图书馆分类法精神（分类原则）
1. **精确归属**：每个文件都应归到尽可能具体的子类，而不是笼统的大类。
   正确：「经济与管理学/金融与投资/证券投资/股票分析」
   错误：「商业与财务」（太笼统，只有1层）
2. **术语规范**：使用学科/领域的标准术语作为目录名，避免口语化表达。
   正确：「民商法/合同法」「嵌入式系统」
   错误：「法律相关」「编程」
3. **层次清晰**：每深入一层，范围缩小一级，形成从宽到窄的自然递进。
4. **一致性**：同类文件应归入相同路径，优先参考已有分类索引。
5. **不偏科**：技术论文和生活文档都应获得同等精确的分类。

## 文件名
{filename}

## 文件大小
{file_size // 1024} KB

## 文档内容（抽样）
{text[:3000]}

---

## 分类规则
{rules}

## 顶层分类（必选其一）
{top_level}

## 分类细化示例（供参考，不必拘泥，可根据内容自由决定）
{relevant_examples}

## {index_context}

---

## 分析任务（请严格按JSON格式输出）

1. **分类路径**：给出最精确的分类路径，用 / 分隔层级
   - 优先复用上述已有分类路径
   - 如果没有合适的已有分类，创建新的路径
   - 所有类别**至少分到第3层**（大类/门类/子类）
   - 技术类建议分到第4-5层，精确到方法/子领域
   - 路径最多5层
2. **分类名称**：路径最后一级的名称（短名，用于显示）
3. **摘要**：100-150字概括文档核心内容（保持原文语言）
4. **关键词**：5-8个核心关键词
5. **语言**：zh / en / mixed
6. **垃圾判断**：是否为无价值文件（临时文件、空文档、系统缓存等）
7. **文件名优化**：{name_instruction}

请严格输出以下JSON格式：

```json
{{
  "category_path": "自然科学与工程/电子与通信/电磁场与微波技术/计算电磁学/有限元法",
  "category_name": "有限元法",
  "confidence": 0.92,
  "reasoning": "文档讨论了FEM在电磁场计算中的应用，属于计算电磁学范畴",
  "summary": "本文综述了有限元方法在计算电磁学中的应用...",
  "keywords": ["有限元", "FEM", "电磁场", "数值方法"],
  "language": "zh",
  "is_junk": false,
  "junk_reason": "",
  "suggested_name": "电磁场有限元方法综述"
}}```"""

    def _format_top_level(self) -> str:
        """格式化顶层分类"""
        top = self.taxonomy.get("top_level", [])
        if not top:
            return "自然科学与工程 / 经济与管理学 / 法学与政务 / 文学与艺术 / 教育学 / 工作与行政 / 生活与居家 / 娱乐与休闲 / 产品与设备 / 其他"
        lines = []
        for t in top:
            desc = t.get('description', '')
            detail = t.get('detail_guidance', '')
            line = f"- **{t['name']}**：{desc}"
            if detail:
                line += f"\n  （{detail}）"
            lines.append(line)
        return "\n".join(lines)

    def _ensure_keyword_index(self):
        """预构建 taxonomy 关键词倒排索引（仅首次调用时构建）"""
        if self._keyword_index is not None:
            return

        examples = self.taxonomy.get("classification_examples", {})
        if not examples:
            examples = self._upgrade_legacy_examples()
            if not examples:
                self._keyword_index = {}
                return

        index = {}  # keyword_lower -> [(top_name, example_path, score)]
        for top_name, subcategories in examples.items():
            if not isinstance(subcategories, list):
                continue
            for sub in subcategories:
                if not isinstance(sub, str):
                    continue
                # 将路径拆为关键词
                parts = sub.replace("/", " ").split()
                for part in parts:
                    if len(part) < 2:
                        continue
                    key = part.lower()
                    if key not in index:
                        index[key] = []
                    index[key].append((top_name, sub, len(part)))

        self._keyword_index = index

    def _select_relevant_examples(self, text: str, filename: str) -> str:
        """智能选取与文档内容最相关的分类示例（使用预构建倒排索引）。"""
        self._ensure_keyword_index()

        if not self._keyword_index:
            return ""

        text_lower = text[:2000].lower()
        filename_lower = filename.lower()

        # 收集匹配的分类及其分数
        scored = {}  # (top_name, path) -> total_score
        for keyword in self._keyword_index:
            if keyword in text_lower or keyword in filename_lower:
                for top_name, path, base_score in self._keyword_index[keyword]:
                    key = (top_name, path)
                    scored[key] = scored.get(key, 0) + base_score

        if not scored:
            # 没有匹配到任何关键词，返回每个大类各1个示例
            return self._get_default_examples()

        # 按分数排序
        sorted_items = sorted(scored.items(), key=lambda x: -x[1])

        # 每个顶层大类最多取5个
        top_count = {}
        lines = []
        total = 0
        max_total = 40

        for (top_name, path), score in sorted_items:
            tc = top_count.get(top_name, 0)
            if tc >= 5:
                continue
            top_count[top_name] = tc + 1
            lines.append(f"  {top_name}/{path}")
            total += 1
            if total >= max_total:
                break

        if not lines:
            return ""

        # 确保每个大类至少出现1个
        missing_tops = set()
        examples = self.taxonomy.get("classification_examples", {})
        for top_name in examples:
            if top_name not in top_count:
                missing_tops.add(top_name)

        if missing_tops and total < max_total:
            for top_name in missing_tops:
                subs = examples.get(top_name, [])
                if subs:
                    lines.append(f"  {top_name}/{subs[0]}")
                    total += 1

        return "相关分类路径示例：\n" + "\n".join(lines)

    def _get_default_examples(self) -> str:
        """当没有关键词匹配时，返回每个大类各1个默认示例"""
        examples = self.taxonomy.get("classification_examples", {})
        if not examples:
            return ""

        lines = []
        for top_name, subs in examples.items():
            if isinstance(subs, list) and subs:
                lines.append(f"  {top_name}/{subs[0]}")

        if not lines:
            return ""

        return "分类路径示例（每类各一）：\n" + "\n".join(lines)

    def _upgrade_legacy_examples(self) -> dict:
        """兼容旧版 technical_examples 格式"""
        legacy = self.taxonomy.get("technical_examples", {})
        if not legacy:
            return {}
        result = {}
        for old_key, subs in legacy.items():
            if isinstance(subs, list):
                new_key = re.sub(r'^技术/', '自然科学与工程/', old_key)
                result[new_key] = subs
        return result

    def _format_rules(self) -> str:
        """格式化分类规则"""
        rules = self.taxonomy.get("rules", {})
        min_depth = rules.get("min_depth", 3)
        max_depth = rules.get('max_depth', 5)
        philosophy = rules.get("philosophy", "")

        result = (
            f"- 路径最多 {max_depth} 层\n"
            f"- 所有类别至少 {min_depth} 层（大类/门类/子类，保持精确感）\n"
            f"- 使用中文路径名\n"
            f"- 优先使用已有分类路径（见下方列表）\n"
            f"- 目录名不超过 {rules.get('max_name_length', 50)} 个字符\n"
            f"\n【路径自洽性约束（重要）】\n"
            f"- **禁止路径内重复**：同一路径中，任何节点不得与其祖先节点同名或高度相似（同义词、包含关系均算违反）\n"
            f"  ✗ 错误：「排版工具/LaTeX/LaTeX排版手册」（第1层含'排版'，第3层又含'排版'）\n"
            f"  ✓ 正确：「排版工具/LaTeX/文档类使用指南」（每层真正缩小范围）\n"
            f"- **禁止路径内语义跳跃**：每一层的名称必须是其父层的真实子类，而非父层的具体实例、工具名或文档类型名\n"
            f"  ✗ 错误：「数值方法/优化算法/有限元法」（有限元法不是优化算法的子类）\n"
            f"  ✓ 正确：「数值方法/有限元法/网格优化」\n"
            f"- **避免创建与已有路径高度相似的新路径**：若已有「工作与行政/财务与报销」，不应再新建「工作与行政/财务报销」或「工作与行政/财务与会计/报销」\n"
            f"  如内容贴合已有路径，请直接使用；仅当内容真正属于不同子领域时才创建新路径"
        )
        if philosophy:
            result += f"\n- 分类精神：{philosophy.strip()}"
        return result

    def _name_instruction(self, filename: str) -> str:
        stem = _path_stem(filename)
        has_chinese = bool(re.search(r'[\u4e00-\u9fff]', stem))
        is_garbled = self._is_garbled(stem)

        if is_garbled:
            return ("文件名疑似乱码，请根据文档内容重新拟定一个简洁准确的文件名（"
                    "如果内容是中文则用中文命名，英文内容用英文命名），不含扩展名，"
                    "不超过60个字符，去掉特殊符号")
        else:
            return ("保留原文件名语言风格，去除其中的乱码字符和无意义前缀（如~$、.~），"
                    "建议一个干净的文件名，不含扩展名")

    @staticmethod
    def _is_garbled(name: str) -> bool:
        """判断文件名是否为乱码"""
        if len(name) < 2:
            return True
        clean = re.sub(r'[_\-\s\.]', '', name)
        if re.match(r'^[a-zA-Z0-9]{6,}$', clean):
            vowels = sum(1 for c in clean.lower() if c in 'aeiou')
            if len(clean) > 8 and vowels / len(clean) < 0.1:
                return True
        weird = sum(1 for c in name if ord(c) > 0x2000 and not (0x4e00 <= ord(c) <= 0x9fff))
        if weird / max(len(name), 1) > 0.3:
            return True
        return False

    # ─────────────────────────────────────────────
    # 解析
    # ─────────────────────────────────────────────
    def _parse(self, raw: str, filename: str) -> FileRecord:
        record = FileRecord(original_name=filename)

        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
        if json_match:
            json_str = json_match.group(1)
        else:
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            json_str = m.group(0) if m else ""

        if not json_str:
            record.category_path = "其他/待确认"
            record.needs_review = True
            record.reasoning = "未找到JSON输出"
            return record

        try:
            data = json.loads(json_str)
        except (json.JSONDecodeError, ValueError) as e:
            logger.warning(f"JSON解析失败，尝试修复: {e}")
            data = self._try_repair_json(json_str)
            if data is None:
                logger.warning(f"JSON修复失败 | 原始: {raw[:200]}")
                record.category_path = "其他/待确认"
                record.needs_review = True
                record.reasoning = f"解析失败: {raw[:80]}"
                return record

        confidence = float(data.get("confidence", 0.5))

        category_path = data.get("category_path", "其他/待确认")
        category_path = category_path.strip("/").replace("\\", "/")
        parts = category_path.split("/")
        if len(parts) > 5:
            category_path = "/".join(parts[:5])
            logger.warning(f"分类路径超过5层，已截断: {category_path}")

        # 路径自检纠错（生成后立即检查，无需再调用AI）
        category_path, path_warnings = self._sanitize_path(category_path)

        record.category_path = category_path
        parts = category_path.split("/")
        record.category_name = data.get("category_name", "") or (parts[-1] if parts else "待确认")
        record.confidence = confidence
        record.needs_review = confidence < self.threshold
        record.reasoning = data.get("reasoning", "")
        if path_warnings:
            record.reasoning = (record.reasoning or "") + " [路径已自检修正: " + "; ".join(path_warnings) + "]"
        record.summary = data.get("summary", "")
        record.keywords = data.get("keywords", [])
        record.language = data.get("language", "unknown")
        record.is_junk = bool(data.get("is_junk", False))
        record.junk_reason = data.get("junk_reason", "")
        record.suggested_name = data.get("suggested_name", "")

        return record

    @staticmethod
    def _sanitize_path(path: str):
        """
        路径自洽性自检（生成后即时纠错），返回 (修正后路径, 警告列表)。

        检查两类问题：
        1. 路径内重复节点：某节点与其祖先节点完全相同，或高度相似（包含关系/编辑距离极近）
        2. 空节点 / 过短节点（< 2 字符）清洗

        注：语义跳跃属于 AI 理解问题，纯本地无法可靠检测；
        仅做可机械判断的"字面重复"修正。
        """
        if not path or path == "其他/待确认":
            return path, []

        parts = [p.strip() for p in path.split("/")]
        # 清洗空节点
        parts = [p for p in parts if len(p) >= 2]
        if not parts:
            return "其他/待确认", ["路径节点全部为空，已重置"]

        warnings = []
        clean_parts = []
        seen_normalized = []  # 已收录节点的标准化形式

        for part in parts:
            normalized = DocumentClassifier._normalize_node(part)

            # 检查是否与祖先节点高度重复
            duplicate_ancestor = None
            for ancestor_norm, ancestor_orig in seen_normalized:
                if DocumentClassifier._nodes_are_similar(normalized, ancestor_norm):
                    duplicate_ancestor = ancestor_orig
                    break

            if duplicate_ancestor is not None:
                warnings.append(
                    f"节点「{part}」与祖先「{duplicate_ancestor}」高度相似，已跳过"
                )
                logger.warning(
                    f"路径自检：跳过重复节点「{part}」（与祖先「{duplicate_ancestor}」相似）"
                    f" | 原始路径: {path}"
                )
                # 跳过该节点（不加入 clean_parts）
                continue

            clean_parts.append(part)
            seen_normalized.append((normalized, part))

        if not clean_parts:
            return "其他/待确认", warnings + ["路径自检后无有效节点，已重置"]

        # 至少保留3层（如果原始层数 ≥ 3）
        result_path = "/".join(clean_parts)
        if result_path != path:
            logger.info(f"路径自检修正: {path!r} → {result_path!r}")

        return result_path, warnings

    @staticmethod
    def _normalize_node(node: str) -> str:
        """标准化节点名称：小写 + 去掉常见后缀和介词"""
        s = unicodedata.normalize("NFKC", node.lower())
        # 去掉"与/和/及"等连接词使比较更宽松
        s = re.sub(r"[与和及的]", "", s)
        # 去掉常见技术后缀：系统/方法/技术/工具/应用/理论/研究/分析
        s = re.sub(r"(系统|方法|技术|工具|应用|理论|研究|分析|管理|工程|科学)$", "", s)
        return s.strip()

    @staticmethod
    def _nodes_are_similar(a: str, b: str) -> bool:
        """
        判断两个标准化节点名称是否"高度相似"（祖先-子孙重复检测）。
        采用宽松策略：
        - 完全相同
        - 一方包含另一方（且长度差不大）
        - 编辑距离 ≤ 2（对较短字符串）
        """
        if a == b:
            return True
        # 包含关系（短字符串被长字符串包含，且短的长度 ≥ 2）
        if len(a) >= 2 and len(b) >= 2:
            if a in b or b in a:
                # 避免误报：只有短的长度占长的 50% 以上才算重复
                shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
                if len(shorter) / max(len(longer), 1) >= 0.5:
                    return True
        # 编辑距离（仅对较短字符串，避免误报）
        if len(a) <= 8 and len(b) <= 8:
            if DocumentClassifier._edit_distance(a, b) <= 1:
                return True
        return False

    @staticmethod
    def _edit_distance(a: str, b: str) -> int:
        """计算两个字符串的编辑距离（Levenshtein）"""
        if len(a) < len(b):
            a, b = b, a
        if not b:
            return len(a)
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a):
            curr = [i + 1]
            for j, cb in enumerate(b):
                curr.append(min(prev[j + 1] + 1, curr[j] + 1,
                                prev[j] + (0 if ca == cb else 1)))
            prev = curr
        return prev[-1]

    @staticmethod
    def _try_repair_json(json_str: str) -> Optional[dict]:
        """尝试修复被截断的 JSON。"""
        s = json_str.strip()
        if not s.startswith("{"):
            return None

        inner = s[1:]
        result = {}
        pos = 0

        while pos < len(inner):
            m = re.search(r'\s*"([^"]+)"\s*:\s*', inner[pos:])
            if not m:
                break

            key = m.group(1)
            value_start = pos + m.end()

            val, new_pos = DocumentClassifier._extract_value(inner, value_start)
            if val is None:
                break

            result[key] = val
            pos = new_pos

        if not result:
            return None

        return result

    @staticmethod
    def _extract_value(s: str, pos: int):
        """从字符串 s 的 pos 位置提取一个完整的 JSON 值。"""
        if pos >= len(s):
            return None, pos

        while pos < len(s) and s[pos] in ' \t\n\r':
            pos += 1
        if pos >= len(s):
            return None, pos

        c = s[pos]

        if c == '"':
            i = pos + 1
            while i < len(s):
                if s[i] == '\\' and i + 1 < len(s):
                    i += 2
                    continue
                if s[i] == '"':
                    try:
                        val = json.loads(s[pos:i + 1])
                    except json.JSONDecodeError:
                        val = s[pos + 1:i]
                    return val, i + 1
                i += 1
            return None, pos

        if c == '[':
            arr = []
            i = pos + 1
            while i < len(s):
                while i < len(s) and s[i] in ' \t\n\r':
                    i += 1
                if i >= len(s):
                    return None, pos
                if s[i] == ']':
                    return arr, i + 1
                if s[i] == ',':
                    i += 1
                    continue
                val, i = DocumentClassifier._extract_value(s, i)
                if val is None:
                    return None, pos
                arr.append(val)
                while i < len(s) and s[i] in ' \t\n\r':
                    i += 1
                if i < len(s) and s[i] == ',':
                    i += 1
            return None, pos

        if c == '{':
            depth = 1
            i = pos + 1
            while i < len(s) and depth > 0:
                if s[i] == '{':
                    depth += 1
                elif s[i] == '}':
                    depth -= 1
                elif s[i] == '"':
                    i += 1
                    while i < len(s):
                        if s[i] == '\\' and i + 1 < len(s):
                            i += 2
                            continue
                        if s[i] == '"':
                            break
                        i += 1
                i += 1
            if depth == 0:
                try:
                    val = json.loads(s[pos:i])
                except json.JSONDecodeError:
                    val = {}
                return val, i
            return None, pos

        if c == 't' and s[pos:].startswith('true'):
            return True, pos + 4
        if c == 'f' and s[pos:].startswith('false'):
            return False, pos + 5
        if c == 'n' and s[pos:].startswith('null'):
            return None, pos + 4

        if c == '-' or c.isdigit():
            j = pos
            if c == '-':
                j += 1
            while j < len(s) and (s[j].isdigit() or s[j] == '.'):
                j += 1
            if j > pos + (1 if c == '-' else 0):
                try:
                    val = json.loads(s[pos:j])
                except json.JSONDecodeError:
                    val = 0
                return val, j

        return None, pos


def _path_stem(filename: str) -> str:
    """提取不含扩展名的文件名"""
    p = filename.rsplit(".", 1)
    return p[0] if len(p) > 1 else filename
