"""所引典籍原文语料（离线）与引文起止核对。

语料以 JSONL 存放于 ``data/corpus/*.jsonl``，每行一条::

    {"book": "论语", "chapter": "公冶长",
     "aliases": ["论語"],
     "text": "伯夷叔齐不念旧恶怨是用希"}

``text`` 是典籍原文（不带标点亦可，比对时会再归一化）。核对引文时：

* 把模型稿中每一对对话/引文引号内的文字归一化；
* 若引文附近出现 ``《书名》`` 归属，则只在该典籍（含别名）条目中
  做连续子串匹配，返回在原文中的起止偏移——即「对得上起止」；
* 否则在全部语料中做全局精确匹配，命中即给出出处；
* 精确匹配失败时给出最相近的语料片段（异文 / 节引 / 误引提示），
  供研究所人工复核。

全部计算在本机完成，不访问网络。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional

from .protocol import normalize_text

DEFAULT_CORPUS_DIR = Path(__file__).resolve().parent.parent / "data" / "corpus"


@dataclass
class CorpusEntry:
    book: str
    chapter: str
    text: str                      # 原文（可能含标点）
    norm: str                      # 去标点归一化
    aliases: List[str] = field(default_factory=list)
    source_file: str = ""

    @property
    def names(self) -> List[str]:
        return [self.book, *self.aliases]


@dataclass
class CitationMatch:
    """一条引文与典籍原文的匹配结果。"""

    quote: str                     # 引文归一化文字
    matched: bool
    book: str = ""
    chapter: str = ""
    source_start: Optional[int] = None   # 在条目 norm 中的起止
    source_end: Optional[int] = None
    source_text: str = ""                 # 命中的原文片段
    exact: bool = False
    ratio: float = 0.0                    # 模糊相似度（未精确命中时）
    hint_book: str = ""
    hint_chapter: str = ""
    hint_snippet: str = ""
    hint_ratio: float = 0.0
    #: 引文附近《书名》给出的归属（若有）
    attributed_book: str = ""

    def review_status(self) -> str:
        """渲染 / 汇总用的三态：exact / mismatch / variant / dialogue。"""
        if self.exact:
            return "exact"
        if self.attributed_book:
            return "mismatch"
        if self.hint_ratio >= 0.60 and self.hint_book:
            return "variant"
        return "dialogue"

    def to_dict(self) -> dict:
        return {
            "quote": self.quote,
            "matched": self.matched,
            "exact": self.exact,
            "status": self.review_status(),
            "attributed_book": self.attributed_book,
            "book": self.book,
            "chapter": self.chapter,
            "source_start": self.source_start,
            "source_end": self.source_end,
            "source_text": self.source_text,
            "ratio": round(self.ratio, 4),
            "hint_book": self.hint_book,
            "hint_chapter": self.hint_chapter,
            "hint_snippet": self.hint_snippet,
            "hint_ratio": round(self.hint_ratio, 4),
        }


class Corpus:
    def __init__(self, entries: List[CorpusEntry]):
        self.entries = entries
        #: 书名 / 别名 → 条目列表
        self._by_name: Dict[str, List[CorpusEntry]] = {}
        for e in entries:
            for name in e.names:
                self._by_name.setdefault(name, []).append(e)

    @classmethod
    def load_dir(cls, corpus_dir: Path | str | None = None) -> "Corpus":
        corpus_dir = Path(corpus_dir) if corpus_dir else DEFAULT_CORPUS_DIR
        entries: List[CorpusEntry] = []
        if not corpus_dir.exists():
            return cls(entries)
        for path in sorted(corpus_dir.glob("*.jsonl")):
            with open(path, "r", encoding="utf-8") as f:
                for lineno, line in enumerate(f, 1):
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"语料文件 {path.name} 第 {lineno} 行不是合法 JSON: {exc}"
                        ) from exc
                    text = obj.get("text", "")
                    entries.append(
                        CorpusEntry(
                            book=obj["book"],
                            chapter=obj.get("chapter", ""),
                            text=text,
                            norm=normalize_text(text),
                            aliases=list(obj.get("aliases", [])),
                            source_file=path.name,
                        )
                    )
        return cls(entries)

    def books(self) -> List[str]:
        return sorted({e.book for e in self.entries})

    def entries_for_book(self, book_name: str) -> List[CorpusEntry]:
        """按书名或别名取条目；兼容《》与空白。"""
        key = book_name.strip().strip("《》〈〉 ")
        return self._by_name.get(key, [])

    @staticmethod
    def _exact_in_entry(q: str, e: CorpusEntry) -> Optional[tuple]:
        """q 是否为 e.norm 的连续子串，返回 (start, end)。"""
        if not q:
            return None
        idx = e.norm.find(q)
        if idx >= 0:
            return (idx, idx + len(q))
        return None

    def match(self, quote_norm: str, book_hint: Optional[str] = None) -> CitationMatch:
        """核对一条引文。

        有 ``book_hint``（引文附近的《书名》）时只在该书语料中精确匹配；
        无论是否有 hint，精确命中后即返回。未命中则给出全局最相近片段。
        """
        q = quote_norm
        result = CitationMatch(quote=q, matched=False)
        result.attributed_book = book_hint or ""

        candidates: List[CorpusEntry]
        if book_hint:
            candidates = self.entries_for_book(book_hint)
            # 归属书不在语料库中时，退化为全局检索并在结果里说明
            if not candidates:
                candidates = list(self.entries)
                result.hint_book = f"（归属《{book_hint}》不在本地语料，已全局检索）"
        else:
            candidates = list(self.entries)

        # 1) 精确连续子串匹配 —— 起止对得上
        for e in candidates:
            span = self._exact_in_entry(q, e)
            if span is not None:
                s, en = span
                result.matched = True
                result.exact = True
                result.book = e.book
                result.chapter = e.chapter
                result.source_start = s
                result.source_end = en
                result.source_text = e.norm[s:en]
                result.ratio = 1.0
                return result

        # 2) 模糊提示：在全部语料中找最相近的原文窗口
        best: Optional[tuple] = None  # (ratio, entry, snippet)
        for e in self.entries:
            if not e.norm:
                continue
            # 以引文长度为窗口在条目内滑动取最高相似度
            best_ratio = 0.0
            best_snip = e.norm
            if len(e.norm) <= len(q) + 6:
                r = SequenceMatcher(None, q, e.norm).ratio()
                best_ratio, best_snip = r, e.norm
            else:
                width = max(len(q), 4)
                for start in range(0, len(e.norm) - width + 1):
                    window = e.norm[start:start + width]
                    r = SequenceMatcher(None, q, window).ratio()
                    if r > best_ratio:
                        best_ratio = r
                        best_snip = window
            if best is None or best_ratio > best[0]:
                best = (best_ratio, e, best_snip)

        if best is not None:
            ratio, e, snip = best
            result.hint_ratio = round(ratio, 4)
            result.hint_book = e.book
            result.hint_chapter = e.chapter
            result.hint_snippet = snip
        return result
