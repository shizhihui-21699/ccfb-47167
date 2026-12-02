"""对抗性变异演示：故意破坏桩模型的正确草稿，验证核对闸门全部能拦截。

这些变异模拟真实模型可能犯的错误：改字、脱字、私自增字、引号不闭合、
专名错类 / 漏标、标签残缺、引文与原典对不上。每个用例都在
``《史记·项羽本纪》鸿门宴`` 的标定稿上做一处确定性篡改，然后重新
执行完整核对，检查期望的闸门代码是否出现。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .corpus import Corpus, CorpusEntry
from .gazetteer import Gazetteer
from .verify import verify_annotated


@dataclass
class MutationCase:
    name: str
    description: str
    mutated: str
    expected_codes: List[str]
    raw: Optional[str] = None
    corpus: Optional[Corpus] = None


def _load_hongmen_draft(data_dir: Path) -> tuple[str, str]:
    import json
    manifest = json.loads((data_dir / "samples.json").read_text(encoding="utf-8"))
    item = next(s for s in manifest["samples"] if s["id"] == "hongmen")
    raw = (data_dir / item["sample_file"]).read_text(encoding="utf-8").strip()
    draft = (data_dir / item["draft_file"]).read_text(encoding="utf-8").strip()
    return raw, draft


def _replace_once(text: str, old: str, new: str, case_name: str) -> str:
    if old not in text:
        raise RuntimeError(f"变异用例「{case_name}」的锚点不存在: {old!r}")
    return text.replace(old, new, 1)


def build_mutation_cases(data_dir: Path | str) -> List[MutationCase]:
    data_dir = Path(data_dir)
    raw, draft = _load_hongmen_draft(data_dir)
    cases: List[MutationCase] = []

    # 1) 改字：伤 → 殇（模型「纠正」了原文）
    cases.append(MutationCase(
        name="改字（曹无伤→曹无殇）",
        description="把专名标签内的原字「伤」改成「殇」，违反逐字保真。",
        mutated=_replace_once(draft, "⟦人⟧曹无伤⟦/人⟧", "⟦人⟧曹无殇⟦/人⟧", "改字"),
        expected_codes=["fidelity-replace"],
    ))

    # 2) 脱字：删掉「霸上」的「霸」
    cases.append(MutationCase(
        name="脱字（霸上→上）",
        description="模型漏了原字「霸」，专名也随之残缺。",
        mutated=_replace_once(draft, "⟦地⟧霸上⟦/地⟧", "⟦地⟧上⟦/地⟧", "脱字"),
        expected_codes=["fidelity-missing"],
    ))

    # 3) 私自增字：在「大怒曰」中插入「道」（锚点避开专名标签）
    cases.append(MutationCase(
        name="私自增字（大怒→大怒道）",
        description="模型插入了原文没有的实字「道」，而不是只加标点。",
        mutated=_replace_once(draft, "大怒曰：“旦日飨士卒", "大怒道曰：“旦日飨士卒", "增字"),
        expected_codes=["fidelity-insert-illegal"],
    ))

    # 4) 对话引号不闭合：删掉项羽那句话的闭引号
    cases.append(MutationCase(
        name="对话引号未闭合",
        description="删除「为击破沛公军！」后的闭引号，造成引号栈未闭合。",
        mutated=_replace_once(draft, "军！”当是时", "军！当是时", "引号"),
        expected_codes=["quote-unclosed"],
    ))

    # 5) 专名错类：地名「鸿门」标成人名
    cases.append(MutationCase(
        name="专名错类（鸿门 地→人）",
        description="标签类别与专名表不一致，人名/地名/书名必须标对。",
        mutated=_replace_once(draft, "⟦地⟧鸿门⟦/地⟧", "⟦人⟧鸿门⟦/人⟧", "错类"),
        expected_codes=["mark-wrong-type"],
    ))

    # 6) 漏标专名：去掉「范增」的标签
    cases.append(MutationCase(
        name="专名漏标（范增）",
        description="模型没有给人名「范增」加专名号。",
        mutated=_replace_once(draft, "⟦人⟧范增⟦/人⟧", "范增", "漏标"),
        expected_codes=["mark-missing"],
    ))

    # 7) 标签残缺：丢掉「曹无伤」的闭标签
    cases.append(MutationCase(
        name="专名标签残缺",
        description="闭标签缺失，标签栈无法正确配对。",
        mutated=_replace_once(draft, "⟦人⟧曹无伤⟦/人⟧", "⟦人⟧曹无伤", "标签残缺"),
        expected_codes=["tag-unbalanced"],
    ))

    # 8) 引文与原典对不上（构造用例，保真仍然通过）
    fake_raw = "易曰失之毫厘谬以千里"
    fake_annotated = "《易》曰：“失之毫厘，谬以千里。”"
    fake_corpus = Corpus([
        CorpusEntry(
            book="周易", chapter="系辞（佚文示例）",
            text="失之豪厘差以千里",
            norm="失之豪厘差以千里",
            aliases=["易", "易经"],
        )
    ])
    cases.append(MutationCase(
        name="引文起止对不上（异文/误引）",
        description="引文「失之毫厘谬以千里」与本地《易》语料「失之豪厘差以千里」"
                    "不是连续原文，且附近有《易》归属，必须报引文核对失败。",
        mutated=fake_annotated,
        expected_codes=["citation-source-mismatch"],
        raw=fake_raw,
        corpus=fake_corpus,
    ))
    return cases


def run_mutation_demo(
    data_dir: Path | str,
    gazetteer: Optional[Gazetteer] = None,
    corpus: Optional[Corpus] = None,
) -> List[Dict[str, Any]]:
    """运行全部变异用例，返回结构化结果行。"""
    data_dir = Path(data_dir)
    gazetteer = gazetteer or Gazetteer.load(data_dir / "gazetteer.json")
    corpus = corpus or Corpus.load_dir(data_dir / "corpus")

    hongmen_raw = _load_hongmen_draft(data_dir)[0]
    rows: List[Dict[str, Any]] = []
    for case in build_mutation_cases(data_dir):
        raw = case.raw if case.raw is not None else hongmen_raw
        case_corpus = case.corpus if case.corpus is not None else corpus
        report = verify_annotated(
            raw=raw,
            annotated=case.mutated,
            gazetteer=gazetteer,
            corpus=case_corpus,
            strict_citations=False,
        )
        detected = sorted({f.code for f in report.findings})
        expected = case.expected_codes
        all_detected = all(code in detected for code in expected)
        rows.append({
            "name": case.name,
            "description": case.description,
            "expected_codes": expected,
            "detected_codes": detected,
            "all_detected": all_detected,
            "accepted": report.accepted,
            "error_count": len(report.errors),
            "warn_count": len(report.warnings),
        })
    return rows
