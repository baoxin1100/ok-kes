import os
import sys
import types
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _p in (_ROOT, os.path.join(_ROOT, "ok_tasks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import utils


class TestTextMatching(unittest.TestCase):
    def test_is_subsequence_ignores_case_and_whitespace(self):
        self.assertTrue(utils.is_subsequence("承诺VOW", "承诺VOw"))
        self.assertTrue(utils.is_subsequence("承诺VOW", "承诺 VoW"))
        self.assertTrue(utils.is_subsequence("Call & Response", "call & response"))
        self.assertTrue(utils.is_subsequence("Call & Response", "Call&Response"))
        self.assertTrue(utils.is_subsequence("Call&Response", "Call & Response"))
        self.assertFalse(utils.is_subsequence("承诺VOW", "承诺ABC"))

    def test_text_contains_and_reward_matching(self):
        self.assertTrue(utils._text_contains("承诺VOW", "承诺VOw"))
        self.assertTrue(utils._text_contains("Call & Response", "Call&Response"))
        self.assertTrue(utils._text_matches_reward_keyword("承诺VOW", "承诺VoW"))
        self.assertTrue(utils._text_matches_reward_keyword("Call & Response", "call & response"))
        self.assertTrue(utils._text_matches_reward_keyword("Call & Response", "Call&Response"))

    def test_bidirectional_and_meditation_matching(self):
        self.assertTrue(utils._text_matches_bidirectional("承诺VOW", "承诺VOw", max_dist=1))
        self.assertTrue(utils._text_matches_bidirectional("Call & Response", "Call&Response", max_dist=1))

        task = types.SimpleNamespace(
            member_status={"deck": {"冥想": {"承诺VOW": True, "Call & Response": True}}},
        )
        matched = utils._matching_meditation_card_names(
            task,
            [{"name": "承诺VoW"}, {"name": "call&response"}],
        )
        self.assertEqual(matched, ["承诺VOW", "Call & Response"])

    def test_equipment_and_engraving_matching(self):
        name, idx = utils._match_equipment_name("混沌 觸手", ["乱世之触"])
        self.assertEqual((name, idx), ("乱世之触", 0))
        name2, idx2 = utils._match_equipment_name("abc   def", ["ABCDEF"])
        self.assertEqual((name2, idx2), ("ABCDEF", 0))

        eng_kw, eng_idx = utils._match_engraving_text("AP + 1 伤害提升 30%", ["ap+1伤害提升30%"])
        self.assertEqual((eng_kw, eng_idx), ("ap+1伤害提升30%", 0))


if __name__ == "__main__":
    unittest.main()
