"""协议解析、逐字保真比对、引号配对的单元测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ancient_punct.protocol import (  # noqa: E402
    check_bracket_pairs,
    extract_quote_spans,
    fidelity_check,
    normalize_text,
    parse_annotated,
)


class TestNormalize(unittest.TestCase):
    def test_strips_punctuation_and_whitespace(self):
        # 标签由 parse_annotated 剥离；normalize_text 只去标点与空白，
        # 保留全部原字（包括「曰」）
        self.assertEqual(
            normalize_text("项羽，曰：“何以战？”\n"),
            "项羽曰何以战",
        )

    def test_keeps_variant_characters(self):
        # 不做 NFKC，异体 / 异字必须保留码位原貌
        self.assertEqual(normalize_text("豪厘"), "豪厘")
        self.assertNotEqual(normalize_text("豪厘"), normalize_text("毫厘"))


class TestParseAnnotated(unittest.TestCase):
    def test_parse_marks_and_visible(self):
        p = parse_annotated("⟦人⟧项羽⟦/人⟧大怒，曰：“战！”")
        self.assertEqual(p.visible, "项羽大怒，曰：“战！”")
        self.assertEqual(len(p.marks), 1)
        m = p.marks[0]
        self.assertEqual(m.mark_type, "人")
        self.assertEqual(m.entity, "项羽")
        self.assertEqual(p.tag_errors, [])

    def test_book_mark_inner_keeps_brackets(self):
        p = parse_annotated("演⟦书⟧《周易》⟦/书⟧")
        self.assertEqual(p.visible, "演《周易》")
        self.assertEqual(p.marks[0].inner, "《周易》")
        self.assertEqual(p.marks[0].entity, "周易")

    def test_unclosed_open_tag_reported(self):
        p = parse_annotated("⟦人⟧项羽大怒")
        self.assertTrue(any("缺少对应的闭标签" in e for e in p.tag_errors))

    def test_stray_close_tag_reported(self):
        p = parse_annotated("项羽⟦/人⟧")
        self.assertTrue(any("多余的闭标签" in e for e in p.tag_errors))

    def test_type_mismatch_reported(self):
        p = parse_annotated("⟦人⟧鸿门⟦/地⟧")
        self.assertTrue(any("错配" in e for e in p.tag_errors))


class TestFidelity(unittest.TestCase):
    def test_clean_punctuation_only(self):
        raw = "项羽大怒曰旦日飨士卒"
        visible = "项羽大怒曰：“旦日飨士卒！”"
        issues, mapping = fidelity_check(raw, visible)
        self.assertEqual(issues, [])
        # 每个原字都有对齐
        self.assertEqual(len(mapping), len(raw))

    def test_character_replacement_detected(self):
        raw = "曹无伤"
        visible = "曹无殇"  # 模型改字
        issues, _ = fidelity_check(raw, visible)
        self.assertTrue(any(i.kind == "replace" and "伤" in i.raw_text for i in issues))

    def test_missing_character_detected(self):
        raw = "霸上"
        visible = "上"  # 脱「霸」
        issues, _ = fidelity_check(raw, visible)
        self.assertTrue(any(i.kind == "missing" and i.raw_text == "霸" for i in issues))

    def test_illegal_insertion_detected(self):
        raw = "项羽大怒曰"
        visible = "项羽大怒道曰"  # 插入实字「道」
        issues, _ = fidelity_check(raw, visible)
        self.assertTrue(any(i.kind == "insert-illegal" and "道" in i.model_text for i in issues))

    def test_punctuation_insertions_legal(self):
        raw = "abc中文"
        visible = "a，b。c中文！"
        issues, _ = fidelity_check(raw, visible)
        self.assertEqual(issues, [])


class TestBracketPairs(unittest.TestCase):
    def test_all_paired(self):
        text = "公曰：“小惠未遍。”《诗》云：‘君子。’（注）"
        self.assertEqual(check_bracket_pairs(text), [])

    def test_unclosed_double_quote(self):
        issues = check_bracket_pairs("曰：“未可。")
        self.assertTrue(any(i.kind == "unclosed" and "“" in i.message for i in issues))

    def test_stray_closer(self):
        issues = check_bracket_pairs("可矣”")
        self.assertTrue(any(i.kind == "stray-closer" for i in issues))

    def test_crossing_quotes(self):
        # 外双未闭就出现单闭等交叉情形
        issues = check_bracket_pairs("“外‘内”错配’")
        self.assertTrue(any(i.kind == "mismatch" for i in issues))

    def test_extract_nested_spans(self):
        text = "曰：“外‘内’尾。”"
        spans = extract_quote_spans(text)
        doubles = [s for s in spans if s.is_dialogue_double]
        singles = [s for s in spans if not s.is_dialogue_double]
        self.assertEqual(len(doubles), 1)
        self.assertEqual(doubles[0].inner, "外‘内’尾。")
        self.assertEqual(len(singles), 1)
        self.assertEqual(singles[0].inner, "内")


if __name__ == "__main__":
    unittest.main(verbosity=2)
