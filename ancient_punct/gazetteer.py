"""专名表（人名 / 地名 / 书名）与最长匹配扫描。

研究所机房离线使用，专名表以 JSON 随仓发布，可由整理人员持续校订。
桩模型与核对程序共用同一份专名表：模型据此加专名号，核对程序据此
独立重扫原文、检查模型标注是否「不漏、不滥、类型正确」。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

MARK_TYPE_LABEL = {"人": "人名", "地": "地名", "书": "书名"}


@dataclass(frozen=True)
class Entity:
    """原文中一个专名出现。"""

    mark_type: str       # '人' | '地' | '书'
    text: str
    start: int           # 在原始无标点文本中的下标（含）
    end: int             # 不含

    def overlaps(self, start: int, end: int) -> bool:
        return self.start < end and start < self.end


class Gazetteer:
    """专名表。

    JSON 结构::

        {
          "persons": ["项羽", "沛公", ...],
          "places":  ["霸上", "鸿门", ...],
          "books":   ["史记", "论语", "诗", ...],
          "exclusions": [
            {"word": "书", "after": "愿",
             "reason": "「遗赵王书」的书是书信义普通名词，非书名"},
            {"word": "武", "after": "士",
             "reason": "「勇士」的武是普通名词，非苏武别名"}
          ]
        }

    同名跨类时（理论上样例中没有）以先出现的类别为准并记录冲突。
    ``exclusions`` 处理单字专名的语境歧义：当某专名词后紧跟 ``after``
    字时，该处按普通词语处理、不计专名出现（由整理人员维护校订）。
    """

    def __init__(self, persons: List[str] | None = None,
                 places: List[str] | None = None,
                 books: List[str] | None = None,
                 exclusions: List[dict] | None = None):
        persons = persons or []
        places = places or []
        books = books or []
        self.type_of: Dict[str, str] = {}
        for t, words in (("人", persons), ("地", places), ("书", books)):
            for w in words:
                w = w.strip()
                if not w:
                    continue
                if w in self.type_of and self.type_of[w] != t:
                    # 跨类同名：保留首个类别，冲突由数据校验命令暴露
                    continue
                self.type_of[w] = t
        # 长词优先，保证「赵惠文王」压过「赵」、「且鞮侯单于」压过「单于」
        self._keys: List[str] = sorted(self.type_of, key=lambda w: (-len(w), w))
        self.exclusions: List[dict] = exclusions or []
        self._excl_by_word: Dict[str, List[dict]] = {}
        for rule in self.exclusions:
            self._excl_by_word.setdefault(rule["word"], []).append(rule)

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Gazetteer":
        path = Path(path) if path else DEFAULT_DATA_DIR / "gazetteer.json"
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(
            persons=list(data.get("persons", [])),
            places=list(data.get("places", [])),
            books=list(data.get("books", [])),
            exclusions=list(data.get("exclusions", [])),
        )

    @property
    def all_words(self) -> List[str]:
        return list(self._keys)

    def _is_excluded(self, word: str, raw: str, start: int, end: int) -> bool:
        """匹配到 word（区间 [start, end)）时，是否命中语境排除规则。

        规则可给 ``after``（紧接其后的字）或 ``before``（紧接其前的字），
        用于区分单字专名与同形普通词语，如「赵王**书**」（书信）、
        「勇**士**」、「**天**汉」（年号）。
        """
        for rule in self._excl_by_word.get(word, []):
            after = rule.get("after", "")
            if after and raw.startswith(after, end):
                return True
            before = rule.get("before", "")
            if before and start >= len(before) and raw.startswith(before, start - len(before)):
                return True
        return False

    def scan(self, raw: str) -> List[Entity]:
        """对原始文本做贪心最长匹配，返回按位置排序的专名出现列表。"""
        entities: List[Entity] = []
        i = 0
        n = len(raw)
        while i < n:
            matched = None
            for word in self._keys:
                if raw.startswith(word, i):
                    matched = word
                    break
            if matched is None:
                i += 1
                continue
            end = i + len(matched)
            if self._is_excluded(matched, raw, i, end):
                # 语境表明此处是普通词语（如「赵王书」「勇士」「天汉」），
                # 不标专名；仅前进一个字继续扫描。
                i += 1
                continue
            entities.append(
                Entity(
                    mark_type=self.type_of[matched],
                    text=matched,
                    start=i,
                    end=end,
                )
            )
            i = end
        return entities

    def has(self, text: str, mark_type: str | None = None) -> bool:
        if text not in self.type_of:
            return False
        return mark_type is None or self.type_of[text] == mark_type

    def summary(self) -> Dict[str, int]:
        counts = {"人": 0, "地": 0, "书": 0}
        for t in self.type_of.values():
            counts[t] += 1
        return counts


def validate_gazetteer_file(path: Path | str | None = None) -> List[str]:
    """数据自检：返回问题列表（空列表表示通过）。"""
    path = Path(path) if path else DEFAULT_DATA_DIR / "gazetteer.json"
    problems: List[str] = []
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    seen: Dict[str, Tuple[str, str]] = {}
    for section, t in (("persons", "人"), ("places", "地"), ("books", "书")):
        words = data.get(section, [])
        if not isinstance(words, list):
            problems.append(f"{section} 必须是数组")
            continue
        for w in words:
            if not isinstance(w, str) or not w.strip():
                problems.append(f"{section} 中存在空或非字符串条目: {w!r}")
                continue
            w = w.strip()
            if w in seen:
                prev_section, prev_t = seen[w]
                if prev_t != t:
                    problems.append(
                        f"专名「{w}」同时出现在 {prev_section} 与 {section}，"
                        f"类别冲突"
                    )
            seen[w] = (section, t)
    for rule in data.get("exclusions", []):
        word = rule.get("word", "")
        if word not in seen:
            problems.append(f"exclusions 规则引用了专名表中不存在的词「{word}」")
        if not rule.get("after") and not rule.get("before"):
            problems.append(f"exclusions 中「{word}」规则缺少 after/before 语境字段")
    return problems
