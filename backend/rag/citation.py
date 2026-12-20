"""Citation Formatter — PR-1.3（ADR-0002 阶段 1.3）。

从 RAGChain 抽出的 4 个 citation 处理函数，封装为类方法：

- strip_think(text)        — 剥离 <think>...</think> 推理块
- verify_support(answer, docs) — Citation 校验（基于 Rerank 分数）
- format_references(docs, answer) — 生成参考文献列表（Markdown）
- extract_sources(docs, answer) — 提取结构化来源（前端 SourceCard 用）

设计动机：
- RAGChain._verify() 42 行做 5 件事（think strip + META parse + verify + format + memory），
  格式化逻辑可独立
- 4 个函数都是纯函数式（无 this 状态），但归类到 namespace 更清晰
- 抽出后 _verify 可简化为 3 步：parse_meta → formatter.verify + format → memory.end_turn

边界（PR-1.3 范围）：
- ✅ 抽 4 个函数为类方法
- ❌ 不动 RAGChain（接入是 PR-1.4）
- ❌ 不动 META 注释解析（属于 _verify 的另一职责）

后续（PR-1.4）：
- RAGChain._verify 改用 self.formatter.verify_support() / format_references() / extract_sources()
- 删除 chain.py 里的模块级 4 函数（避免 thin wrapper）
"""
from __future__ import annotations

import re
from urllib.parse import quote
from typing import Optional

from backend.rag.preprocessing.taxonomy_spec import doc_type_label
from backend.shared.logger import logger

# Citation 校验阈值（与 RAGChain._verify_support 一致）
CITATION_SUPPORT_THRESHOLD = 0.0  # 默认不做事后过滤，依靠 Rerank 分数已足够

# 冲突证据只处理能确定识别的数值事实，避免把年份、章节号等普通数字
# 误报成冲突。金额/价格是当前验收的重点，其他单位保留给同一机制扩展。
_CONFLICT_VALUE_RE = re.compile(
    r"(?:(?P<prefix>人民币|￥|¥)\s*)?"
    r"(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>元|人民币|￥|¥|%|公里|千米|km|小时|分钟|天|人)?"
)
_CONFLICT_KEYWORDS = (
    "开放时间", "营业时间", "门票价格", "门票", "票价", "价格", "费用", "收费",
    "售价", "折扣", "容量", "距离", "时长", "数量", "人数", "温度",
)
_REVIEW_ACTION_RE = re.compile(r"审核|审批|复核")
_REVIEW_ROLE_RE = re.compile(r"主管|经理|负责人|领导|财务")
_ANCHOR_QUERY_FILLERS = (
    "请提供出处", "请提供来源", "知识库中关于", "知识库关于", "知识库中", "知识库",
    "内部文档", "业务文档", "请帮我", "帮我", "请问", "查找", "检索", "搜索", "查询",
    "关于", "有关", "针对", "请", "的处理规则", "处理规则", "处理流程", "处理办法",
    "规则", "政策", "制度", "流程", "办法", "标准", "原始依据", "依据", "金额",
    "阈值", "门槛", "审核", "审批", "复核", "是多少", "是什么", "有哪些", "如何",
    "多少", "主管", "经理", "负责人", "领导", "财务", "中", "里", "的",
    "风景区", "景区", "景点", "公司", "企业", "部门",
)
_ANCHOR_NON_TOPIC_TERMS = (
    "风景区", "景区", "景点", "公司", "企业", "部门", "知识库", "金额",
    "阈值", "门槛", "审核", "审批", "复核", "规则", "政策", "制度", "流程",
)

# 文档类型中文标签：唯一事实源是 taxonomy_spec.DOC_TYPE_LABELS（含启动期覆盖度校验）。
# 本模块历史上自持一份 _TYPE_LABEL_MAP，只覆盖 9 类、且含 yaml 里根本不存在的
# report / manual 两个过期项，导致其余类型在引用标注里回落英文原始码。


