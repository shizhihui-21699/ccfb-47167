"""管线编排：装载样例与数据，调用模型，执行核对。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

from .corpus import Corpus, DEFAULT_CORPUS_DIR
from .gazetteer import Gazetteer, DEFAULT_DATA_DIR
from .verify import VerificationReport, verify_annotated


class PunctuationModel(Protocol):
    """模型对象只需实现 ``punctuate(raw) -> annotated``。"""

    def punctuate(self, raw: str) -> str: ...


@dataclass
class Sample:
    id: str
    title: str           # 段落标题（如「鸿门宴（节选）」）
    source: str          # 典籍出处（如「《史记·项羽本纪》」）
    sample_file: str
    draft_file: str
    note: str
    raw: str
    path: Path


@dataclass
class SampleResult:
    sample: Sample
    annotated: str
    report: VerificationReport
    model_name: str = "stub"

    @property
    def clean_text(self) -> str:
        return self.report.clean_text


def load_samples(data_dir: Path | str | None = None) -> List[Sample]:
    """按 ``data/samples.json`` 装载全部史书样例原文。"""
    data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    manifest_path = data_dir / "samples.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    samples: List[Sample] = []
    for item in manifest["samples"]:
        raw_path = data_dir / item["sample_file"]
        raw = raw_path.read_text(encoding="utf-8").strip()
        samples.append(
            Sample(
                id=item["id"],
                title=item["title"],
                source=item["source"],
                sample_file=item["sample_file"],
                draft_file=item["draft_file"],
                note=item.get("note", ""),
                raw=raw,
                path=raw_path,
            )
        )
    return samples


def load_knowledge(data_dir: Path | str | None = None):
    """装载专名表与典籍语料（核对用知识库）。"""
    data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
    gazetteer = Gazetteer.load(data_dir / "gazetteer.json")
    corpus = Corpus.load_dir(data_dir / "corpus")
    return gazetteer, corpus


def process_text(
    raw: str,
    model: PunctuationModel,
    gazetteer: Gazetteer,
    corpus: Optional[Corpus] = None,
    strict_citations: bool = False,
) -> VerificationReport:
    """对一段原文执行：调用模型 → 五道闸门核对。"""
    annotated = model.punctuate(raw)
    return verify_annotated(
        raw=raw,
        annotated=annotated,
        gazetteer=gazetteer,
        corpus=corpus,
        strict_citations=strict_citations,
    )


def run_sample(
    sample: Sample,
    model: PunctuationModel,
    gazetteer: Gazetteer,
    corpus: Optional[Corpus] = None,
    strict_citations: bool = False,
    model_name: str = "stub",
) -> SampleResult:
    annotated = model.punctuate(sample.raw)
    report = verify_annotated(
        raw=sample.raw,
        annotated=annotated,
        gazetteer=gazetteer,
        corpus=corpus,
        strict_citations=strict_citations,
    )
    return SampleResult(
        sample=sample,
        annotated=annotated,
        report=report,
        model_name=model_name,
    )


def run_all(
    samples: List[Sample],
    model: PunctuationModel,
    gazetteer: Gazetteer,
    corpus: Optional[Corpus] = None,
    strict_citations: bool = False,
    model_name: str = "stub",
) -> List[SampleResult]:
    return [
        run_sample(s, model, gazetteer, corpus, strict_citations, model_name)
        for s in samples
    ]


def results_to_dict(results: List[SampleResult]) -> Dict[str, Any]:
    return {
        "tool": "guwen-punctuation-assistant",
        "version": "1.0.0",
        "sample_count": len(results),
        "all_accepted": all(r.report.accepted for r in results),
        "samples": [
            {
                "id": r.sample.id,
                "title": r.sample.title,
                "source": r.sample.source,
                "note": r.sample.note,
                "model": r.model_name,
                "raw_length": len(r.sample.raw),
                **r.report.to_dict(),
            }
            for r in results
        ],
    }
