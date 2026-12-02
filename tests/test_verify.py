"""verify_annotated 五道闸门的针对性测试（含严格模式）。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ancient_punct.corpus import Corpus, CorpusEntry  # noqa: E402
from ancient_punct.gazetteer import Gazetteer  # noqa: E402
from ancient_punct.verify import verify_annotated  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


def codes(report, check=None):
    return {f.code for f in report.findings if check is None or f.check == check}


def error_codes(report):
    return {f.code for f in report.errors}


class TestVerifyGoodDraft(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gz = Gazetteer.load(DATA / "gazetteer.json")
        cls.corpus = Corpus.load_dir(DATA / "corpus")

    def test_clean_annotated_passes_all_gates(self):
        raw = "沛公军霸上项羽曰急击勿失"
        annotated = "⟦人⟧沛公⟦/人⟧军⟦地⟧霸上⟦/地⟧，⟦人⟧项羽⟦/人⟧曰：“急击勿失！”"
        r = verify_annotated(raw, annotated, self.gz, self.corpus)
        self.assertTrue(r.accepted, [f.message for f in r.errors])
        self.assertIn("char-for-char-ok", codes(r, "fidelity"))
        self.assertIn("quotes-paired", codes(r, "quote-pairs"))
        self.assertIn("marks-correct", codes(r, "marks"))
        # 对话引文不在语料中 → info，不应有引文错误
        self.assertNotIn("citation-source-mismatch", codes(r))

    def test_book_mark_with_brackets(self):
        raw = "文王拘而演周易"
        annotated = "⟦人⟧文王⟦/人⟧拘而演⟦书⟧《周易》⟦/书⟧"
        r = verify_annotated(raw, annotated, self.gz, None)
        self.assertTrue(r.accepted, [f.message for f in r.errors])
        marks = {m.text: m.mark_type for m in r.marks}
        self.assertEqual(marks["周易"], "书")


class TestVerifyFidelityGate(unittest.TestCase):
    def setUp(self):
        self.gz = Gazetteer()  # 空专名表

    def test_changed_char_rejected(self):
        r = verify_annotated("曹无伤", "曹无殇", self.gz, None)
        self.assertFalse(r.accepted)
        self.assertIn("fidelity-replace", error_codes(r))

    def test_dropped_char_rejected(self):
        r = verify_annotated("霸上", "霸", self.gz, None)
        self.assertFalse(r.accepted)
        self.assertIn("fidelity-missing", error_codes(r))

    def test_added_real_char_rejected(self):
        r = verify_annotated("项羽曰", "项羽道曰", self.gz, None)
        self.assertFalse(r.accepted)
        self.assertIn("fidelity-insert-illegal", error_codes(r))

    def test_punctuation_alone_is_fine(self):
        # 引文内容字必须本来就在原文中（模型只能加标点）
        r = verify_annotated("项羽曰战", "项羽曰：“战。”", self.gz, None)
        self.assertTrue(r.accepted, [f.message for f in r.errors])


class TestVerifyQuoteGate(unittest.TestCase):
    def setUp(self):
        self.gz = Gazetteer()

    def test_unclosed_quote_rejected(self):
        r = verify_annotated("公曰未可", "公曰：“未可。", self.gz, None)
        self.assertFalse(r.accepted)
        self.assertIn("quote-unclosed", error_codes(r))

    def test_nested_quotes_ok(self):
        raw = "对曰臣曰君知之"
        ann = "对曰：“臣曰：‘君知之。’”"
        r = verify_annotated(raw, ann, self.gz, None)
        self.assertTrue(r.accepted, [f.message for f in r.errors])


class TestVerifyMarkGate(unittest.TestCase):
    def test_unknown_mark_rejected(self):
        gz = Gazetteer(persons=["项羽"], places=[], books=[])
        r = verify_annotated("项羽", "⟦人⟧项羽⟦/人⟧", gz, None)
        self.assertTrue(r.accepted)  # 表内有

        r2 = verify_annotated("刘邦", "⟦人⟧刘邦⟦/人⟧", gz, None)
        self.assertFalse(r2.accepted)
        self.assertIn("mark-unknown", error_codes(r2))

    def test_wrong_type_rejected(self):
        gz = Gazetteer(persons=[], places=["鸿门"], books=[])
        r = verify_annotated("鸿门", "⟦人⟧鸿门⟦/人⟧", gz, None)
        self.assertIn("mark-wrong-type", error_codes(r))
        self.assertIn("mark-type-mismatch-span", error_codes(r))

    def test_missing_mark_rejected(self):
        gz = Gazetteer(persons=["范增"], places=[], books=[])
        r = verify_annotated("范增说项羽", "范增说项羽", gz, None)
        self.assertIn("mark-missing", error_codes(r))

    def test_book_without_title_brackets_rejected(self):
        gz = Gazetteer(persons=[], places=[], books=["史记"])
        r = verify_annotated("史记", "⟦书⟧史记⟦/书⟧", gz, None)
        self.assertIn("book-title-missing-brackets", error_codes(r))

    def test_extra_mark_on_non_entity_rejected(self):
        # 模型给普通词加了专名标签，且该词不在专名表
        gz = Gazetteer(persons=["项羽"], places=[], books=[])
        r = verify_annotated("项羽说", "⟦人⟧项羽⟦/人⟧⟦人⟧说⟦/人⟧", gz, None)
        self.assertIn("mark-unknown", error_codes(r))


class TestVerifyCitationGate(unittest.TestCase):
    def setUp(self):
        self.gz = Gazetteer()
        self.corpus = Corpus([
            CorpusEntry(book="论语", chapter="公冶长",
                        text="伯夷叔齐不念旧恶怨是用希",
                        norm="伯夷叔齐不念旧恶怨是用希"),
            CorpusEntry(book="周易", chapter="佚文",
                        text="失之豪厘差以千里", norm="失之豪厘差以千里",
                        aliases=["易"]),
        ])

    def test_exact_citation_passes(self):
        raw = "孔子曰伯夷叔齐不念旧恶怨是用希"
        ann = "孔子曰：“伯夷、叔齐，不念旧恶，怨是用希。”"
        r = verify_annotated(raw, ann, self.gz, self.corpus)
        self.assertTrue(r.accepted, [f.message for f in r.errors])
        self.assertIn("citation-matches-source", codes(r, "citations"))
        cite = r.citations[0]
        self.assertEqual((cite.source_start, cite.source_end), (0, 12))

    def test_attributed_mismatch_warns_by_default_and_errors_strict(self):
        raw = "易曰失之毫厘谬以千里"
        ann = "《易》曰：“失之毫厘，谬以千里。”"
        r = verify_annotated(raw, ann, self.gz, self.corpus, strict_citations=False)
        self.assertTrue(r.accepted)  # 警告不阻断
        self.assertIn("citation-source-mismatch", codes(r, "citations"))
        self.assertTrue(any(f.status == "warn" for f in r.findings
                            if f.code == "citation-source-mismatch"))

        rs = verify_annotated(raw, ann, self.gz, self.corpus, strict_citations=True)
        self.assertFalse(rs.accepted)
        self.assertIn("citation-source-mismatch", error_codes(rs))

    def test_variant_quote_flagged(self):
        c = Corpus([CorpusEntry(book="论语", chapter="述而",
                                text="求仁而得仁又何怨", norm="求仁而得仁又何怨")])
        raw = "孔子曰求仁得仁又何怨乎"
        ann = "孔子曰：“求仁得仁，又何怨乎？”"
        r = verify_annotated(raw, ann, self.gz, c)
        self.assertTrue(r.accepted)
        self.assertIn("citation-possible-variant", codes(r, "citations"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