def _parse_pages_raw(pages_raw: str) -> list[int]:
    """切分层页码标量串（"3,4"）→ 升序 int 列表；坏数据跳过（宁缺勿错）。"""
    return sorted(int(p) for p in pages_raw.split(",") if p.strip().isdigit())


def _pages_label(pages: list[int]) -> str:
    """页码列表 → 中文文案：连续合并区间（第 3-4 页）、单页、离散列举（超过 3 页截断加「等」）。"""
    if len(pages) == 1:
        return f"第 {pages[0]} 页"
    consecutive = all(b - a == 1 for a, b in zip(pages, pages[1:]))
    if consecutive:
        return f"第 {pages[0]}-{pages[-1]} 页"
    shown = pages[:3]
    suffix = " 等" if len(pages) > 3 else ""
    return "第 " + "、".join(str(p) for p in shown) + f" 页{suffix}"


def _format_locality(meta: dict) -> str:
    """来源定位段（原文定位 P0）：「第 X 页 · 章节」；两者皆空返回空串（旧行格式）。"""
    pages = _parse_pages_raw(str(meta.get("pages", "") or ""))
    section = str(meta.get("section_title", "") or "").strip()
    segs = []
    if pages:
        segs.append(_pages_label(pages))
    if section:
        segs.append(section)
    return " · ".join(segs)


def _display_version_id(meta: dict) -> str:
    """只返回可读的资料版本，不把随机索引代次伪装成版本号。"""
    version_id = str(meta.get("version_id") or "").strip()
    if not version_id:
        return ""

    index_generation = str(meta.get("index_generation") or "").strip()
    if version_id == index_generation:
        return ""
    # 上传流程未声明资料版本时使用随机追溯代次；兼容旧 16 位及当前完整
    # UUID 十六进制值，避免把随机索引标识展示成业务版本。
    if re.fullmatch(r"(?:[0-9a-f]{16}|[0-9a-f]{32})", version_id):
        return ""
    return version_id


def _format_source_metadata_marker(meta: dict) -> str:
    """将可展示的版本字段编码到隐藏引用标记，供 Reporter 解析。"""
    fields = []
    for name in ("version_id", "effective_from", "effective_to"):
        value = (
            _display_version_id(meta)
            if name == "version_id"
            else str(meta.get(name) or "").strip()
        )
        if value:
            fields.append(f"{name}={quote(value, safe='')}")
    if not fields:
        return ""
    return f" <!--source_meta:{';'.join(fields)}-->"


