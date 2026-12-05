import os
import sys
import types
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _p in (_ROOT, os.path.join(_ROOT, "ok_tasks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import utils
import utils_chaos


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

    def test_chaos_affix_blacklist_matching(self):
        task_list = types.SimpleNamespace(
            default_config={"拉黑卡厄思词条": []},
            config={"拉黑卡厄思词条": ["不安", "坏疽", "疾病"]},
        )
        bl = utils_chaos._get_chaos_affix_blacklist(task_list)
        self.assertEqual(bl, ["不安", "坏疽", "疾病"])
        self.assertEqual(utils_chaos._match_blacklisted_affix("【壞疽3】回合開始時HP減少3%", bl), "坏疽")
        self.assertEqual(utils_chaos._match_blacklisted_affix("【不安1】在安全區域無法休息", bl), "不安")
        self.assertEqual(utils_chaos._match_blacklisted_affix("【精英3】新增6個精英區域", ["精英精英"]), "精英精英")
        self.assertIsNone(utils_chaos._match_blacklisted_affix("【暴君3】怪物攻击力增加30%", bl))

        task_str = types.SimpleNamespace(
            default_config={"拉黑卡厄思词条": []},
            config={"拉黑卡厄思词条": "不安, 损失\n疾病"},
        )
        self.assertEqual(
            utils_chaos._get_chaos_affix_blacklist(task_str),
            ["不安", "损失", "疾病"],
        )

    def test_flash_priority_quota_and_deck_calibration(self):
        flash_priority = ["明灭剑+1", "明灭剑-爆伤", "拔刀"]
        task = types.SimpleNamespace(
            node_status={"flash_picked_counts": {}},
            log_info=lambda *a, **kw: None,
        )

        # 多条目卡牌启用配额，单条目卡牌不启用配额
        self.assertEqual(
            utils._flash_entries_for_card("明灭剑", flash_priority),
            ["明灭剑+1", "明灭剑-爆伤"],
        )
        self.assertEqual(utils._flash_entries_for_card("拔刀", flash_priority), ["拔刀"])

        self.assertTrue(
            utils._is_flash_entry_available_for_card(task, "明灭剑", "明灭剑+1", flash_priority)
        )
        self.assertTrue(
            utils._record_flash_picked(task, "明灭剑", "明灭剑+1", flash_priority)
        )
        self.assertEqual(task.node_status["flash_picked_counts"], {"明灭剑+1": 1})

        # 第一次选中 明灭剑+1 后，明灭剑+1 不可再选，明灭剑-爆伤 仍可选，且仍有未完成配额
        self.assertFalse(
            utils._is_flash_entry_available_for_card(task, "明灭剑", "明灭剑+1", flash_priority)
        )
        self.assertTrue(
            utils._is_flash_entry_available_for_card(task, "明灭剑", "明灭剑-爆伤", flash_priority)
        )
        self.assertTrue(utils._card_has_unfulfilled_flash_quota(task, "明灭剑", flash_priority))

        # 牌库校准：用 max(已记录, 牌库实际张数) 更新，忽略单条目卡牌
        deck_cards = [
            {"name": "明灭剑", "description": "+1 攻击力"},
            {"name": "明灭剑", "description": "-爆伤提升"},
            {"name": "拔刀", "description": "伤害提升"},
        ]
        self.assertTrue(utils._calibrate_flash_counts_from_deck(task, deck_cards, flash_priority))
        self.assertEqual(
            task.node_status["flash_picked_counts"],
            {"明灭剑+1": 1, "明灭剑-爆伤": 1},
        )
        self.assertFalse(utils._card_has_unfulfilled_flash_quota(task, "明灭剑", flash_priority))

        # 单条目卡牌不计数且可无限重复命中
        self.assertFalse(utils._record_flash_picked(task, "拔刀", "拔刀", flash_priority))
        self.assertTrue(utils._is_flash_entry_available_for_card(task, "拔刀", "拔刀", flash_priority))
        self.assertFalse(utils._card_has_unfulfilled_flash_quota(task, "拔刀", flash_priority))

    def test_truncated_card_name_matching_and_flash_exclusion(self):
        # 简称包含全称正常命中
        self.assertTrue(utils._card_name_matches_config("Call", "Call & Response"))
        # 截断单字或残缺超过1字严禁命中
        self.assertFalse(utils._card_name_matches_config("聚光灯", "聚"))
        self.assertFalse(utils._card_name_matches_config("一缕光芒", "一缕"))
        # 截断缺1字且长度>=2允许命中
        self.assertTrue(utils._card_name_matches_config("聚光灯", "聚光"))
        self.assertTrue(utils._card_name_matches_config("一缕光芒", "一缕光"))

        # 闪光排除：卡名截断缺1字但描述词条完整时同样命中排除
        self.assertTrue(
            utils._card_matches_flash_priority_entry(
                "聚光", "上方触发额外攻击", "聚光灯上方", card_names=["聚光灯"]
            )
        )
        self.assertFalse(
            utils._card_matches_flash_priority_entry(
                "聚", "上方触发额外攻击", "聚光灯上方", card_names=["聚光灯"]
            )
        )

    def test_mark_target_cards_in_deck(self):
        cards = [
            {"name": "音乐开始", "x": 0.326, "y": 0.300},
            {"name": "聚光灯", "x": 0.464, "y": 0.300},
        ]
        # 图钉位于第2张卡「聚光灯」右上角 (0.464 + 0.08 = 0.544, 0.300 - 0.04 = 0.260)
        tb = types.SimpleNamespace(x=540, y=255, width=10, height=10)
        task = types.SimpleNamespace(
            frame=object(),
            width=1000,
            height=1000,
            box_of_screen=lambda *a: None,
            find_feature=lambda **kw: [tb],
            log_info=lambda *a, **kw: None,
        )
        matched = utils._mark_target_cards_in_deck(task, cards, page="test")
        self.assertEqual([c["name"] for c in matched], ["聚光灯"])
        self.assertFalse(cards[0]["has_target"])
        self.assertTrue(cards[1]["has_target"])


if __name__ == "__main__":
    unittest.main()
