"""核对引擎：对模型返回的带标注古文执行全部硬性 / 软性校验。

五道闸门
--------
1. ``fidelity``   逐字核对：剥离标签与标点后必须与原文逐字一致，
                   任何增字 / 脱字 / 改字都是 error。
2. ``tag-grammar`` 专名标签语法：标签必须成对、类型合法、不交叉。
3. ``quote-pairs`` 对话引号（及括号、书名号）必须成对闭合、不交叉。
4. ``marks``       专名号核对：每个标注 span 必须在专名表中且类型正确；
                   专名表扫描出的每个专名出现都必须被标注（不漏、不滥、
                   不错类）；书类标注必须带《》。
5. ``citations``   引文核对：引号内文字与本地典籍语料做连续匹配，
                   给出在原典中的起止；精确命中为通过，未命中为
                   warn（异文 / 节引需人工复核），``strict`` 下升级 error。

返回 :class:`VerificationReport`，``accepted`` 仅取决于是否存在 error。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .corpus import Corpus, CitationMatch
from .gazetteer import Gazetteer, MARK_TYPE_LABEL
from .protocol import (
    ParsedAnnotation,
    attach_raw_spans,
    check_bracket_pairs,
    context_before,
    extract_quote_spans,
    fidelity_check,
    normalize_text,
    parse_annotated,
)

# 严重级别：error 使稿件不被接受；warn 需人工复核；info/pass 为记录。
SEVERITY_ORDER = {"error": 3, "warn": 2, "info": 1, "pass": 0}

# 引文附近归属书名的模式：最近的一个《书名》
_BOOK_HINT_RE = re.compile(r"《([^》]{1,16})》")
# 引文归属提示词（用于报告说明，不做硬性归属）
_CITATION_CUE_RE = re.compile(r"(诗云|书云|易曰|诗曰|书曰|子曰|孔子曰|太史公曰|曰|云)")


@dataclass
class Finding:
    check: str          # fidelity | tag-grammar | quote-pairs | marks | citations | service
    status: str         # error | warn | info | pass
    code: str
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "check": self.check,
            "status": self.status,
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class MarkRecord:
    mark_type: str
    type_label: str
    text: str
    raw_start: Optional[int]
    raw_end: Optional[int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.mark_type,
            "type_label": self.type_label,
            "text": self.text,
            "raw_start": self.raw_start,
            "raw_end": self.raw_end,
        }


@dataclass
class VerificationReport:
    raw_sha256: str
    annotated: str
    clean_text: str
    parsed: ParsedAnnotation
    findings: List[Finding]
    marks: List[MarkRecord]
    citations: List[CitationMatch]
    strict_citations: bool = False

    # -- 汇总 -------------------------------------------------------------
    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.status == "error"]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.status == "warn"]

    @property
    def accepted(self) -> bool:
        """无 error 即接受（warn 不阻断，但会进入人工复核清单）。"""
        return not self.errors

    def counts(self) -> Dict[str, int]:
        c = {"error": 0, "warn": 0, "info": 0, "pass": 0}
        for f in self.findings:
            c[f.status] = c.get(f.status, 0) + 1
        return c

    def to_dict(self) -> Dict[str, Any]:
        return {
            "raw_sha256": self.raw_sha256,
            "accepted": self.accepted,
            "strict_citations": self.strict_citations,
            "counts": self.counts(),
            "clean_text": self.clean_text,
            "marks": [m.to_dict() for m in self.marks],
            "citations": [c.to_dict() for c in self.citations],
            "findings": [f.to_dict() for f in self.findings],
        }


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def verify_annotated(
    raw: str,
    annotated: str,
    gazetteer: Gazetteer,
    corpus: Optional[Corpus] = None,
    strict_citations: bool = False,
) -> VerificationReport:
    """对一条模型输出执行全部核对，返回结构化报告。"""
    findings: List[Finding] = []
    citations: List[CitationMatch] = []

    # ---- 0. 解析标注 ----------------------------------------------------
    parsed = parse_annotated(annotated)
    visible = parsed.visible

    for err in parsed.tag_errors:
        findings.append(
            Finding("tag-grammar", "error", "tag-unbalanced", err)
        )

    # ---- 1. 逐字保真 ----------------------------------------------------
    fidelity_issues, vis_to_raw = fidelity_check(raw, visible)
    parsed.vis_to_raw = vis_to_raw
    attach_raw_spans(parsed)

    if not fidelity_issues:
        findings.append(
            Finding(
                "fidelity", "pass", "char-for-char-ok",
                f"逐字核对通过：剥离标点与专名标签后共 {len(raw)} 个原字，"
                f"与原文完全一致，模型未增删改任何字。",
                details={"raw_length": len(raw)},
            )
        )
    else:
        for iss in fidelity_issues:
            findings.append(
                Finding(
                    "fidelity", "error", f"fidelity-{iss.kind}",
                    iss.message,
                    details={
                        "kind": iss.kind,
                        "raw_range": list(iss.raw_range),
                        "visible_range": list(iss.visible_range),
                        "raw_text": iss.raw_text,
                        "model_text": iss.model_text,
                    },
                )
            )

    # ---- 2. 引号 / 括号配对 ---------------------------------------------
    pairing_issues = check_bracket_pairs(visible)
    quote_issues = [p for p in pairing_issues if p.kind in ("unclosed", "stray-closer", "mismatch")]
    if not quote_issues:
        dq = [q for q in extract_quote_spans(visible) if q.is_dialogue_double]
        findings.append(
            Finding(
                "quote-pairs", "pass", "quotes-paired",
                f"引号配对通过：“”/‘’/（）/《》 均成对闭合、无交叉"
                f"（其中双引号对话/引文 {len(dq)} 对）。",
                details={"double_quote_pairs": len(dq)},
            )
        )
    else:
        for p in quote_issues:
            findings.append(
                Finding(
                    "quote-pairs", "error", f"quote-{p.kind}",
                    p.message, details={"position": p.position, "kind": p.kind},
                )
            )

    # ---- 3. 专名号核对 --------------------------------------------------
    mark_records = _check_marks(raw, parsed, gazetteer, findings)

    # ---- 4. 引文与典籍原文比对 ------------------------------------------
    if corpus is not None:
        citations = _check_citations(
            visible=visible,
            corpus=corpus,
            findings=findings,
            strict=strict_citations,
        )

    return VerificationReport(
        raw_sha256=_sha256(raw),
        annotated=annotated,
        clean_text=visible,
        parsed=parsed,
        findings=findings,
        marks=mark_records,
        citations=citations,
        strict_citations=strict_citations,
    )


# ---------------------------------------------------------------------------
# 专名号闸门
# ---------------------------------------------------------------------------

def _check_marks(
    raw: str,
    parsed: ParsedAnnotation,
    gazetteer: Gazetteer,
    findings: List[Finding],
) -> List[MarkRecord]:
    records: List[MarkRecord] = []

    # 3.1 模型给出的每个标注：类型合法、文字在专名表中、书类带《》
    for mark in parsed.marks:
        entity = mark.entity
        records.append(
            MarkRecord(
                mark_type=mark.mark_type,
                type_label=MARK_TYPE_LABEL.get(mark.mark_type, mark.mark_type),
                text=entity,
                raw_start=mark.raw_start,
                raw_end=mark.raw_end,
            )
        )

        if not entity:
            findings.append(
                Finding(
                    "marks", "error", "mark-empty",
                    f"存在空的 {MARK_TYPE_LABEL[mark.mark_type]} 标注标签，"
                    f"标签内没有原文文字。",
                )
            )
            continue

        if mark.mark_type == "书":
            if not (mark.inner.startswith("《") and mark.inner.endswith("》")):
                findings.append(
                    Finding(
                        "marks", "error", "book-title-missing-brackets",
                        f"书名「{entity}」的专名标签内未使用书名号《》，"
                        f"应为 ⟦书⟧《{entity}》⟦/书⟧。",
                        details={"text": entity},
                    )
                )
            if not gazetteer.has(entity, "书"):
                findings.append(
                    Finding(
                        "marks", "error", "mark-unknown-book",
                        f"书名「{entity}」不在本地书名表中，"
                        f"请确认专名号是否标对（或补全校订专名表）。",
                        details={"text": entity},
                    )
                )
        else:
            if mark.inner != entity:
                # 人/地类标签内层不应含标点
                findings.append(
                    Finding(
                        "marks", "error", "mark-inner-punctuation",
                        f"{MARK_TYPE_LABEL[mark.mark_type]}「{entity}」的标签内层"
                        f"含标点 {mark.inner!r}；专名标签应只包裹专名原字。",
                        details={"text": entity, "inner": mark.inner},
                    )
                )
            if not gazetteer.has(entity, mark.mark_type):
                if gazetteer.has(entity):
                    wrong_type = gazetteer.type_of[entity]
                    findings.append(
                        Finding(
                            "marks", "error", "mark-wrong-type",
                            f"「{entity}」被标为{MARK_TYPE_LABEL[mark.mark_type]}，"
                            f"但专名表中它是{MARK_TYPE_LABEL[wrong_type]}；"
                            f"人名 / 地名 / 书名必须标对类别。",
                            details={
                                "text": entity,
                                "marked_as": mark.mark_type,
                                "expected_type": wrong_type,
                            },
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "marks", "error", "mark-unknown",
                            f"标注的{MARK_TYPE_LABEL[mark.mark_type]}「{entity}」"
                            f"不在专名表中；专名号只能加给确证的专名，"
                            f"请核对模型标注或校订专名表。",
                            details={"text": entity, "marked_as": mark.mark_type},
                        )
                    )

    # 3.2 独立重扫原文：专名表中的每个出现都应被同类型标签覆盖
    expected = gazetteer.scan(raw)
    covered: Dict[tuple, Mark] = {}
    for mark in parsed.marks:
        if mark.raw_start is None or mark.raw_end is None:
            continue
        covered[(mark.raw_start, mark.raw_end)] = mark

    missing = 0
    wrong = 0
    for ent in expected:
        mark = covered.get((ent.start, ent.end))
        if mark is not None and mark.mark_type == ent.mark_type:
            continue
        # 有没有同区间但类型不对的标注？
        same_span_wrong_type = mark is not None and mark.mark_type != ent.mark_type
        overlapping = [
            m for m in parsed.marks
            if m.raw_start is not None and m.raw_end is not None
            and Entity_overlaps(m.raw_start, m.raw_end, ent.start, ent.end)
        ]
        if same_span_wrong_type or any(
            m.mark_type != ent.mark_type for m in overlapping
        ):
            wrong += 1
            findings.append(
                Finding(
                    "marks", "error", "mark-type-mismatch-span",
                    f"原文第 {ent.start + 1}–{ent.end} 字的"
                    f"{MARK_TYPE_LABEL[ent.mark_type]}「{ent.text}」"
                    f"标注类别不正确，应为 ⟦{ent.mark_type}⟧…⟦/{ent.mark_type}⟧。",
                    details={
                        "text": ent.text,
                        "expected_type": ent.mark_type,
                        "range": [ent.start, ent.end],
                    },
                )
            )
        else:
            missing += 1
            findings.append(
                Finding(
                    "marks", "error", "mark-missing",
                    f"原文第 {ent.start + 1}–{ent.end} 字的"
                    f"{MARK_TYPE_LABEL[ent.mark_type]}「{ent.text}」"
                    f"未加专名号（漏标）。",
                    details={
                        "text": ent.text,
                        "expected_type": ent.mark_type,
                        "range": [ent.start, ent.end],
                    },
                )
            )

    # 3.3 多标 / 滥标：标签 span 不在专名表扫描结果中（且未被上面的
    #     类型错误覆盖）的情况已在 3.1 按 unknown 报告；这里给汇总通过项。
    if not any(f.check == "marks" and f.status == "error" for f in findings):
        findings.append(
            Finding(
                "marks", "pass", "marks-correct",
                f"专名号核对通过：共标注 {len(records)} 处，"
                f"原文专名表命中 {len(expected)} 处，"
                f"漏标 0、错类 0、非法标注 0；人名 / 地名 / 书名类别均正确。",
                details={
                    "marked": len(records),
                    "expected": len(expected),
                    "by_type": {
                        t: sum(1 for m in records if m.mark_type == t)
                        for t in ("人", "地", "书")
                    },
                },
            )
        )
    else:
        findings.append(
            Finding(
                "marks", "warn", "marks-has-errors",
                f"专名号核对发现问题：模型标注 {len(records)} 处，"
                f"专名表应标 {len(expected)} 处，漏标 {missing}、错类 {wrong}。",
                details={"marked": len(records), "expected": len(expected)},
            )
        )

    return records


def Entity_overlaps(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


# ---------------------------------------------------------------------------
# 引文闸门
# ---------------------------------------------------------------------------

def _check_citations(
    visible: str,
    corpus: Corpus,
    findings: List[Finding],
    strict: bool,
) -> List[CitationMatch]:
    spans = extract_quote_spans(visible)
    double = [s for s in spans if s.is_dialogue_double]
    results: List[CitationMatch] = []
    ok_count = 0
    mismatch_count = 0

    for sp in double:
        qnorm = normalize_text(sp.inner)
        if not qnorm:
            continue
        before = context_before(visible, sp.vis_start, window=40)
        hints = _BOOK_HINT_RE.findall(before)
        book_hint = hints[-1] if hints else None

        match = corpus.match(qnorm, book_hint=book_hint)
        match.quote = qnorm
        match.attributed_book = book_hint or ""
        results.append(match)

        if match.exact:
            ok_count += 1
            loc = f"《{match.book}》"
            if match.chapter:
                loc += f"·{match.chapter}"
            findings.append(
                Finding(
                    "citations", "pass", "citation-matches-source",
                    f"引文「{qnorm[:24]}{'…' if len(qnorm) > 24 else ''}」"
                    f"与{loc}原文第 {match.source_start + 1}–{match.source_end} 字"
                    f"完全对得上起止。",
                    details=match.to_dict(),
                )
            )
        else:
            # 区分：附近有书名归属却对不上 → 引文核对失败；
            # 无归属且全局无命中 → 视为史书正文对话 / 叙述，不做典籍核对。
            if book_hint:
                mismatch_count += 1
                status = "error" if strict else "warn"
                msg = (
                    f"标称引自《{book_hint}》的引文「{qnorm[:30]}」"
                    f"在本地《{book_hint}》语料中找不到连续原文，"
                    f"起止对不上；"
                )
                if match.hint_book:
                    msg += (
                        f"最相近的是《{match.hint_book}》"
                        f"·{match.hint_chapter}「{match.hint_snippet}」"
                        f"（相似度 {match.hint_ratio:.2f}），"
                        f"可能是异文、节引或误引，需人工核对。"
                    )
                findings.append(
                    Finding(
                        "citations", status, "citation-source-mismatch",
                        msg, details=match.to_dict(),
                    )
                )
            else:
                # 无《书名》归属、全局精确未命中：
                # 若与某条典籍原文高度相近（异文 / 节引 / 通假），
                # 列 warn 供人工对勘；否则按史书正文对话处理。
                if match.hint_ratio >= 0.60 and match.hint_book:
                    mismatch_count += 1
                    findings.append(
                        Finding(
                            "citations", "error" if strict else "warn",
                            "citation-possible-variant",
                            f"引号内容「{qnorm[:30]}」与《{match.hint_book}》"
                            f"·{match.hint_chapter}「{match.hint_snippet}」"
                            f"高度相近（相似度 {match.hint_ratio:.2f}）但不完全一致，"
                            f"可能是异文、节引或通假，需与原典逐字对勘起止。"
                            + ("（严格模式：引文未精确对上典籍，按硬错误处理）" if strict else ""),
                            details=match.to_dict(),
                        )
                    )
                else:
                    findings.append(
                        Finding(
                            "citations", "info", "dialogue-not-classic-quote",
                            f"引号内容「{qnorm[:24]}…」未在典籍语料中命中，"
                            f"按史书正文对话 / 叙述处理，不做引文起止核对。",
                            details={"quote": qnorm},
                        )
                    )

    if double and ok_count == 0 and mismatch_count == 0:
        findings.append(
            Finding(
                "citations", "info", "citations-none-verified",
                f"共 {len(double)} 对双引号，均为正文对话，"
                f"无需要与典籍原文核对的引文。",
            )
        )
    elif ok_count or mismatch_count:
        findings.append(
            Finding(
                "citations", "pass" if mismatch_count == 0 else "warn",
                "citation-summary",
                f"引文核对完成：{ok_count} 条与典籍原文起止完全一致，"
                f"{mismatch_count} 条未能精确对上（含书名归属误引与异文疑似，"
                f"见上方明细，需人工复核）。",
                details={"verified": ok_count, "needs_review": mismatch_count},
            )
        )

    return results
