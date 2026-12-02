"""端到端：六段史书样例经进程内桩 → 全闸门核对；变异演示全拦截；规则桩不变量。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ancient_punct.gazetteer import Gazetteer  # noqa: E402
from ancient_punct.corpus import Corpus  # noqa: E402
from ancient_punct.mutations import run_mutation_demo  # noqa: E402
from ancient_punct.pipeline import load_samples, run_all  # noqa: E402
from ancient_punct.stub import StubPunctuationModel, rule_punctuate  # noqa: E402
from ancient_punct.verify import verify_annotated  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


class TestAllSamplesEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = load_samples(DATA)
        cls.gz = Gazetteer.load(DATA / "gazetteer.json")
        cls.corpus = Corpus.load_dir(DATA / "corpus")
        cls.model = StubPunctuationModel(data_dir=DATA, gazetteer=cls.gz)
        cls.results = run_all(cls.samples, cls.model, cls.gz, cls.corpus)

    def test_six_samples_loaded(self):
        self.assertEqual({s.id for s in self.samples},
                         {"hongmen", "lianpo", "caogui", "suwu", "boyi", "baorenan"})
        for s in self.samples:
            self.assertTrue(s.raw and len(s.raw) > 50)
            self.assertNotIn("，", s.raw)  # 输入是无标点原文

    def test_all_samples_accepted(self):
        for r in self.results:
            self.assertTrue(
                r.report.accepted,
                f"{r.sample.id} 存在硬错误: "
                + "; ".join(f"{f.code}: {f.message}" for f in r.report.errors),
            )

    def test_each_sample_has_three_core_pass_gates(self):
        for r in self.results:
            codes = {f.code for f in r.report.findings}
            self.assertIn("char-for-char-ok", codes, r.sample.id)
            self.assertIn("quotes-paired", codes, r.sample.id)
            self.assertIn("marks-correct", codes, r.sample.id)

    def test_mark_counts_match_gazetteer_scan(self):
        for r in self.results:
            expected = self.gz.scan(r.sample.raw)
            self.assertEqual(len(r.report.marks), len(expected),
                             f"{r.sample.id} 标注数与专名表扫描数不一致")
            # 每个标注都能映射回原文区间且文字一致
            for m in r.report.marks:
                self.assertIsNotNone(m.raw_start)
                self.assertEqual(r.sample.raw[m.raw_start:m.raw_end], m.text)

    def test_boyi_citation_exact_and_variant(self):
        boyi = next(r for r in self.results if r.sample.id == "boyi")
        exact = [c for c in boyi.report.citations if c.exact]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0].book, "论语")
        self.assertEqual(exact[0].chapter, "公冶长")
        variant = [f for f in boyi.report.warnings if f.code == "citation-possible-variant"]
        self.assertEqual(len(variant), 1)
        self.assertIn("求仁得仁又何怨乎", variant[0].message)

    def test_lianpo_nested_quotes_count(self):
        lp = next(r for r in self.results if r.sample.id == "lianpo")
        # 外双引号 4 对（含「愿结友」第三层双引号）
        self.assertEqual(lp.report.counts()["error"], 0)
        quote_pass = [f for f in lp.report.findings if f.code == "quotes-paired"][0]
        self.assertIn("4 对", quote_pass.message)

    def test_baorenan_book_marks(self):
        br = next(r for r in self.results if r.sample.id == "baorenan")
        books = {m.text for m in br.report.marks if m.mark_type == "书"}
        for title in ["周易", "春秋", "离骚", "国语", "兵法", "吕览", "说难", "孤愤", "诗"]:
            self.assertIn(title, books)

    def test_mutation_demo_all_detected(self):
        rows = run_mutation_demo(DATA, self.gz, self.corpus)
        self.assertGreaterEqual(len(rows), 8)
        for row in rows:
            self.assertTrue(row["all_detected"],
                            f"变异「{row['name']}」未被全部拦截："
                            f"期望 {row['expected_codes']}，实得 {row['detected_codes']}")

    def test_stub_returns_script_for_samples(self):
        for s in self.samples:
            self.assertEqual(self.model.punctuate(s.raw),
                             (DATA / s.draft_file).read_text(encoding="utf-8").strip())


class TestRuleStubInvariants(unittest.TestCase):
    def setUp(self):
        self.gz = Gazetteer.load(DATA / "gazetteer.json")

    def test_rule_output_passes_fidelity_and_pairs(self):
        raw = "孔子曰伯夷叔齐不念旧恶怨是用希"
        ann = rule_punctuate(raw, self.gz)
        r = verify_annotated(raw, ann, self.gz, Corpus.load_dir(DATA / "corpus"))
        self.assertTrue(r.accepted, [f.message for f in r.errors])
        # 规则桩也应标出孔子、伯夷、叔齐
        texts = {m.text for m in r.marks}
        self.assertTrue({"孔子", "伯夷", "叔齐"} <= texts)

    def test_rule_output_balanced_on_dialogue(self):
        raw = "曹刿曰未可齐人三鼓刿曰可矣"
        ann = rule_punctuate(raw, self.gz)
        r = verify_annotated(raw, ann, self.gz, None)
        self.assertTrue(r.accepted, [f.message for f in r.errors])

    def test_rule_output_on_all_long_samples_passes(self):
        # 回归：规则标点不得在专名内部插标点（如「且鞮侯单于」首字「且」
        # 触发逗号规则而劈开专名），且全部结构闸门通过。
        corpus = Corpus.load_dir(DATA / "corpus")
        for sample in load_samples(DATA):
            ann = rule_punctuate(sample.raw, self.gz)
            r = verify_annotated(sample.raw, ann, self.gz, corpus)
            self.assertTrue(
                r.accepted,
                f"规则桩在 {sample.id} 上出错: "
                + "; ".join(f"{f.code}: {f.message}" for f in r.errors),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
