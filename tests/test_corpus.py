"""本地典籍语料与引文起止匹配测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ancient_punct.corpus import Corpus, CorpusEntry  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


class TestCorpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = Corpus.load_dir(DATA / "corpus")

    def test_loads_lunyu(self):
        self.assertGreaterEqual(len(self.corpus.entries), 5)
        self.assertIn("论语", self.corpus.books())

    def test_exact_substring_offsets(self):
        m = self.corpus.match("伯夷叔齐不念旧恶怨是用希")
        self.assertTrue(m.exact)
        self.assertEqual(m.book, "论语")
        self.assertEqual(m.chapter, "公冶长")
        # 语料条目以「子曰」开头，引文从第 3 字（1 基）开始
        self.assertEqual(m.source_start, 2)
        self.assertEqual(m.source_end, 14)
        self.assertEqual(m.source_text, "伯夷叔齐不念旧恶怨是用希")
        self.assertEqual(m.review_status(), "exact")

    def test_book_alias_hint(self):
        c = Corpus([CorpusEntry(
            book="周易", chapter="佚文", text="失之豪厘差以千里",
            norm="失之豪厘差以千里", aliases=["易", "易经"])])
        # 归属《易》且文字完全一致
        m = c.match("失之豪厘差以千里", book_hint="易")
        self.assertTrue(m.exact)
        self.assertEqual(m.book, "周易")

    def test_attributed_mismatch_gives_hint(self):
        c = Corpus([CorpusEntry(
            book="周易", chapter="佚文", text="失之豪厘差以千里",
            norm="失之豪厘差以千里", aliases=["易"])])
        m = c.match("失之毫厘谬以千里", book_hint="易")
        self.assertFalse(m.exact)
        self.assertEqual(m.review_status(), "mismatch")
        self.assertGreaterEqual(m.hint_ratio, 0.6)
        self.assertEqual(m.hint_book, "周易")

    def test_variant_without_hint_is_fuzzy(self):
        m = self.corpus.match("求仁得仁又何怨乎")
        self.assertFalse(m.exact)
        self.assertEqual(m.review_status(), "variant")
        self.assertEqual(m.hint_book, "论语")
        self.assertEqual(m.hint_chapter, "述而")
        self.assertGreaterEqual(m.hint_ratio, 0.6)

    def test_dialogue_low_similarity(self):
        m = self.corpus.match("肉食者鄙未能远谋")
        self.assertEqual(m.review_status(), "dialogue")

    def test_missing_corpus_dir_empty(self):
        c = Corpus.load_dir(Path("/nonexistent/corpus-dir-xyz"))
        self.assertEqual(c.entries, [])
        m = c.match("任意引文")
        self.assertFalse(m.exact)


if __name__ == "__main__":
    unittest.main(verbosity=2)
