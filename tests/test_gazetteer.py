"""专名表加载、最长匹配与语境排除规则测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ancient_punct.gazetteer import Gazetteer, validate_gazetteer_file  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"


class TestGazetteer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gz = Gazetteer.load(DATA / "gazetteer.json")

    def test_loads_real_data(self):
        counts = self.gz.summary()
        self.assertGreater(counts["人"], 40)
        self.assertGreater(counts["地"], 15)
        self.assertGreater(counts["书"], 10)
        self.assertEqual(validate_gazetteer_file(DATA / "gazetteer.json"), [])

    def test_longest_match_wins(self):
        ents = self.gz.scan("赵惠文王时得楚和氏璧")
        texts = [(e.text, e.mark_type) for e in ents]
        self.assertIn(("赵惠文王", "人"), texts)
        self.assertIn(("楚", "地"), texts)
        # 「赵」不应在「赵惠文王」内部被重复切出
        zhao = [e for e in ents if e.text == "赵"]
        self.assertEqual(zhao, [])

    def test_state_single_char_marked(self):
        ents = self.gz.scan("夫赵强而燕弱")
        self.assertEqual([(e.text, e.mark_type) for e in ents],
                         [("赵", "地"), ("燕", "地")])

    def test_exclusion_letter_shu(self):
        # 「遗赵王书，愿以…」的「书」是书信义，不得作为书名命中
        ents = self.gz.scan("使人遗赵王书愿以十五城")
        self.assertNotIn("书", [e.text for e in ents])
        self.assertIn(("赵王", "人"), [(e.text, e.mark_type) for e in ents])
        # 但《诗》《书》并列的经典「书」仍须命中
        ents2 = self.gz.scan("诗书虽缺")
        self.assertEqual([(e.text, e.mark_type) for e in ents2],
                         [("诗", "书"), ("书", "书")])

    def test_exclusion_yongshi_wu(self):
        # 「其人勇士」的「武」是普通名词
        ents = self.gz.scan("臣窃以为其人勇士有智谋")
        self.assertNotIn("武", [e.text for e in ents])
        # 苏武传中独立指称的「武」仍命中
        ents2 = self.gz.scan("乃遣武以中郎将使持节")
        self.assertIn(("武", "人"), [(e.text, e.mark_type) for e in ents2])

    def test_exclusion_tianhan_han(self):
        # 年号「天汉」中的「汉」不单独标朝代
        ents = self.gz.scan("天汉元年且鞮侯单于初立恐汉袭之")
        han = [e for e in ents if e.text == "汉"]
        self.assertEqual(len(han), 1)
        self.assertEqual(han[0].start, "天汉元年且鞮侯单于初立恐".__len__())
        # 且鞮侯单于 长词优先
        self.assertIn(("且鞮侯单于", "人"),
                      [(e.text, e.mark_type) for e in ents])

    def test_rare_names_present(self):
        for word, t in [("且鞮侯单于", "人"), ("昆邪王", "人"), ("浞野侯", "人"),
                        ("阏氏", "人"), ("缑王", "人"), ("长勺", "地"),
                        ("霸上", "地"), ("鸿门", "地"), ("箕山", "地"),
                        ("《周易》".strip("《》"), "书"), ("吕览", "书")]:
            self.assertTrue(self.gz.has(word, t), f"{word} 应为 {t} 类")


if __name__ == "__main__":
    unittest.main(verbosity=2)