class CitationFormatter:
    """Citation 处理：think 剥离 + 校验 + 格式化 + 结构化提取。

    所有方法**无状态**（纯函数式），类仅作 namespace + 未来扩展点
    （如可注入不同的 type_label_map 或 threshold）。
    """

    # 分点边界：句末标点/冒号后紧跟「N.」且 N 后不是另一位数字（排除小数如 3.5）。
    # 只在同行内匹配（[^行首]），已有换行处 lookbehind 看到 \n 不成立，不会产生双换行。
    _POINT_BOUNDARY_RE = re.compile(r"(?<=[。！？；：;:])[ \t]*(?=\d{1,2}\.(?!\d))")

    def strip_think(self, text: str) -> str:
        """剥离 <think>...</think> 推理块。未闭合标签保留后续内容，避免误删。"""
        cleaned = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL)
        if "<think>" in cleaned and "</think>" not in cleaned:
            cleaned = re.sub(r"<think>.*", "", cleaned, flags=re.DOTALL)
        return cleaned.strip()

    def normalize_point_layout(self, text: str) -> str:
        """确定性分点归一化：句号+序号边界处补换行。

        提示词要求模型分点呈现，但生成随机性下仍偶发把两个要点写在同一行
        （如「…[E1]。2. **日本**…3. **美国**」）。这里在句末标点后紧跟
        「N.」处补一个换行，保证前端按点换行。零 LLM 成本、幂等：
        - 已分行（序号在行首）→ lookbehind 是 \n，不匹配，原样返回
        - 小数（「3.5 个工作日」）→ (?!\d) 排除
        - 「如下：1.」冒号后首个序号 → 同样补行
        """
        if not text:
            return text
        return self._POINT_BOUNDARY_RE.sub("\n", text)

    def verify_support(self, answer: str, docs: list, question: str = "") -> tuple[str, list]:
        """Citation Filter: 复用 Rerank 阶段的 CrossEncoder 分数，避免重复推理。

        阶段 1: 复用 rerank_score（RerankCompressor 已写入 doc.metadata），过滤低分 chunk
        阶段 2: 句子级验证（默认关闭，ENABLE_CITATION_SENTENCE_CHECK=true 开启）
        返回: (cleaned_answer, verified_docs)
        """
        if not docs:
            return answer, []

        verified = []
        for doc in docs:
            metadata = doc.metadata
            is_rescue = bool(
                metadata.get("exact_code_rescue")
                or metadata.get("lexical_empty_rescue")
            )
            if is_rescue:
                # 当前链路没有逐文档独立认证；重排分数也不足以替兜底来源认证引用。
                metadata.pop("support_score", None)
                continue
            score = metadata.get("rerank_score")
            if score is None:
                score = 0.5
            if float(score) > CITATION_SUPPORT_THRESHOLD:
                metadata["support_score"] = round(float(score), 4)
                verified.append(doc)

        logger.info(
            f"[CitationFormatter] 支撑验证(复用Rerank分): {len(docs)} → {len(verified)} 个 chunk "
            f"(threshold={CITATION_SUPPORT_THRESHOLD})"
        )

        if not verified:
            logger.warning("[CitationFormatter] 所有 chunk 未通过验证，清空引用")
            return answer, []

        # 阶段 2: 完成（企业做法：Prompt 强制 LLM 标注引用 [1][2]，不做事后猜）
        return answer, verified

    def annotate_conflicts(self, answer: str, docs: list, question: str = "") -> str:
        """对同一问题的多源分歧或单来源多值做确定性提示并补齐引用。

        这里只检查问题主题对应的确定性数值。跨来源只在相同事实关键词
        的数值集合无交集时提示；单来源则在同一事实关键词出现多个值时
        提示核对条件。触发后不裁掉任何来源，也不替用户擅自选择一个值。
        """
        conflicts = self._find_conflicts(docs, question)
        if not conflicts:
            return answer

        indexes = sorted({
            int(doc.metadata["index"])
            for conflict in conflicts
            for doc in conflict
            if str(doc.metadata.get("index", "")).isdigit()
        })
        citations = "、".join(f"[E{index}]" for index in indexes)
        has_same_evidence_conflict = any(
            left is right for left, right in conflicts
        )
        has_cross_evidence_conflict = any(
            left is not right for left, right in conflicts
        )
        markers = []
        if has_same_evidence_conflict:
            markers.append(
                f"同一来源的相关内容出现多个不同值，请按原文适用条件核对 "
                f"{citations}。"
            )
        if has_cross_evidence_conflict:
            markers.append(
                f"存在不同说法：多个来源对同一事实给出了不同值，"
                f"请按来源分别核对 {citations}。"
            )
        marker = "\n".join(markers)
        if (
            "存在不同说法" in answer
            or "同一来源的相关内容出现多个不同值" in answer
        ):
            return answer if all(f"[E{index}]" in answer for index in indexes) else (
                answer + "\n\n" + marker
            )
        return marker + "\n\n" + answer

    @staticmethod
    def _question_anchor(question: str, texts: list[str]) -> str:
        """从问题中提取共同主题，支持短主题如“退款”并避免跨实体误报。"""
        core = question or ""
        for filler in sorted(_ANCHOR_QUERY_FILLERS, key=len, reverse=True):
            core = core.replace(filler, "")
        for keyword in sorted(_CONFLICT_KEYWORDS, key=len, reverse=True):
            core = core.replace(keyword, "")

        runs = re.findall(r"[一-鿿]{2,}", core)
        best = ""
        for run in runs:
            if all(run in text for text in texts) and len(run) > len(best):
                best = run

        # 保留原有“事实关键词前的实体”提取作为兼容回退。
        if best:
            return best
        for run in runs:
            max_width = min(len(run), 12)
            for width in range(max_width, 1, -1):
                for start in range(len(run) - width + 1):
                    candidate = run[start:start + width]
                    if any(term in candidate for term in _ANCHOR_NON_TOPIC_TERMS):
                        continue
                    if all(candidate in text for text in texts):
                        return candidate

        original_runs = re.findall(r"[一-鿿]{2,}", question or "")
        for run in original_runs:
            for keyword in sorted(_CONFLICT_KEYWORDS, key=len, reverse=True):
                position = run.find(keyword)
                if position < 2:
                    continue
                candidate = run[:position]
                if all(candidate in text for text in texts) and len(candidate) > len(best):
                    best = candidate
        return best

    @classmethod
    def _facts_for_anchor(cls, text: str, anchor: str) -> dict[str, set[str]]:
        """提取含问题锚点的句子中的「事实关键词→数值」集合。"""
        facts: dict[str, set[str]] = {}
        sentences = re.split(r"[。！？\n]", text or "")
        for sentence in sentences:
            if anchor not in sentence:
                continue
            keyword_positions = [
                (position, keyword)
                for keyword in _CONFLICT_KEYWORDS
                for position in [sentence.find(keyword)]
                if position >= 0
            ]
            for match in _CONFLICT_VALUE_RE.finditer(sentence):
                if not match.group("unit") and not match.group("prefix"):
                    continue
                preceding = [item for item in keyword_positions if item[0] <= match.start()]
                if not preceding:
                    continue
                keyword = max(preceding, key=lambda item: item[0])[1]
                facts.setdefault(keyword, set()).add(
                    cls._format_conflict_value(match)
                )

            # 金额常出现在“需主管审核”之前，旧逻辑只把数值配给前置关键词，
            # 会漏掉退款审核门槛。仅在金额附近明确出现审核/审批/复核时归类。
            for match in _CONFLICT_VALUE_RE.finditer(sentence):
                if (
                    match.group("unit") not in {"元", "人民币", "￥", "¥"}
                    and match.group("prefix") not in {"人民币", "￥", "¥"}
                ):
                    continue
                start = max(0, match.start() - 24)
                end = min(len(sentence), match.end() + 24)
                nearby = sentence[start:end]
                actions = list(_REVIEW_ACTION_RE.finditer(nearby))
                if not actions:
                    continue
                action = min(
                    actions,
                    key=lambda item: abs(item.start() - (match.start() - start)),
                )
                role_prefix = nearby[max(0, action.start() - 8):action.start()]
                role_match = _REVIEW_ROLE_RE.search(role_prefix)
                if role_match and role_match.group() == "财务":
                    fact_key = "finance_review_threshold"
                elif role_match:
                    fact_key = "supervisor_review_threshold"
                else:
                    fact_key = "review_threshold"
                facts.setdefault(fact_key, set()).add(
                    cls._format_conflict_value(match)
                )
        return facts

    @staticmethod
    def _format_conflict_value(match: re.Match) -> str:
        prefix = match.group("prefix") or ""
        value = match.group("value")
        unit = match.group("unit") or ""
        return f"{prefix}{value}{unit}"

    @classmethod
    def _find_conflicts(cls, docs: list, question: str) -> list[tuple]:
        """返回跨来源冲突，以及同一来源中相关事实出现多个不同值的证据。"""
        conflicts = []
        for left_index, left in enumerate(docs):
            left_text = str(getattr(left, "page_content", "") or "")
            left_anchor = cls._question_anchor(question, [left_text])
            if len(left_anchor) >= 2:
                left_facts = cls._facts_for_anchor(left_text, left_anchor)
                if any(len(values) > 1 for values in left_facts.values()):
                    conflicts.append((left, left))

            for right in docs[left_index + 1:]:
                right_text = str(getattr(right, "page_content", "") or "")
                anchor = cls._question_anchor(question, [left_text, right_text])
                if len(anchor) < 2:
                    continue
                left_facts = cls._facts_for_anchor(left_text, anchor)
                right_facts = cls._facts_for_anchor(right_text, anchor)
                common_keys = set(left_facts) & set(right_facts)
                if any(left_facts[key].isdisjoint(right_facts[key]) for key in common_keys):
                    conflicts.append((left, right))
        return conflicts

    def format_references(self, docs: list, answer: str = "") -> str:
        """生成参考文献列表（Markdown）。

        - 优先显示文中 [1][2] 实际引用到的来源
        - 兜底：如果 LLM 未生成引用标注，展示所有通过验证的文档
        行格式（2026-10-03 原文定位 P0）：
          `N. **文件** (类型) — 第 3-4 页 · 章节 — 相关度: 0.83`
        定位段可整体缺省（无页码无章节 = 旧格式），解析侧向后兼容。
        """
        if not docs:
            return ""

        cited = self._extract_cited_indexes(answer)

        # 引用编号按检索 chunk 分配；同名文件不同页是不同证据，不能按文件名合并。
        seen: dict[object, tuple[int, dict]] = {}
        for doc in docs:
            idx = doc.metadata.get("index")
            fname = doc.metadata.get("source_file", doc.metadata.get("source", ""))
            if not fname or idx is None:
                continue
            # 有引用标注时仅保留文中实际引用的来源
            if cited and idx not in cited:
                continue
            # 有引用时按编号逐条对应；无引用的兜底仍按文件去重，避免重复候选卡。
            identity = idx if cited else fname
            if identity not in seen:
                seen[identity] = (idx, doc.metadata)

        if not seen:
            return ""

        # 按 index 排序，与文中标注 [1][2] 顺序一致
        items = sorted(seen.values(), key=lambda x: x[0])

        lines = ["", "---", "", "### 参考文献", ""]
        for idx, meta in items:
            doc_type = meta.get("doc_type", "")
            score = meta.get("score", meta.get("rerank_score", None))
            type_label = doc_type_label(doc_type)
            fname = meta.get("source_file", meta.get("source", ""))
            parts = [f"{idx}. **{fname}**"]
            if type_label:
                parts.append(f" ({type_label})")
            locality = _format_locality(meta)
            if locality:
                parts.append(f" — {locality}")
            if score is not None:
                parts.append(f" — 相关度: {score:.2f}")
            # 原文预览钥匙（P1）：行尾机器注释，Markdown 渲染不可见、
            # 前端 stripReferences 整段剪除、解析侧可选组取回（三重安全）
            doc_id = str(meta.get("doc_id", "") or "").strip()
            if doc_id:
                parts.append(f" <!--doc:{doc_id}-->")
            metadata_marker = _format_source_metadata_marker(meta)
            if metadata_marker:
                parts.append(metadata_marker)
            lines.append("".join(parts))

        return "\n".join(lines)

    def extract_sources(self, docs: list, answer: str = "") -> list[dict]:
        """从 verified docs 中提取结构化来源信息（供前端 SourceCard 展示）。

        - 优先通过文中 [1][2] 引用标注精确匹配
        - 兜底：如果 LLM 未生成引用标注，返回所有通过验证的文档
        """
        if not docs:
            return []

        cited = self._extract_cited_indexes(answer)

        seen: dict[tuple[str, str, tuple[int, ...]], dict] = {}
        for doc in docs:
            idx = doc.metadata.get("index")
            fname = doc.metadata.get("source_file", doc.metadata.get("source", ""))
            if not fname or idx is None:
                continue
            # 有引用标注时仅保留文中实际引用的来源；无引用时兜底展示全部
            if cited and idx not in cited:
                continue
            doc_id = str(doc.metadata.get("doc_id", "") or "").strip()
            version_id = _display_version_id(doc.metadata)
            pages = _parse_pages_raw(str(doc.metadata.get("pages", "") or ""))
            # 显式引用时按页区分定位；无引用兜底按文档版本合并候选卡。
            cited_pages = tuple(pages) if cited else ()
            identity = (doc_id or str(fname), version_id, cited_pages)
            if identity not in seen:
                doc_type = doc.metadata.get("doc_type", "")
                score = doc.metadata.get("score",
                                         doc.metadata.get("rerank_score",
                                                          doc.metadata.get("support_score")))
                source = {
                    "index": idx,
                    "filename": fname,
                    "doc_type": doc_type,
                    "type_label": doc_type_label(doc_type),
                    "score": round(float(score), 2) if score is not None else None,
                }
                # 来源部门（多部门隔离）：前端来源卡部门标签；general 缺省
                # 不下发，保持无部门归属文档的展示不变
                department = str(doc.metadata.get("department", "") or "")
                if department and department != "general":
                    source["department"] = department
                # 原文定位（P0）：页码（切分层回映射的标量逗号串）+ 章节标题；
                # 坏数据（非数字段）跳过该页，宁缺勿错
                if pages:
                    source["pages"] = pages
                section = str(doc.metadata.get("section_title", "") or "").strip()
                if section:
                    source["section"] = section
                # 原文预览钥匙（P1）：doc_id → /rag/documents/{doc_id}/file
                if doc_id:
                    source["doc_id"] = doc_id
                # 版本快照（A3）：REST 与 chat SourceCard 都必须能回答
                # 「这条答案使用的是哪一版」，不能只依赖 detail 端点补查。
                if version_id:
                    source["version_id"] = version_id
                for field in ("effective_from", "effective_to"):
                    value = str(doc.metadata.get(field, "") or "").strip()
                    if value:
                        source[field] = value
                supersedes = str(
                    doc.metadata.get("supersedes_version_id", "") or ""
                ).strip()
                if supersedes:
                    source["supersedes_version_id"] = supersedes
                seen[identity] = source

        return sorted(seen.values(), key=lambda s: s.get("index", 0))

    def extract_citation_evidence(self, docs: list, answer: str = "") -> list[dict]:
        """提取回答实际引用的证据，按页码/章节定位区分同一文件的来源。"""
        if not docs:
            return []

        cited = self._extract_cited_indexes(answer)
        if not cited:
            # 无显式引用时不能把检索候选误当成答案事实来源。
            return []

        evidence: list[dict] = []
        seen: set[tuple[str, str, tuple[int, ...], str, str]] = set()
        for doc in docs:
            metadata = getattr(doc, "metadata", None)
            if not isinstance(metadata, dict):
                continue
            index = metadata.get("index")
            filename = str(
                metadata.get("source_file", metadata.get("source", "")) or ""
            ).strip()
            if index not in cited or not filename:
                continue

            source = {
                "index": index,
                "doc_id": str(metadata.get("doc_id") or ""),
                "filename": filename,
                "section": str(metadata.get("section_title") or "").strip(),
                "version_id": str(metadata.get("version_id") or ""),
            }
            pages = _parse_pages_raw(str(metadata.get("pages") or ""))
            if pages:
                source["pages"] = pages
            identity = (
                source["doc_id"], source["filename"], tuple(pages),
                source["section"], source["version_id"],
            )
            # 同一文档不同页必须分开；同页同章节的重复 chunk 可以合并。
            if identity in seen:
                continue
            seen.add(identity)
            evidence.append(source)

        return sorted(evidence, key=lambda item: item["index"])

    def _extract_cited_indexes(self, answer: str) -> set[int]:
        """从回答中提取引用编号集合。

        QA prompt 要求模型用 [E1] 格式引用（chain.py），这里需同时兼容
        [E1] 与 [1] 两种格式，否则"仅展示实际被引来源"永远走兜底全量展示。
        """
        cited: set[int] = set()
        for m in re.finditer(r"\[(?:E)?(\d+)\]", answer, re.IGNORECASE):
            cited.add(int(m.group(1)))
        return cited


__all__ = ["CitationFormatter", "CITATION_SUPPORT_THRESHOLD"]
