from ok import TriggerTask

import re
import random
import time
import sys
import cv2
import os
import numpy as np
from opencc import OpenCC

try:
    from ui_patch import apply_label_tooltip_patch as _apply_label_tooltip_patch
    _apply_label_tooltip_patch()
except Exception:
    pass

_jp2t = OpenCC('jp2t')  # 日文新字体转繁体
_t2s = OpenCC('t2s')  # 繁体转简体

def _normalize_text(text):
    """先将日文汉字字形转繁体，再统一转换为简体。"""
    return _t2s.convert(_jp2t.convert(text))


def _normalize_match_text(text) -> str:
    """在日繁转简基础上移除空白并转为小写，用于卡牌/装备/关键词容错匹配。"""
    if text is None:
        return ""
    return re.sub(r"\s+", "", _normalize_text(str(text))).lower()


def _text_contains(keyword, text) -> bool:
    """忽略空白与英文字母大小写判断 text 是否包含 keyword。"""
    norm_kw = _normalize_match_text(keyword)
    norm_txt = _normalize_match_text(text)
    return bool(norm_kw and norm_kw in norm_txt)


def _text_matches_bidirectional(first, second, max_dist=None) -> bool:
    """忽略空白与英文字母大小写进行双向包含匹配，可选编辑距离限制。"""
    norm_first = _normalize_match_text(first)
    norm_second = _normalize_match_text(second)
    if not norm_first or not norm_second:
        return False
    if norm_first not in norm_second and norm_second not in norm_first:
        return False
    if max_dist is not None:
        return _edit_distance(norm_first, norm_second, max_dist=max_dist)
    return True


def _text_matches_reward_keyword(keyword, card_name) -> bool:
    """奖励卡牌名称匹配：忽略空白与大小写，包含且编辑距离<=1。"""
    norm_kw = _normalize_match_text(keyword)
    norm_name = _normalize_match_text(card_name)
    return bool(
        norm_kw
        and norm_name
        and norm_kw in norm_name
        and _edit_distance(norm_kw, norm_name, max_dist=1)
    )


def _card_name_matches_config(configured_name, recognized_name) -> bool:
    """牌库选卡名称匹配：支持简称包含全称，截断漏字时要求长度>=2且最多缺1字。"""
    norm_target = _normalize_match_text(configured_name)
    norm_card = _normalize_match_text(recognized_name)
    if not norm_target or not norm_card:
        return False
    if norm_target in norm_card:
        return True
    if norm_card in norm_target:
        return len(norm_card) >= 2 and (len(norm_target) - len(norm_card)) <= 1
    return False


def _card_matches_flash_priority_entry(
    card_name: str, card_desc: str, entry: str, card_names=None
) -> bool:
    """判断牌库卡牌是否命中闪光优先级条目（兼容卡名截断缺1字但描述完整）。"""
    cleaned_entry = entry.strip() if isinstance(entry, str) else ""
    if not cleaned_entry:
        return False
    combined_text = f"{card_name}：:{card_desc}"
    if is_subsequence(cleaned_entry, combined_text):
        return True
    norm_entry = _normalize_match_text(cleaned_entry)
    for cfg_name in card_names or []:
        if not isinstance(cfg_name, str) or not cfg_name.strip():
            continue
        if not _card_name_matches_config(cfg_name, card_name):
            continue
        norm_cfg = _normalize_match_text(cfg_name)
        if not norm_cfg or not norm_entry.startswith(norm_cfg):
            continue
        desc_suffix = norm_entry[len(norm_cfg):]
        if not desc_suffix or is_subsequence(desc_suffix, card_desc):
            return True
    return False


def _edit_distance(s1, s2, max_dist=1):
    """计算两个字符串的编辑距离是否 <= max_dist。"""
    if abs(len(s1) - len(s2)) > max_dist:
        return False
    if not s1 or not s2:
        return max(len(s1), len(s2)) <= max_dist
    m, n = len(s1), len(s2)
    prev = list(range(n + 1))
    for i in range(1, m + 1):
        curr = [i] + [0] * n
        for j in range(1, n + 1):
            cost = 0 if s1[i - 1] == s2[j - 1] else 1
            curr[j] = min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[n] <= max_dist


def is_subsequence(first: str, second: str) -> bool:
    """判断第一个字符串是否为第二个字符串的子序列（忽略空白与英文字母大小写）。"""
    norm_first = _normalize_match_text(first)
    norm_second = _normalize_match_text(second)
    if not norm_first:
        return True
    second_iter = iter(norm_second)
    return all(char in second_iter for char in norm_first)


def _move_and_click(task: TriggerTask, x, y):
    """先将鼠标移动到目标位置，等待界面响应后再点击。"""
    page_handler = sys._getframe(1).f_code.co_name
    task.log_info(
        f"页面处理「{page_handler}」触发点击事件，点击目标坐标=({x:.3f}, {y:.3f})"
    )
    task.move_relative(x, y)
    task.sleep(0.5)
    task.click(x, y)


def _simplify_texts(texts):
    """将OCR结果按 jp2t → t2s 批量转换为简体（原地修改）。"""
    for b in texts:
        b.name = _normalize_text(b.name)
    return texts


def _get_config_value(task: TriggerTask, key, default):
    """读取运行时配置，优先从 task.config 读取，其次 default_config，最后使用默认值。返回前将字符串转简体。"""
    if hasattr(task, 'config') and key in task.config:
        value = task.config[key]
    else:
        value = getattr(task, 'default_config', {}).get(key, default)
    if isinstance(value, str):
        value = _normalize_text(value).strip()
    elif isinstance(value, (list, tuple)):
        value = [
            _normalize_text(v).strip() if isinstance(v, str) else v
            for v in value
        ]
    return value


def _get_card_list(task: TriggerTask, key):
    """读取列表配置，解析失败返回空列表。"""
    value = _get_config_value(task, key, [])
    return list(value) if isinstance(value, (list, tuple)) else []


def _get_card_reward_list_raw(task: TriggerTask):
    """读取卡牌奖励列表配置（兼容旧版“卡牌奖励优先级”键名）。"""
    priority = _get_card_list(task, "卡牌奖励列表")
    if not priority:
        priority = _get_card_list(task, "卡牌奖励优先级")
    return [str(name).strip() for name in priority if isinstance(name, str) and name.strip()]


def _get_remaining_card_reward_list(task: TriggerTask):
    """按配额返回本局仍可继续获取的卡牌奖励列表（每一项计为1次获取配额）。"""
    configured = _get_card_reward_list_raw(task)
    if not configured:
        return []
    quota = {}
    for name in configured:
        quota[name] = quota.get(name, 0) + 1
    ns = getattr(task, "node_status", None)
    taken_counts = ns.get("reward_card_counts", {}) if isinstance(ns, dict) else {}
    remaining = []
    for name in configured:
        if name not in remaining and taken_counts.get(name, 0) < quota[name]:
            remaining.append(name)
    return remaining


def _get_card_reward_priority(task: TriggerTask):
    """读取本局剩余可获取的卡牌奖励列表，并将刷初始卡牌配置置于最高优先级。"""
    priority = _get_remaining_card_reward_list(task)
    initial_card_name = _get_config_value(task, "刷初始卡牌", "")
    initial_card_name = initial_card_name.strip() if isinstance(initial_card_name, str) else ""
    if initial_card_name:
        priority = [
            initial_card_name,
            *(name for name in priority if name != initial_card_name),
        ]
    return priority


# 游戏语言 → 映射文件路径
_GAME_LANG_FILE_MAP = {
    "繁体中文": os.path.join(os.path.dirname(__file__), 'assets', 'game_text_map', 'zh_tw.py'),
}
# 已加载的映射缓存 {语言: SERVER_TEXT_MAP字典}
_LOADED_MAPS = {}


def _load_game_text_map(game_lang):
    """加载指定语言的映射表（带缓存）。"""
    if game_lang not in _LOADED_MAPS:
        file_path = _GAME_LANG_FILE_MAP.get(game_lang)
        if file_path and os.path.exists(file_path):
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location(f"_game_map_{game_lang}", file_path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                _LOADED_MAPS[game_lang] = getattr(mod, 'SERVER_TEXT_MAP', {})
            except Exception:
                _LOADED_MAPS[game_lang] = {}
        else:
            _LOADED_MAPS[game_lang] = {}
    return _LOADED_MAPS[game_lang]


def _get_game_language(task: TriggerTask):
    """获取当前模式配置的游戏语言。"""
    try:
        return str(task.config.get('游戏语言', '简体中文')).strip() or '简体中文'
    except Exception:
        return '简体中文'


def _get_game_text(task: TriggerTask, default_text):
    """根据当前模式配置的游戏语言，返回对应服务器版本的搜索文本。"""
    game_lang = _get_game_language(task)

    if game_lang == '简体中文':
        return default_text

    mapping = _load_game_text_map(game_lang)
    return mapping.get(default_text, default_text)


def _migrate_route_boss_to_elite(task: TriggerTask):
    """迁移用户配置中"路线优先级"的"boss"为"精英"（兼容旧配置）。"""
    try:
        if hasattr(task, 'config') and '路线优先级' in task.config:
            priority = task.config['路线优先级']
            if isinstance(priority, (list, tuple)):
                new_priority = ["精英" if v == "boss" else v for v in priority]
                if new_priority != list(priority):
                    task.config['路线优先级'] = new_priority
                    from ok.gui.Communicate import communicate
                    communicate.task_list_updated.emit()
                    task.log_info(f"迁移路线优先级配置: boss→精英 {new_priority}")
    except Exception:
        pass


def _get_route_priority(task: TriggerTask):
    """读取路线节点优先级配置，返回列表；解析失败使用默认顺序。"""
    value = _get_config_value(task, '路线优先级', ["休息", "事件", "小怪", "精英"])
    return list(value) if isinstance(value, (list, tuple)) else ["休息", "事件", "小怪", "精英"]


# ------------------------- 通用工具 -------------------------

def _get_current_credit(task: TriggerTask):
    """读取当前信用点数，兼容顶部栏有无赛季图标及不同位数导致的坐标偏移。"""
    candidates = []
    for box in getattr(task, "all_texts", []) or []:
        cx = (box.x + box.width / 2) / task.width
        cy = (box.y + box.height / 2) / task.height
        if 0.675 <= cx <= 0.815 and 0.025 <= cy <= 0.085:
            text = box.name.strip().replace(",", "")
            if text.isdigit():
                candidates.append((cx, int(text)))
    if candidates:
        # 信用点始终位于顶部资源栏最右侧的数字框
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]

    credit = 0
    for pos_x, pos_y in [
        (0.794, 0.054),
        (0.763, 0.054),
        (0.734, 0.053),
        (0.697, 0.054),
    ]:
        box = find_box_at_point(task, pos_x, pos_y)
        if box and box.name.strip().replace(",", "").isdigit():
            val = int(box.name.strip().replace(",", ""))
            if val > credit:
                credit = val
    return credit


def _neutral_card_limit(task: TriggerTask):
    """卡厄思模式每局最多允许在商店购买3张中立牌。"""
    return 3 if task.name == "自动卡厄思模式" else None


def _neutral_card_limit_reached(task: TriggerTask):
    """判断本局获得的中立牌是否已达到固定上限。"""
    limit = _neutral_card_limit(task)
    if limit is None:
        return False
    acquired = getattr(task, "node_status", {}).get("neutral_card_count", 0)
    return acquired >= limit


def _record_removed_cards(task: TriggerTask, count=1):
    """记录本局实际完成移除的卡牌数量。"""
    node_status = getattr(task, "node_status", None)
    if not isinstance(node_status, dict):
        return
    count = max(1, int(count))
    node_status["removed_card_count"] = (
        node_status.get("removed_card_count", 0) + count
    )
    task.log_info(
        f"本局移除卡牌数量增加{count}，"
        f"当前共{node_status['removed_card_count']}张"
    )
    _save_chaos_run_state(task)


def _record_neutral_card(task: TriggerTask):
    """记录本局实际获得一张中立牌。"""
    node_status = getattr(task, "node_status", None)
    if not isinstance(node_status, dict):
        return
    node_status["neutral_card_count"] = (
        node_status.get("neutral_card_count", 0) + 1
    )
    task.log_info(
        f"本局获得中立牌数量增加1，"
        f"当前共{node_status['neutral_card_count']}张"
    )
    _save_chaos_run_state(task)


def _parse_discounted_price(price_text):
    """解析可能将折扣前后价格连在一起或带空格/删除线符号的 OCR 数字。"""
    price_text = str(price_text or "").strip()
    nums = re.findall(r"\d+", price_text)
    if not nums:
        return None
    if len(nums) >= 2:
        return int(nums[-1])
    digits = nums[0]
    if len(digits) == 6:
        return int(digits[-3:])
    if len(digits) in (4, 5):
        return int(digits[-2:])
    return int(digits)


def _get_current_hp_percent(task: TriggerTask):
    """读取当前生命值百分比，无法识别时返回 False。"""
    hp_box = find_box_at_point(task, 0.209, 0.040)
    if not hp_box:
        return False
    hp_match = re.search(r'(\d+)/(\d+)', hp_box.name)
    if not hp_match:
        return False
    current_hp = int(hp_match.group(1))
    max_hp = int(hp_match.group(2))
    if max_hp <= 0:
        return False
    hp_percent = int(current_hp * 100 / max_hp)
    hp_log = f"当前生命值: {current_hp}/{max_hp} = {hp_percent}%"
    if getattr(task, "_last_logged_hp", None) != hp_log:
        task._last_logged_hp = hp_log
        task.log_info(hp_log)
    return hp_percent


def find_box_at_point(task: TriggerTask, rel_x, rel_y):
    """查找包含相对坐标点的 box，多个命中时返回面积最小的（最精确）。"""
    px, py = rel_x * task.width, rel_y * task.height
    hits = [b for b in task.all_texts
            if b.x <= px <= b.x + b.width and b.y <= py <= b.y + b.height]
    return min(hits, key=lambda b: b.area()) if hits else None


def find_target_card(task: TriggerTask):
    """查找target卡牌特征，返回特征框列表及其对应的相对点击位置。"""
    search_box = task.box_of_screen(0.090, 0.179, 0.927, 0.342)
    target_boxes = task.find_feature(feature_name="target", box=search_box) or []
    click_positions = []
    for target_box in target_boxes:
        center_x = (target_box.x + target_box.width / 2) / task.width
        center_y = (target_box.y + target_box.height / 2) / task.height
        click_positions.append((
            min(1.0, max(0.0, center_x - 0.0975)),
            min(1.0, max(0.0, center_y + 0.2460)),
        ))
    return target_boxes, click_positions


def _match_target_cards(task: TriggerTask, cards):
    """将 find_target_card 识别到的位置与 recognize_cards 结果逐一对齐，返回 [(click_pos, card_or_None), ...]。"""
    target_boxes, click_positions = find_target_card(task)
    if not target_boxes:
        return []
    matched = []
    for pos in click_positions:
        nearest = None
        if cards:
            candidates = [
                card for card in cards
                if abs(card["x"] - pos[0]) <= 0.15 and abs(card["y"] - pos[1]) <= 0.25
            ]
            if candidates:
                nearest = min(
                    candidates,
                    key=lambda c: (c["x"] - pos[0]) ** 2 + (c["y"] - pos[1]) ** 2,
                )
        matched.append((pos, nearest))
    return matched


def _mark_target_cards_in_deck(
    task: TriggerTask,
    cards,
    region=(0.25, 0.08, 0.96, 0.90),
    page="",
):
    """在牌库网格区域识别图钉(target)标记，并绑定到最近的候选卡牌(card['has_target'])。"""
    for card in cards or []:
        card["has_target"] = False
    if not cards or getattr(task, "frame", None) is None:
        return []

    deck_box = task.box_of_screen(*region)
    target_boxes = task.find_feature(
        feature_name="target",
        box=deck_box,
        threshold=0.75,
    ) or []
    if not target_boxes and hasattr(task, "get_feature_by_name"):
        try:
            feat = task.get_feature_by_name("target")
            mat = getattr(feat, "mat", None)
            if mat is not None and mat.size > 0:
                for scale in (0.67, 0.75, 0.85):
                    w = max(4, int(round(mat.shape[1] * scale)))
                    h = max(4, int(round(mat.shape[0] * scale)))
                    scaled = cv2.resize(mat, (w, h), interpolation=cv2.INTER_AREA)
                    hits = task.find_feature(
                        template=scaled,
                        box=deck_box,
                        threshold=0.75,
                    ) or []
                    if hits:
                        target_boxes.extend(hits)
                        break
        except Exception:
            pass

    matched_cards = []
    prefix = f"{page}: " if page else ""
    for tb in target_boxes:
        tx = (tb.x + tb.width / 2) / task.width
        ty = (tb.y + tb.height / 2) / task.height
        candidates = [
            card for card in cards
            if card["x"] - 0.02 <= tx <= card["x"] + 0.13
            and card["y"] - 0.10 <= ty <= card["y"] + 0.06
        ]
        if not candidates:
            continue
        nearest = min(
            candidates,
            key=lambda c: (tx - (c["x"] + 0.08)) ** 2 + (ty - (c["y"] - 0.04)) ** 2,
        )
        nearest["has_target"] = True
        matched_cards.append(nearest)
        task.log_info(
            f"{prefix}检测到牌库图钉(target)标记卡牌「{nearest['name']}」({tx:.3f}, {ty:.3f})"
        )
    return matched_cards


def _find_confirm_box(task: TriggerTask):
    """查找通用底部确认按钮 box。"""
    confirm_region = (0.267, 0.867, 0.991, 0.979)
    return next(
        (
            text_box
            for text_box in task.all_texts
            if _clean_match(text_box.name, "确认")
            and confirm_region[0]
            <= (text_box.x + text_box.width / 2) / task.width
            <= confirm_region[2]
            and confirm_region[1]
            <= (text_box.y + text_box.height / 2) / task.height
            <= confirm_region[3]
        ),
        None,
    )


def _find_active_confirm_box(task: TriggerTask):
    """查找已激活（非灰色）的通用底部确认按钮，用于防止重复点击卡牌导致取消选中。"""
    box = _find_confirm_box(task)
    if box and is_button_active(task, box):
        return box
    return None


def _commit_pending_copy_card(task: TriggerTask):
    """在点击底部确认按钮时提交待确认的复制卡牌及奖励卡牌计数。"""
    ns = getattr(task, "node_status", None)
    if not isinstance(ns, dict):
        return
    pending = ns.pop("pending_copy_card", "")
    if pending:
        counts = ns.setdefault("copied_card_counts", {})
        counts[pending] = counts.get(pending, 0) + 1
        task.log_info(f"确认复制卡牌「{pending}」，本局累计复制次数={counts[pending]}")
        _save_chaos_run_state(task)
    pending_reward = ns.pop("pending_reward_card", "")
    if pending_reward:
        _record_reward_card_taken(task, pending_reward)


def _record_reward_card_taken(task: TriggerTask, card_key: str):
    """记录本局已获取的卡牌奖励列表配额计数。"""
    if not card_key:
        return
    ns = getattr(task, "node_status", None)
    if not isinstance(ns, dict):
        return
    counts = ns.setdefault("reward_card_counts", {})
    counts[card_key] = counts.get(card_key, 0) + 1
    task.log_info(f"确认获取奖励卡牌「{card_key}」，本局累计获取次数={counts[card_key]}")
    _save_chaos_run_state(task)


def _recognize_cards_by_features(
    task: TriggerTask,
    region,
    page,
    feature_types,
    min_feature_distance,
    name_offsets,
    type_offsets,
    description_offsets,
    name_only_feature_thresholds=None,
    allow_empty_type_threshold=None,
):
    """按指定特征和相对位置识别卡牌。"""
    search_box = task.box_of_screen(*region)
    feature_candidates = []
    for feature_name, feature_type in feature_types.items():
        feature_boxes = task.find_feature(
            feature_name=feature_name,
            box=search_box,
            threshold=0.65,
        ) or []
        for feature_box in feature_boxes:
            feature_candidates.append((feature_name, feature_type, feature_box))

    def feature_distance(first, second):
        first_x = (first.x + first.width / 2) / task.width
        first_y = (first.y + first.height / 2) / task.height
        second_x = (second.x + second.width / 2) / task.width
        second_y = (second.y + second.height / 2) / task.height
        return (
            (first_x - second_x) ** 2 + (first_y - second_y) ** 2
        ) ** 0.5

    filtered_features = []
    for candidate in sorted(
        feature_candidates,
        key=lambda item: item[2].confidence,
        reverse=True,
    ):
        if any(
            feature_distance(candidate[2], kept[2]) < min_feature_distance
            for kept in filtered_features
        ):
            continue
        filtered_features.append(candidate)

    cards = []
    log_prefix = f"{page}: " if page else ""
    for feature_name, feature_type, feature_box in filtered_features:
        center_x = (feature_box.x + feature_box.width / 2) / task.width
        center_y = (feature_box.y + feature_box.height / 2) / task.height
        name_region = (
            max(0.0, center_x + name_offsets[0]),
            max(0.0, center_y + name_offsets[1]),
            min(1.0, center_x + name_offsets[2]),
            min(1.0, center_y + name_offsets[3]),
        )
        type_region = (
            max(0.0, center_x + type_offsets[0]),
            max(0.0, center_y + type_offsets[1]),
            min(1.0, center_x + type_offsets[2]),
            min(1.0, center_y + type_offsets[3]),
        )
        desc_region = (
            max(0.0, center_x + description_offsets[0]),
            max(0.0, center_y + description_offsets[1]),
            min(1.0, center_x + description_offsets[2]),
            min(1.0, center_y + description_offsets[3]),
        )
        card_name = _get_region_text(task, name_region).strip()
        task.log_info(
            f"{log_prefix}卡牌识别调试: 特征={feature_name}，"
            f"特征中心=({center_x:.4f},{center_y:.4f})，"
            f"特征置信度={feature_box.confidence:.4f}，"
            f"名称区域={tuple(round(value, 4) for value in name_region)}，"
            f"名称OCR={_region_text_debug_info(task, name_region)}，"
            f"类型区域={tuple(round(value, 4) for value in type_region)}，"
            f"类型OCR={_region_text_debug_info(task, type_region)}，"
            f"描述区域={tuple(round(value, 4) for value in desc_region)}"
        )
        if not card_name:
            task.log_info(f"{log_prefix}卡牌识别调试: 因名称为空排除该特征")
            continue
        card_type = _get_region_text(task, type_region).strip()
        description = _get_region_text(task, desc_region)
        name_only_threshold = (name_only_feature_thresholds or {}).get(
            feature_name
        )
        allow_name_only = (
            name_only_threshold is not None
            and feature_box.confidence > name_only_threshold
        )
        allow_empty_type = (
            allow_empty_type_threshold is not None
            and feature_box.confidence > allow_empty_type_threshold
        )
        if not allow_name_only and (
            not description or (not card_type and not allow_empty_type)
        ):
            task.log_info(
                f"{log_prefix}卡牌识别调试: 因类型或描述缺失排除该特征，"
                f"类型=「{card_type}」，描述=「{description}」"
            )
            continue
        cards.append({
            "name": card_name,
            "type": card_type,
            "description": description,
            "feature_name": feature_name,
            "feature_type": feature_type,
            "confidence": feature_box.confidence,
            "feature_box": feature_box,
            "x": (name_region[0] + name_region[2]) / 2,
            "y": (name_region[1] + name_region[3]) / 2,
            "name_region": name_region,
            "type_region": type_region,
            "description_region": desc_region,
        })
    cards.sort(key=lambda card: card["feature_box"].x)
    if cards:
        task.log_info(f"{log_prefix}卡牌识别到{len(cards)}张卡牌")
        for index, card in enumerate(cards, 1):
            task.log_info(
                f"{log_prefix}卡牌{index}: 名称=「{card['name']}」，"
                f"类型=「{card['type'] or card['feature_type']}」，"
                f"描述=「{card['description']}」，"
                f"特征={card['feature_name']}，置信度={card['confidence']:.4f}"
            )
    return cards


def recognize_cards(
    task: TriggerTask,
    region=(0.021, 0.172, 0.988, 0.432),
    page="",
):
    """识别卡牌选择页面中的卡牌。"""
    return _recognize_cards_by_features(
        task=task,
        region=region,
        page=page,
        feature_types={
            "attack": "攻击/基础攻击",
            "skill": "技能/基础技能",
            "enhance": "强化",
            "hex": "咒术",
            "abnormal": "状态异常",
        },
        min_feature_distance=(
            (0.618 - 0.454) ** 2 + (0.304 - 0.306) ** 2
        ) ** 0.5,
        name_offsets=(-0.0150, -0.0635, 0.1450, -0.0175),
        type_offsets=(0.0120, -0.0205, 0.1090, 0.0245),
        description_offsets=(-0.0565, 0.1190, 0.1495, 0.4900),
    )


def recognize_cards_in_deck(
    task: TriggerTask,
    region=(0.274, 0.108, 0.929, 0.874),
    page="",
):
    """识别卡组区域中的卡牌，并标记金色边框选中的卡牌。"""
    cards = _recognize_cards_by_features(
        task=task,
        region=region,
        page=page,
        feature_types={
            "attack_in_deck": "攻击/基础攻击",
            "skill_in_deck": "技能/基础技能",
            "enhance_in_deck": "强化",
            "hex_in_deck": "咒术",
            "hex_in_deck_tw": "诅咒",
        },
        min_feature_distance=(
            (0.464 - 0.326) ** 2 + (0.175 - 0.175) ** 2
        ) ** 0.5,
        name_offsets=(-0.0090, -0.0435, 0.0900, -0.0105),
        type_offsets=(0.0070, -0.0175, 0.0880, 0.0175),
        description_offsets=(-0.0370, 0.0515, 0.1000, 0.3295),
        name_only_feature_thresholds={
            "hex_in_deck": 0.90,
            "hex_in_deck_tw": 0.90,
        },
        allow_empty_type_threshold=0.90,
    )
    _mark_selected_card_by_gold_border(task, cards, page=page)
    return cards


def recognize_event_options(
    task: TriggerTask,
    region=(0.198, 0.840, 0.803, 1.000),
    page="",
):
    """按事件选项特征识别最多三个事件描述。"""
    event_region = task.box_of_screen(*region)
    event_features = []
    for feature_name in ("event1", "event2", "event3", "event4", "event5", "event6", "event7", "event8", "event9", "event10"):
        for feature_box in task.find_feature(
            feature_name=feature_name,
            box=event_region,
            threshold=0.90 if feature_name in ("event9", "event10") else 0.70,
        ) or []:
            center_x = (feature_box.x + feature_box.width / 2) / task.width
            center_y = (feature_box.y + feature_box.height / 2) / task.height
            event_features.append(
                (feature_name, feature_box, center_x, center_y)
            )

    filtered_features = []
    for candidate in sorted(
        event_features,
        key=lambda item: item[1].confidence,
        reverse=True,
    ):
        if any(
            (
                (candidate[2] - kept[2]) ** 2
                + (candidate[3] - kept[3]) ** 2
            ) ** 0.5 < 0.207
            for kept in filtered_features
        ):
            continue
        filtered_features.append(candidate)
        if len(filtered_features) >= 3:
            break

    filtered_features.sort(key=lambda item: item[2])
    event_options = []
    for feature_name, feature_box, center_x, center_y in filtered_features:
        description_region = (
            max(0.0, center_x - 0.119),
            max(0.0, center_y - 0.208),
            min(1.0, center_x + 0.122),
            min(1.0, center_y - 0.021),
        )
        description = _get_region_text(task, description_region).strip()
        if not description:
            continue
        event_options.append({
            "x": center_x,
            "y": center_y,
            "description": description,
            "description_region": description_region,
            "feature_name": feature_name,
            "confidence": feature_box.confidence,
        })

    if event_options:
        prefix = f"{page}: " if page else ""
        task.log_info(f"{prefix}识别到{len(event_options)}个事件选项")
        for index, event_option in enumerate(event_options, 1):
            task.log_info(
                f"{prefix}事件选项{index}: 描述=「{event_option['description']}」，"
                f"特征={event_option['feature_name']}，"
                f"置信度={event_option['confidence']:.4f}"
            )
    return event_options


def recognize_map_connections(
    task: TriggerTask,
    region=(0.019, 0.633, 0.380, 0.972),
    feature_threshold=0.85,
    line_threshold=0.30,
    special_feature_threshold=0.65,
):
    """识别小地图节点，并根据节点之间亮线的连续覆盖率生成连通关系。"""
    if task.frame is None:
        task.log_info("小地图连通关系识别失败：当前画面为空")
        return {"nodes": [], "connections": [], "adjacency": {}}

    node_types = {
        "position_in_map": "当前位置",
        "settlement_in_map": "结算",
        "enemy_in_map": "小怪",
        "safezoom_in_map": "休息",
        "elite_in_map": "精英",
        "event_in_map": "事件",
    }
    # 值大于0表示优先进入，小于0表示降低进入优先级；后续新增标志只需
    # 在这里登记，不需要改动识别和绑定逻辑。
    special_feature_priorities = {
        "kalei_in_map": 1,
        "shop_in_map": 1,
        "seal_in_map": 1,
        "hard_in_map": -1,
    }
    search_box = task.box_of_screen(*region)
    candidates = []
    for feature_name, node_type in node_types.items():
        for feature_box in task.find_feature(
            feature_name=feature_name,
            box=search_box,
            threshold=feature_threshold,
        ) or []:
            center_x = (feature_box.x + feature_box.width / 2) / task.width
            center_y = (feature_box.y + feature_box.height / 2) / task.height
            # 当前位置是水滴形图标，线路实际连接点在图标下方尖端而非中心。
            if feature_name == "position_in_map":
                center_y += (feature_box.height / task.height) * 0.36
            candidates.append({
                "feature_name": feature_name,
                "type": node_type,
                "x": center_x,
                "y": center_y,
                "confidence": float(feature_box.confidence),
                "feature_box": feature_box,
            })

    position_candidates = [
        candidate for candidate in candidates
        if candidate["feature_name"] == "position_in_map"
    ]
    position_x = None
    passed_feature_x_limit = None
    if position_candidates:
        position_x = max(
            position_candidates,
            key=lambda item: item["confidence"],
        )["x"]
        passed_feature_x_limit = position_x + 0.027
        original_candidate_count = len(candidates)
        candidates = [
            candidate for candidate in candidates
            if candidate["feature_name"] == "position_in_map"
            or candidate["x"] >= passed_feature_x_limit
        ]
        task.log_info(
            f"小地图当前位置X={position_x:.4f}，过滤X小于"
            f"{passed_feature_x_limit:.4f}的已走过节点，"
            f"排除{original_candidate_count - len(candidates)}个普通节点特征"
        )

    # 同一节点可能被多个普通节点模板命中。按给定的两个参考点
    # (0.229, 0.674)、(0.257, 0.674)之间的距离去重，只保留最高置信度。
    feature_dedup_distance = (
        (0.257 - 0.229) ** 2 + (0.674 - 0.674) ** 2
    ) ** 0.5
    nodes = []
    for candidate in sorted(
        candidates,
        key=lambda item: item["confidence"],
        reverse=True,
    ):
        if any(
            (
                (candidate["x"] - kept["x"]) ** 2
                + (candidate["y"] - kept["y"]) ** 2
            ) ** 0.5 < feature_dedup_distance
            for kept in nodes
        ):
            continue
        nodes.append(candidate)
    # 小地图的推进方向是从左到右。先按横坐标聚类成列，再在每列内
    # 从上到下排序，保证节点编号与实际可选顺序一致。
    columns = []
    for node in sorted(nodes, key=lambda item: item["x"]):
        column = next(
            (
                existing
                for existing in columns
                if abs(node["x"] - existing["center_x"]) < 0.025
            ),
            None,
        )
        if column is None:
            columns.append({"center_x": node["x"], "nodes": [node]})
            continue
        column["nodes"].append(node)
        column["center_x"] = sum(
            item["x"] for item in column["nodes"]
        ) / len(column["nodes"])

    nodes = []
    for column_index, column in enumerate(columns):
        column_nodes = sorted(column["nodes"], key=lambda item: item["y"])
        for row_index, node in enumerate(column_nodes, start=1):
            node["column"] = column_index
            node["row"] = row_index
            node["id"] = len(nodes)
            node["special_features"] = []
            node["special_priority"] = 0
            nodes.append(node)

    # 每个特殊标志只绑定到距离最近的一个节点。节点可以同时具有多个标志。
    special_features = []
    for feature_name, priority in special_feature_priorities.items():
        for feature_box in task.find_feature(
            feature_name=feature_name,
            box=search_box,
            threshold=special_feature_threshold,
        ) or []:
            special_feature = {
                "feature_name": feature_name,
                "priority": priority,
                "x": (feature_box.x + feature_box.width / 2) / task.width,
                "y": (feature_box.y + feature_box.height / 2) / task.height,
                "confidence": float(feature_box.confidence),
                "feature_box": feature_box,
            }
            if (
                passed_feature_x_limit is not None
                and special_feature["x"] < passed_feature_x_limit
            ):
                task.log_info(
                    f"小地图特殊标志{feature_name}位于已走过区域，"
                    f"X={special_feature['x']:.4f}，排除"
                )
                continue
            special_features.append(special_feature)
    filtered_special_features = []
    for special_feature in sorted(
        special_features,
        key=lambda item: item["confidence"],
        reverse=True,
    ):
        if any(
            (
                (special_feature["x"] - kept["x"]) ** 2
                + (special_feature["y"] - kept["y"]) ** 2
            ) ** 0.5 < feature_dedup_distance
            for kept in filtered_special_features
        ):
            continue
        filtered_special_features.append(special_feature)
    special_features = filtered_special_features
    for special_feature in special_features:
        nearest_node = min(
            nodes,
            key=lambda node: (
                (node["x"] - special_feature["x"]) ** 2
                + (node["y"] - special_feature["y"]) ** 2
            ),
            default=None,
        )
        if nearest_node is None:
            continue
        distance = (
            (nearest_node["x"] - special_feature["x"]) ** 2
            + (nearest_node["y"] - special_feature["y"]) ** 2
        ) ** 0.5
        if distance > 0.035:
            continue
        special_feature["node_id"] = nearest_node["id"]
        nearest_node["special_features"].append(special_feature)
        nearest_node["special_priority"] += special_feature["priority"]

    gray = cv2.cvtColor(task.frame[:, :, :3], cv2.COLOR_BGR2GRAY)
    frame_height, frame_width = gray.shape[:2]
    perpendicular_radius = max(2, round(frame_height * 0.004))

    def line_brightness_ratio(first, second):
        start_x = first["x"] * frame_width
        start_y = first["y"] * frame_height
        end_x = second["x"] * frame_width
        end_y = second["y"] * frame_height
        delta_x = end_x - start_x
        delta_y = end_y - start_y
        pixel_distance = (delta_x ** 2 + delta_y ** 2) ** 0.5
        if pixel_distance <= 0:
            return 0.0
        perpendicular_x = -delta_y / pixel_distance
        perpendicular_y = delta_x / pixel_distance
        sample_count = max(8, round(pixel_distance * 0.40))
        bright_samples = 0
        for progress in np.linspace(0.30, 0.70, sample_count):
            sample_x = start_x + delta_x * progress
            sample_y = start_y + delta_y * progress
            band_values = []
            for offset in range(-perpendicular_radius, perpendicular_radius + 1):
                pixel_x = int(round(sample_x + perpendicular_x * offset))
                pixel_y = int(round(sample_y + perpendicular_y * offset))
                if 0 <= pixel_x < frame_width and 0 <= pixel_y < frame_height:
                    band_values.append(gray[pixel_y, pixel_x])
            if band_values and max(band_values) >= 110:
                bright_samples += 1
        return bright_samples / sample_count

    connections = []
    adjacency = {node["id"]: [] for node in nodes}

    def has_intermediate_node(first, second):
        vector_x = second["x"] - first["x"]
        vector_y = second["y"] - first["y"]
        vector_length_squared = vector_x ** 2 + vector_y ** 2
        if vector_length_squared <= 0:
            return False
        for other in nodes:
            if other is first or other is second:
                continue
            progress = (
                (other["x"] - first["x"]) * vector_x
                + (other["y"] - first["y"]) * vector_y
            ) / vector_length_squared
            if not 0.12 < progress < 0.88:
                continue
            projected_x = first["x"] + vector_x * progress
            projected_y = first["y"] + vector_y * progress
            if (
                (other["x"] - projected_x) ** 2
                + (other["y"] - projected_y) ** 2
            ) ** 0.5 < 0.025:
                return True
        return False

    def has_intermediate_special_feature(first, second):
        """判断候选连线是否穿过属于第三个节点的特殊标志。"""
        vector_x = second["x"] - first["x"]
        vector_y = second["y"] - first["y"]
        vector_length_squared = vector_x ** 2 + vector_y ** 2
        if vector_length_squared <= 0:
            return False
        endpoint_ids = {first["id"], second["id"]}
        for special_feature in special_features:
            if special_feature.get("node_id") in endpoint_ids:
                continue
            progress = (
                (special_feature["x"] - first["x"]) * vector_x
                + (special_feature["y"] - first["y"]) * vector_y
            ) / vector_length_squared
            if not 0.12 < progress < 0.88:
                continue
            projected_x = first["x"] + vector_x * progress
            projected_y = first["y"] + vector_y * progress
            if (
                (special_feature["x"] - projected_x) ** 2
                + (special_feature["y"] - projected_y) ** 2
            ) ** 0.5 < 0.015:
                return True
        return False

    for first_index, first in enumerate(nodes):
        for second in nodes[first_index + 1:]:
            # 只保留当前列指向右侧相邻列的边，不生成反向邻接关系。
            if second["column"] != first["column"] + 1:
                continue
            delta_x = abs(first["x"] - second["x"])
            delta_y = abs(first["y"] - second["y"])
            distance = (delta_x ** 2 + delta_y ** 2) ** 0.5
            if not 0.035 <= distance <= 0.210 or delta_x > 0.125:
                continue
            # 地图连线为横线或斜线；不同排的同列节点不直接相连。
            if delta_y > 0.025 and delta_x < 0.025:
                continue
            if has_intermediate_node(first, second):
                continue
            if has_intermediate_special_feature(first, second):
                continue
            brightness_ratio = line_brightness_ratio(first, second)
            if brightness_ratio < line_threshold:
                continue
            connection = {
                "from": first["id"],
                "to": second["id"],
                "brightness_ratio": brightness_ratio,
            }
            connections.append(connection)
            adjacency[first["id"]].append(second["id"])

    task.log_info(f"小地图识别到{len(nodes)}个节点、{len(connections)}条亮线连接")
    for node in nodes:
        task.log_info(
            f"小地图节点{node['id']}: 类型={node['type']}，"
            f"第{node['column'] + 1}列第{node['row']}个，"
            f"位置=({node['x']:.4f}, {node['y']:.4f})，"
            f"特征={node['feature_name']}，置信度={node['confidence']:.4f}，"
            f"特殊标志={[item['feature_name'] for item in node['special_features']]}，"
            f"特殊优先级={node['special_priority']}"
        )
    for connection in connections:
        task.log_info(
            f"小地图连接: 节点{connection['from']} -> 节点{connection['to']}，"
            f"亮线覆盖率={connection['brightness_ratio']:.2%}"
        )
    task.log_info(f"小地图有向邻接关系: {adjacency}")
    return {
        "nodes": nodes,
        "connections": connections,
        "adjacency": adjacency,
    }


def find_best_map_route(map_info, target_node_type):
    """寻找目标类型节点最多的有向路线，并返回下一列应选择的节点。"""
    nodes = map_info.get("nodes", [])
    adjacency = map_info.get("adjacency", {})
    node_by_id = {node["id"]: node for node in nodes}
    current_node = next(
        (node for node in nodes if node["type"] == "当前位置"),
        None,
    )
    if current_node is None:
        return {
            "target_type": target_node_type,
            "target_count": 0,
            "special_priority_score": 0,
            "route": [],
            "next_node_id": None,
            "next_row": None,
        }

    route_cache = {}

    def best_route_from(node_id):
        if node_id in route_cache:
            return route_cache[node_id]
        node = node_by_id[node_id]
        is_target = node["type"] == target_node_type
        own_score = int(is_target)
        own_special_score = node.get("special_priority", 0) if is_target else 0
        next_node_ids = adjacency.get(node_id, [])
        if not next_node_ids:
            result = (own_score, own_special_score, [node_id])
            route_cache[node_id] = result
            return result

        candidates = []
        for next_node_id in next_node_ids:
            child_score, child_special_score, child_route = best_route_from(
                next_node_id
            )
            candidates.append((
                own_score + child_score,
                own_special_score + child_special_score,
                node_by_id[next_node_id]["row"],
                [node_id, *child_route],
            ))
        # 先比较目标节点数量，再比较目标节点携带的特殊优先级；仍相同时
        # 选择下一节点更靠上的路线。
        best_score, best_special_score, _, best_route = min(
            candidates,
            key=lambda item: (-item[0], -item[1], item[2]),
        )
        result = (best_score, best_special_score, best_route)
        route_cache[node_id] = result
        return result

    target_count, special_priority_score, route = best_route_from(
        current_node["id"]
    )
    next_node = node_by_id[route[1]] if len(route) > 1 else None
    return {
        "target_type": target_node_type,
        "target_count": target_count,
        "special_priority_score": special_priority_score,
        "route": route,
        "next_node_id": next_node["id"] if next_node else None,
        "next_row": next_node["row"] if next_node else None,
    }


def find_best_map_route_by_priority(map_info, node_type_priority):
    """按节点类型加权计算最优路线，并返回下一列应选择的节点。"""
    nodes = map_info.get("nodes", [])
    adjacency = map_info.get("adjacency", {})
    node_by_id = {node["id"]: node for node in nodes}
    current_node = next(
        (node for node in nodes if node["type"] == "当前位置"),
        None,
    )
    if current_node is None:
        return None

    route_cache = {}
    priority_weights = {
        node_type: len(node_type_priority) - index
        for index, node_type in enumerate(node_type_priority)
    }
    highest_priority_weight = max(priority_weights.values(), default=1)
    shop_bonus = highest_priority_weight * 2

    def best_route_from(node_id):
        if node_id in route_cache:
            return route_cache[node_id]
        node = node_by_id[node_id]
        own_counts = tuple(
            int(node["type"] == node_type)
            for node_type in node_type_priority
        )
        own_shop_count = int(any(
            item["feature_name"] == "shop_in_map"
            for item in node.get("special_features", [])
        ))
        own_special_score = sum(
            item["priority"]
            for item in node.get("special_features", [])
            if item["feature_name"] != "shop_in_map"
        )
        own_weighted_score = (
            priority_weights.get(node["type"], 0)
            + own_shop_count * shop_bonus
            + own_special_score
        )
        next_node_ids = adjacency.get(node_id, [])
        if not next_node_ids:
            result = (
                own_weighted_score,
                own_shop_count,
                own_counts,
                own_special_score,
                [node_id],
            )
            route_cache[node_id] = result
            return result

        candidates = []
        for next_node_id in next_node_ids:
            (
                child_weighted_score,
                child_shop_count,
                child_counts,
                child_special_score,
                child_route,
            ) = best_route_from(next_node_id)
            total_counts = tuple(
                own + child
                for own, child in zip(own_counts, child_counts)
            )
            candidates.append((
                own_weighted_score + child_weighted_score,
                own_shop_count + child_shop_count,
                total_counts,
                own_special_score + child_special_score,
                node_by_id[next_node_id]["row"],
                [node_id, *child_route],
            ))
        (
            best_weighted_score,
            best_shop_count,
            best_counts,
            best_special_score,
            _,
            best_route,
        ) = min(
            candidates,
            key=lambda item: (
                -item[0],
                -item[1],
                tuple(-count for count in item[2]),
                -item[3],
                item[4],
            ),
        )
        result = (
            best_weighted_score,
            best_shop_count,
            best_counts,
            best_special_score,
            best_route,
        )
        route_cache[node_id] = result
        return result

    (
        weighted_score,
        shop_count,
        type_counts,
        special_priority_score,
        route,
    ) = best_route_from(current_node["id"])
    next_node = node_by_id[route[1]] if len(route) > 1 else None
    return {
        "priority": list(node_type_priority),
        "priority_weights": priority_weights,
        "shop_bonus": shop_bonus,
        "weighted_score": weighted_score,
        "shop_count": shop_count,
        "type_counts": dict(zip(node_type_priority, type_counts)),
        "special_priority_score": special_priority_score,
        "route": route,
        "next_node_id": next_node["id"] if next_node else None,
        "next_row": next_node["row"] if next_node else None,
        "next_node_type": next_node["type"] if next_node else None,
        "next_special_features": [
            item["feature_name"]
            for item in next_node.get("special_features", [])
        ] if next_node else [],
    }


def _mark_selected_card_by_gold_border(
    task: TriggerTask,
    cards,
    page="",
    threshold=0.20,
):
    """计算卡牌的金黄色边框得分，并在卡牌信息中写入选中状态。"""
    for card in cards:
        card["selected"] = False
        card["gold_border_score"] = 0.0
        card["gold_border_edges"] = {}
    if not cards or task.frame is None:
        return

    frame = task.frame[:, :, :3]
    frame_height, frame_width = frame.shape[:2]
    band_x = max(2, round(frame_width * 0.004))
    band_y = max(2, round(frame_height * 0.006))

    def gold_ratio(left, top, right, bottom):
        left = max(0, min(frame_width, round(left)))
        right = max(0, min(frame_width, round(right)))
        top = max(0, min(frame_height, round(top)))
        bottom = max(0, min(frame_height, round(bottom)))
        if right <= left or bottom <= top:
            return 0.0
        hsv = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2HSV)
        gold_mask = cv2.inRange(
            hsv,
            np.array((8, 100, 160), dtype=np.uint8),
            np.array((38, 255, 255), dtype=np.uint8),
        )
        return float(cv2.countNonZero(gold_mask)) / gold_mask.size

    scored_cards = []
    for card in cards:
        feature_box = card["feature_box"]
        center_x = feature_box.x + feature_box.width / 2
        center_y = feature_box.y + feature_box.height / 2
        card_left = center_x - frame_width * 0.047
        card_right = center_x + frame_width * 0.103
        card_top = center_y - frame_height * 0.061
        card_bottom = center_y + frame_height * 0.330

        edge_scores = {
            "上": gold_ratio(
                card_left, card_top - band_y, card_right, card_top + band_y
            ),
            "下": gold_ratio(
                card_left, card_bottom - band_y, card_right, card_bottom + band_y
            ),
            "左": gold_ratio(
                card_left - band_x, card_top, card_left + band_x, card_bottom
            ),
            "右": gold_ratio(
                card_right - band_x, card_top, card_right + band_x, card_bottom
            ),
        }
        visible_edge_scores = [
            edge_scores["左"],
            edge_scores["右"],
        ]
        score = sum(visible_edge_scores) / len(visible_edge_scores)
        strong_edge_count = sum(value >= 0.08 for value in visible_edge_scores)
        card["gold_border_score"] = score
        card["gold_border_edges"] = edge_scores
        scored_cards.append((score, strong_edge_count, card))

    prefix = f"{page}: " if page else ""
    for score, strong_edge_count, card in scored_cards:
        if (
            score >= threshold
            and strong_edge_count == 2
            and card["gold_border_edges"]["上"] >= 0.08
        ):
            card["selected"] = True

    for card in cards:
        edge_scores = card["gold_border_edges"]
        task.log_info(
            f"{prefix}卡牌「{card['name']}」是否选中={card['selected']}，"
            f"金色边框得分={card['gold_border_score']:.4f}，"
            f"上={edge_scores['上']:.4f}，下={edge_scores['下']:.4f}，"
            f"左={edge_scores['左']:.4f}，右={edge_scores['右']:.4f}"
        )

    if not any(card["selected"] for card in cards):
        task.log_info(f"{prefix}未检测到选中卡牌的金色边框")


def find_text(task: TriggerTask, pattern):
    """按正则在所有识别文本中查找第一个匹配的 box。"""
    return next((b for b in task.all_texts if re.search(pattern, b.name)), None)


def _clean_match(name, target):
    """去除OCR文本中的非中文/字母/数字符号后比较是否等于 target。"""
    cleaned = re.sub(r'[^\u4e00-\u9fff\w]', '', name)
    return cleaned == target


def _sort_ocr_boxes_reading_order(boxes):
    """按阅读顺序（纵向重叠>=50%归为同一行，行内从左到右，行间从上到下）排序OCR框。"""
    if len(boxes) <= 1:
        return list(boxes)
    ordered_y = sorted(boxes, key=lambda b: (b.y + b.height / 2, b.x))
    rows = []
    for box in ordered_y:
        top = box.y
        bottom = box.y + box.height
        height = max(1, box.height)
        placed = False
        for row in rows:
            row_top = sum(b.y for b in row) / len(row)
            row_bottom = sum(b.y + b.height for b in row) / len(row)
            row_height = max(1.0, row_bottom - row_top)
            overlap = min(bottom, row_bottom) - max(top, row_top)
            if overlap >= 0.5 * min(height, row_height):
                row.append(box)
                placed = True
                break
        if not placed:
            rows.append([box])
    rows.sort(key=lambda row: sum(b.y + b.height / 2 for b in row) / len(row))
    result = []
    for row in rows:
        row.sort(key=lambda b: b.x)
        result.extend(row)
    return result


def _get_region_text(task: TriggerTask, region):
    """获取指定区域内所有OCR文本，按阅读顺序排序后用"".join拼接返回。"""
    x1, y1, x2, y2 = region
    boxes = [
        b for b in task.all_texts
        if x1 <= (b.x + b.width / 2) / task.width <= x2
        and y1 <= (b.y + b.height / 2) / task.height <= y2
        and b.name.strip()
    ]
    return "".join(b.name.strip() for b in _sort_ocr_boxes_reading_order(boxes))


def _region_text_debug_info(task: TriggerTask, region):
    """返回参与区域文本拼接的OCR框信息，用于排查相对区域偏移。"""
    x1, y1, x2, y2 = region
    matched = []
    for box in task.all_texts:
        center_x = (box.x + box.width / 2) / task.width
        center_y = (box.y + box.height / 2) / task.height
        if x1 <= center_x <= x2 and y1 <= center_y <= y2 and box.name.strip():
            matched.append(
                f"「{box.name.strip()}」"
                f"(中心={center_x:.4f},{center_y:.4f},"
                f"置信度={box.confidence:.4f})"
            )
    return "，".join(matched) if matched else "无"


_CARD_TYPE_KEYWORDS = {
    "攻击", "强化", "技能", "技", "咒术", "诅咒",
    "攻", "击", "基础", "基本", "状态", "异常",
}


def _card_has_type_below(task: TriggerTask, box):
    """判断文本框下方是否有卡牌类型标签（卡牌名特征）。"""
    box_bottom_y = (box.y + box.height) / task.height
    box_cx = (box.x + box.width / 2) / task.width
    for b in task.all_texts:
        cx = (b.x + b.width / 2) / task.width
        cy = (b.y + b.height / 2) / task.height
        dy = cy - box_bottom_y
        dx = abs(cx - box_cx)
        if -0.005 <= dy <= 0.040 and dx <= 0.045 and len(b.name) <= 4:
            for kw in _CARD_TYPE_KEYWORDS:
                if kw in b.name:
                    return True
    return False


def region_white_ratio(task: TriggerTask, region):
    """计算指定区域内白色像素占比。"""
    if task.frame is None:
        return 1.0
    region_box = task.box_of_screen(*region)
    pixels = task.frame[
        region_box.y:region_box.y + region_box.height,
        region_box.x:region_box.x + region_box.width,
        :3,
    ]
    if pixels.size == 0:
        return 1.0
    channel_min = pixels.min(axis=2)
    channel_max = pixels.max(axis=2)
    white_mask = (channel_min >= 240) & ((channel_max - channel_min) <= 15)
    return float(np.count_nonzero(white_mask)) / white_mask.size


def _point_is_white(task: TriggerTask, x, y, page):
    """判断指定点是否为选牌页面滚动条使用的白色。"""
    pixel_x = min(task.width - 1, max(0, round(x * task.width)))
    pixel_y = min(task.height - 1, max(0, round(y * task.height)))
    blue, green, red = (
        int(value) for value in task.frame[pixel_y, pixel_x, :3]
    )
    is_white = min(blue, green, red) >= 240 and (
        max(blue, green, red) - min(blue, green, red)
    ) <= 15
    task.log_info(
        f"{page}: 点({x:.3f}, {y:.3f})颜色="
        f"B{blue}/G{green}/R{red}，是否白色={is_white}"
    )
    return is_white


def _scroll_card_page(task: TriggerTask, x, y, amount, page, distance=0.25):
    """将鼠标移到选牌区域后滚动。"""
    direction = "向下" if amount < 0 else "向上"
    if task.is_adb():
        to_y = max(0.05, y - distance) if amount < 0 else min(0.95, y + distance)
        task.log_info(
            f"{page}: ADB从({x:.3f}, {y:.3f})滑动到({x:.3f}, {to_y:.3f})，"
            f"{direction}浏览卡牌"
        )
        task.swipe_relative(x, y, x, to_y, duration=1, settle_time=1)
        task.sleep(1)
    else:
        task.log_info(f"{page}: 在({x:.3f}, {y:.3f}){direction}滚动")
        task.move_relative(x, y)
        task.sleep(0.05)
        task.scroll_relative(x, y, amount)
        task.sleep(0.5)


def _normalize_flash_priority_list(flash_priority) -> list[str]:
    """标准化闪光优先级配置列表，去除空白字符并过滤空项。"""
    normalized = []
    for keyword in flash_priority or []:
        if not isinstance(keyword, str):
            continue
        cleaned = re.sub(r"\s+", "", keyword)
        if cleaned:
            normalized.append(cleaned)
    return normalized


def _flash_entries_for_card(card_name: str, flash_priority) -> list[str]:
    """返回闪光优先级中对应指定卡牌名称的条目列表。"""
    norm_name = _normalize_match_text(card_name)
    if not norm_name:
        return []
    matched = []
    for entry in _normalize_flash_priority_list(flash_priority):
        norm_entry = _normalize_match_text(entry)
        if not norm_entry:
            continue
        if norm_entry.startswith(norm_name) or is_subsequence(norm_name, norm_entry):
            matched.append(entry)
    return matched


def _card_has_unfulfilled_flash_quota(task: TriggerTask, card_name: str, flash_priority) -> bool:
    """判断多条目闪光卡牌是否仍有未满足的配额（单条目卡牌始终返回 False）。"""
    entries = _flash_entries_for_card(card_name, flash_priority)
    if len(entries) < 2:
        return False
    ns = getattr(task, "node_status", None)
    picked_counts = (ns.get("flash_picked_counts", {}) if isinstance(ns, dict) else {}) or {}
    quota_map: dict[str, int] = {}
    for entry in entries:
        quota_map[entry] = quota_map.get(entry, 0) + 1
    return any(picked_counts.get(entry, 0) < quota for entry, quota in quota_map.items())


def _is_flash_entry_available_for_card(
    task: TriggerTask, card_name: str, entry: str, flash_priority
) -> bool:
    """判断指定闪光条目对当前卡牌是否可选；仅当该卡配置了 >=2 条目时启用配额限制。"""
    entries = _flash_entries_for_card(card_name, flash_priority)
    if len(entries) < 2:
        return True
    cleaned_entry = re.sub(r"\s+", "", entry) if isinstance(entry, str) else ""
    total_quota = sum(1 for item in entries if item == cleaned_entry)
    if total_quota <= 0:
        return True
    ns = getattr(task, "node_status", None)
    picked_counts = (ns.get("flash_picked_counts", {}) if isinstance(ns, dict) else {}) or {}
    return picked_counts.get(cleaned_entry, 0) < total_quota


def _record_flash_picked(task: TriggerTask, card_name: str, entry: str, flash_priority) -> bool:
    """确认点击闪光卡牌后记录配额计数（仅多条目卡牌计数并持久化）。"""
    entries = _flash_entries_for_card(card_name, flash_priority)
    if len(entries) < 2:
        return False
    cleaned_entry = re.sub(r"\s+", "", entry) if isinstance(entry, str) else ""
    if not cleaned_entry:
        return False
    ns = getattr(task, "node_status", None)
    if not isinstance(ns, dict):
        return False
    counts = ns.setdefault("flash_picked_counts", {})
    counts[cleaned_entry] = counts.get(cleaned_entry, 0) + 1
    _save_chaos_run_state(task)
    return True


def _calibrate_flash_counts_from_deck(task: TriggerTask, cards: list[dict], flash_priority) -> bool:
    """利用牌库识别结果校准多条目卡牌的闪光已命中计数（兼容局内启动）。"""
    normalized_priority = _normalize_flash_priority_list(flash_priority)
    if not normalized_priority or not cards:
        return False
    ns = getattr(task, "node_status", None)
    if not isinstance(ns, dict):
        return False
    deck_counts: dict[str, int] = {}
    for card in cards:
        card_name = card.get("name", "")
        if len(_flash_entries_for_card(card_name, normalized_priority)) < 2:
            continue
        combined_text = f"{card_name}：:{card.get('description', '')}"
        matched_entry = next(
            (entry for entry in normalized_priority if is_subsequence(entry, combined_text)),
            None,
        )
        if matched_entry:
            deck_counts[matched_entry] = deck_counts.get(matched_entry, 0) + 1
    if not deck_counts:
        return False
    counts = ns.setdefault("flash_picked_counts", {})
    updated = False
    for entry, deck_count in deck_counts.items():
        prev = counts.get(entry, 0)
        if deck_count > prev:
            counts[entry] = deck_count
            updated = True
    if updated:
        _save_chaos_run_state(task)
        task.log_info(f"牌库校准闪光配额计数: {counts}")
    return updated


def select_card(task: TriggerTask, card_names, count=1, action=""):
    """使用卡组特征识别选择卡牌，支持滚动查找、非目标基础牌兜底和兜底选择。"""
    selected = 0
    max_scrolls = 20
    page = f"select_card-{action}" if action else "select_card"
    is_shop_remove = (
        action == "移除"
        and bool(getattr(task, "_shop_remove_pending", False))
    )
    if action == "移除":
        task._shop_remove_pending = False
    prefer_target_member_row = (
        action == "移除"
        and _get_config_value(task, "刷空档", False) is True
    )
    base_card_type = _get_game_text(task, "基础")
    target_member_box = task.box_of_screen(0.079, 0.092, 0.209, 0.675)
    flash_priority = (
        _get_card_list(task, "闪光优先级")
        if action in ("闪光", "灵光")
        else []
    )

    def record_pending_removal():
        if action == "移除":
            task._pending_removed_card_count = (
                getattr(task, "_pending_removed_card_count", 0) + 1
            )

    def filter_flash_priority_cards(cards):
        """闪光时排除已命中闪光优先级的卡牌，避免重复选择。"""
        if not flash_priority:
            return cards

        filtered_cards = []
        for card in cards:
            matched_keyword = next(
                (
                    keyword.strip()
                    for keyword in flash_priority
                    if isinstance(keyword, str)
                    and keyword.strip()
                    and _card_matches_flash_priority_entry(
                        card.get("name", ""),
                        card.get("description", ""),
                        keyword,
                        card_names=card_names,
                    )
                ),
                None,
            )
            if matched_keyword:
                task.log_info(
                    f"{page}: 卡牌「{card['name']}」的名称和描述命中"
                    f"闪光优先级「{matched_keyword}」，排除该卡牌"
                )
                meditation_state = _member_deck_state(task).get("冥想", {})
                if isinstance(meditation_state, dict):
                    has_remaining_quota = _card_has_unfulfilled_flash_quota(
                        task, card.get('name', ''), flash_priority
                    )
                    for configured_name in _matching_meditation_card_names(task, [card]):
                        if meditation_state.get(configured_name) is True:
                            if has_remaining_quota:
                                task.log_info(
                                    f"{page}: 冥想卡牌「{configured_name}」仍有未完成的闪光优先级配额，暂不关闭冥想"
                                )
                            else:
                                meditation_state[configured_name] = False
                                task.log_info(
                                    f"{page}: 冥想卡牌「{configured_name}」已符合闪光优先级，状态更新为无需冥想"
                                )
                continue
            filtered_cards.append(card)
        return filtered_cards

    def refresh_cards():
        task.all_texts = _simplify_texts(task.ocr())
        cards = recognize_cards_in_deck(task, page=page)
        _calibrate_flash_counts_from_deck(task, cards, flash_priority)
        filtered = filter_flash_priority_cards(cards)
        if action in ("灵光", "闪光") and filtered:
            _mark_target_cards_in_deck(task, filtered, page=page)
        return filtered

    def click_cards(cards, predicate, reason):
        nonlocal selected
        clicked = False
        for card in cards:
            if selected >= count:
                break
            if card["selected"] or not predicate(card):
                continue
            task.log_info(f"{page}: {reason}「{card['name']}」")
            _move_and_click(task, card["x"], card["y"])
            task.sleep(0.3)
            card["selected"] = True
            selected += 1
            record_pending_removal()
            clicked = True
        return clicked

    def click_priority_cards(cards, only_target=False):
        nonlocal selected
        clicked = False
        for target in card_names:
            if selected >= count:
                break
            target = target.strip() if isinstance(target, str) else ""
            if not target:
                continue
            for card in cards:
                if selected >= count:
                    break
                if card["selected"]:
                    continue
                if only_target and not card.get("has_target"):
                    continue
                card_name = card["name"].strip()
                if not _card_name_matches_config(target, card_name):
                    continue
                reason_prefix = "优先命中图钉(target)与优先级" if only_target else "命中优先级"
                task.log_info(
                    f"{page}: {reason_prefix}「{target}」，点击目标卡牌「{card['name']}」"
                )
                _move_and_click(task, card["x"], card["y"])
                task.sleep(0.3)
                card["selected"] = True
                selected += 1
                record_pending_removal()
                clicked = True
        return clicked

    def find_target_member_y():
        """在当前选卡页面识别目标主战员头像中心 Y 坐标（未识别返回 None）。"""
        if not _has_valid_target_member_feature(task, "target_member_in_select_card"):
            return None
        target_member = task.find_one(
            feature_name="target_member_in_select_card",
            box=target_member_box,
            threshold=0.6,
        )
        if not target_member:
            return None
        return (target_member.y + target_member.height / 2) / task.height

    def is_non_target_member_card(card, target_y):
        """判断卡牌是否不在目标主战员所在行。"""
        if target_y is None:
            return True
        return abs(card["y"] - target_y) > 0.25

    def click_target_member_row_cards(cards):
        """刷空档时优先移除目标主战员同一排的卡牌。"""
        if not prefer_target_member_row or selected >= count:
            return False
        target_y = find_target_member_y()
        if target_y is None:
            return False
        task.log_info(f"{page}: 刷空档找到目标主战员，中心Y={target_y:.4f}")
        return click_cards(
            cards,
            lambda card: abs(card["y"] - target_y) <= 0.25,
            "刷空档优先移除目标主战员同排卡牌，点击",
        )

    def sync_visible_selected(cards):
        nonlocal selected
        if selected == 0:
            pre_selected = min(count, sum(card["selected"] for card in cards))
            if pre_selected > 0:
                selected = pre_selected
                task.log_info(
                    f"{page}: 检测到画面已有{selected}/{count}张已选中卡牌，纳入已选计数"
                )

    def find_action_button():
        if not action:
            return None
        action_text = _get_game_text(task, action)
        return next(
            (
                box for box in task.all_texts
                if 0.495 <= (box.x + box.width / 2) / task.width <= 0.997
                and 0.878 <= (box.y + box.height / 2) / task.height <= 1.001
                and action_text in box.name
            ),
            None,
        )

    cards = refresh_cards()
    if not cards:
        if find_action_button():
            task.log_info(
                f"{page}: 首次识别卡牌漏识别，但仍存在「{action}」按钮，"
                "继续执行选卡流程"
            )
        else:
            task.log_info(f"{page}: 未识别到任何卡牌或操作按钮，终止选卡")
            return False
    sync_visible_selected(cards)
    scrollbar_white_ratio = region_white_ratio(
        task, (0.976, 0.119, 0.988, 0.858)
    )
    single_page = scrollbar_white_ratio < 0.01
    task.log_info(
        f"{page}: 滚动条区域白色像素占比={scrollbar_white_ratio:.2%}，"
        f"是否仅一页卡牌={single_page}"
    )

    down_scrolls = 0
    while True:
        click_target_member_row_cards(cards)
        if selected >= count:
            task.log_info(f"{page}: 已选中{selected}/{count}张卡牌")
            return True
        if action in ("灵光", "闪光"):
            click_priority_cards(cards, only_target=True)
            if selected >= count:
                task.log_info(f"{page}: 已选中{selected}/{count}张卡牌")
                return True
        click_priority_cards(cards)
        if selected >= count:
            task.log_info(f"{page}: 已选中{selected}/{count}张卡牌")
            return True

        if single_page:
            task.log_info(f"{page}: 当前仅一页卡牌，不执行向下滚动")
            break

        if _point_is_white(task, 0.982, 0.846, page):
            task.log_info(f"{page}: 检测到已到达卡牌底部")
            break

        if down_scrolls >= max_scrolls:
            task.log_info(f"{page}: 向下滚动已达到{max_scrolls}次限制")
            break

        _scroll_card_page(task, 0.251, 0.735, -3, page)
        down_scrolls += 1
        cards = refresh_cards()
        if not cards:
            if find_action_button():
                task.log_info(
                    f"{page}: 向下滚动后卡牌漏识别，但仍存在「{action}」按钮，"
                    "继续向下滚动"
                )
                continue
            task.log_info(f"{page}: 向下滚动后未识别到卡牌或操作按钮，终止选卡")
            return False
        sync_visible_selected(cards)

    if action == "移除" and selected < count:
        bottom_to_top_cards = sorted(
            cards,
            key=lambda card: (card["y"], card["x"]),
            reverse=True,
        )
        click_cards(
            bottom_to_top_cards,
            lambda card: card["feature_name"] in {
                "hex_in_deck",
                "hex_in_deck_tw",
            },
            "底部页面优先移除咒术卡牌，点击",
        )
        if selected >= count:
            return True

    if is_shop_remove and selected < count:
        if isinstance(getattr(task, "node_status", None), dict):
            task.node_status["remove_list_exhausted"] = True
            _save_chaos_run_state(task)
        task.log_info(
            f"{page}: 商店删卡未命中更多「移除卡牌列表」卡牌，标记 remove_list_exhausted=True 并跳过"
        )
    elif action == "移除" and not is_shop_remove and selected < count:
        can_remove_other_base = (
            task.name != "自动卡厄思模式"
            or _has_valid_target_member_feature(task, "target_member_in_select_card")
        )
        if can_remove_other_base:
            target_y = find_target_member_y()
            bottom_to_top_cards = sorted(
                cards,
                key=lambda card: (card["y"], card["x"]),
                reverse=True,
            )
            click_cards(
                bottom_to_top_cards,
                lambda card: base_card_type in card["type"]
                and is_non_target_member_card(card, target_y),
                "底部页面兜底移除其他主战员基础牌，点击",
            )
            if selected >= count:
                return True

            up_scrolls = 0
            while not single_page:
                if _point_is_white(task, 0.982, 0.128, page):
                    task.log_info(f"{page}: 检测到已到达卡牌顶部")
                    break

                if up_scrolls >= max_scrolls:
                    task.log_info(f"{page}: 向上滚动已达到{max_scrolls}次限制")
                    break

                _scroll_card_page(task, 0.252, 0.179, 3, page)
                up_scrolls += 1
                cards = refresh_cards()
                if not cards:
                    if find_action_button():
                        task.log_info(
                            f"{page}: 向上滚动后卡牌漏识别，但仍存在「{action}」按钮，"
                            "继续向上滚动"
                        )
                        continue
                    task.log_info(f"{page}: 向上滚动后未识别到卡牌或操作按钮，终止选卡")
                    return False
                click_target_member_row_cards(cards)
                if selected >= count:
                    task.log_info(f"{page}: 已选中{selected}/{count}张卡牌")
                    return True
                target_y = find_target_member_y()
                bottom_to_top_cards = sorted(
                    cards,
                    key=lambda card: (card["y"], card["x"]),
                    reverse=True,
                )
                click_cards(
                    bottom_to_top_cards,
                    lambda card: base_card_type in card["type"]
                    and is_non_target_member_card(card, target_y),
                    "向上翻页兜底移除其他主战员基础牌，点击",
                )
                if selected >= count:
                    return True
        else:
            task.log_info(
                f"{page}: 尚未获取目标主战员头像特征，跳过其他主战员基础牌兜底以防误删"
            )

    task.all_texts = _simplify_texts(task.ocr())
    action_box = task.box_of_screen(0.424, 0.882, 1.000, 0.999)
    for button_name in ("跳过", "取消"):
        button = next(
            (
                box for box in task.all_texts
                if action_box.x <= box.x + box.width / 2 <= action_box.x + action_box.width
                and action_box.y <= box.y + box.height / 2 <= action_box.y + action_box.height
                and button_name in box.name
            ),
            None,
        )
        if button:
            task.log_info(f"{page}: 未找到足够卡牌，点击「{button_name}」")
            task.click_box(button)
            if action == "移除":
                task._pending_removed_card_count = 0
            elif action in ("灵光", "闪光"):
                meditation_state = _member_deck_state(task).get("冥想", {})
                if isinstance(meditation_state, dict):
                    for configured_name in list(meditation_state.keys()):
                        if meditation_state[configured_name] is True:
                            meditation_state[configured_name] = False
                            task.log_info(
                                f"{page}: 未找到可{action}卡牌而取消，重置冥想卡牌「{configured_name}」为无需冥想"
                            )
            return True

    cards = recognize_cards_in_deck(task, page=f"{page}-兜底")
    cards = filter_flash_priority_cards(cards)
    target_y = find_target_member_y() if action == "移除" else None
    fallback_cards = sorted(
        cards,
        key=lambda card: (
            0 if is_non_target_member_card(card, target_y) else 1,
            -card["y"],
            -card["x"],
        ),
    )
    click_cards(fallback_cards, lambda card: True, "兜底补选卡牌，点击")
    task.log_info(f"{page}: 兜底处理完成，已选中{selected}/{count}张卡牌")
    return True


def calculate_dominant_hue(task: TriggerTask, region):
    """计算区域的主导色相，返回色相值(0-179)，无有效色相返回-1。"""
    box = task.box_of_screen(*region)
    frame = task.frame[box.y:box.y + box.height, box.x:box.x + box.width, :3]
    hue, sat, val = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2HSV))

    valid_hue = hue[(sat > 30) & (val > 30)]
    if len(valid_hue) == 0:
        return -1

    hist = cv2.calcHist([valid_hue.astype(np.float32)], [0], None, [180], [0, 180])
    return int(np.argmax(hist))


def is_button_active(task: TriggerTask, button_box):
    """判断按钮是否处于可点击状态（激活状态）。

    参数:
        task: TriggerTask实例
        button_box: 按钮文本的Box对象（像素坐标）

    返回:
        bool: True表示按钮可点击（激活），False表示不可点击（未激活/灰色）
    """
    # 计算左侧检测区域（按钮图标/背景区域）
    # 根据用户提供的例子推算比例：
    # 按钮box: (0.898, 0.908, 0.941, 0.950) w=0.043, h=0.042
    # 左侧区域: (0.866, 0.912, 0.895, 0.947) w=0.029, h=0.035
    # 左侧区域宽度 = 按钮宽度 * 0.67，x = 按钮x - 左侧区域宽度 * 1.1
    # 左侧区域高度 = 按钮高度 * 0.83，y = 按钮y + 按钮高度 * 0.1

    left_width = int(button_box.width * 0.67)
    left_height = int(button_box.height * 0.83)
    left_x = button_box.x - int(left_width * 1.1)
    left_y = button_box.y + int(button_box.height * 0.1)

    # 确保区域在屏幕内
    if left_x < 0:
        left_x = 0
    if left_y < 0:
        left_y = 0
    if left_x + left_width > task.width:
        left_width = task.width - left_x
    if left_y + left_height > task.height:
        left_height = task.height - left_y

    if left_width <= 0 or left_height <= 0:
        task.log_info(f"按钮左侧区域无效: ({left_x}, {left_y}, {left_width}, {left_height})")
        return False

    # 提取区域图像
    region_img = task.frame[left_y:left_y + left_height, left_x:left_x + left_width, :3]
    if region_img.size == 0:
        task.log_info("按钮左侧区域图像为空")
        return False

    # 计算平均BGR颜色
    avg_color = cv2.mean(region_img)[:3]  # B, G, R 平均值
    avg_b, avg_g, avg_r = avg_color

    # 判断是否接近禁用灰色 (195,195,195)
    # 容错范围：每个通道在190-200之间，且三个通道值接近
    # target_gray = 195
    tolerance = 5  # 允许±5的误差

    # 计算范围边界
    lower_bound = 120 #target_gray - tolerance  # 190
    upper_bound = 200 #target_gray + tolerance  # 200

    # 检查每个通道是否在目标范围内
    in_range = (
        lower_bound <= avg_b <= upper_bound and
        lower_bound <= avg_g <= upper_bound and
        lower_bound <= avg_r <= upper_bound
    )

    # 检查三个通道是否接近（最大差异小）
    max_diff = max(abs(avg_b - avg_g), abs(avg_g - avg_r), abs(avg_r - avg_b))
    is_close = max_diff < tolerance

    # 如果是接近(195,195,195)的灰色，按钮不可点击
    is_disabled_gray = in_range and is_close

    task.log_info(f"按钮左侧区域颜色: B={avg_b:.1f}, G={avg_g:.1f}, R={avg_r:.1f}, "
                  f"是否禁用灰色={is_disabled_gray} (范围{lower_bound}-{upper_bound}, 最大差异={max_diff:.1f})")

    # 如果是禁用灰色，按钮不可点击；否则可点击
    return not is_disabled_gray


# def group_dialog_columns(task: TriggerTask, region, max_width_ratio=0.25, align_tolerance=0.04):
#     """把区域内文本框按左边缘聚成对话框列。"""
#     x1, y1, x2, y2 = region
#     boxes = [
#         box for box in task.all_texts
#         if x1 <= (box.x + box.width / 2) / task.width <= x2
#         and y1 <= (box.y + box.height / 2) / task.height <= y2
#         and box.width / task.width <= max_width_ratio
#         and len(box.name) > 2
#     ]
#     columns = []
#     for box in sorted(boxes, key=lambda item: item.x):
#         left = box.x / task.width
#         center_x = (box.x + box.width / 2) / task.width
#         if columns and left - columns[-1]["left"] <= align_tolerance:
#             columns[-1]["centers"].append(center_x)
#             columns[-1]["texts"].append(box.name)
#         else:
#             columns.append({"left": left, "centers": [center_x], "texts": [box.name]})
#     return [
#         {"x": sum(column["centers"]) / len(column["centers"]), "texts": column["texts"]}
#         for column in columns
#     ]


# ------------------------- 帧卡住检测 -------------------------

def is_frame_stuck(task: TriggerTask, stuck_threshold_seconds=30, change_threshold=0.08):
    """
    基于像素变化检测画面是否卡住。
    在 task 上缓存 _prev_frame_gray 和 _last_change_time。
    连续 stuck_threshold_seconds 秒变化比例低于 change_threshold 返回 True。
    stuck_threshold_seconds: 判定卡住的连续秒数阈值，默认30秒
    change_threshold: 两帧之间变化像素比例阈值，默认0.08（8%）
    """
    if not hasattr(task, '_last_change_time'):
        task._last_change_time = time.time()
        task._prev_frame_gray = None

    frame = task.frame
    if frame is None:
        return False

    # 缩放灰度图以减少计算量
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (w // 4, h // 4))
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    if task._prev_frame_gray is not None and gray.shape == task._prev_frame_gray.shape:
        diff = cv2.absdiff(gray, task._prev_frame_gray)
        _, thresh = cv2.threshold(diff, 30, 255, cv2.THRESH_BINARY)
        change_ratio = cv2.countNonZero(thresh) / (gray.shape[0] * gray.shape[1])

        if change_ratio >= change_threshold:
            task._last_change_time = time.time()

    task._prev_frame_gray = gray

    return time.time() - task._last_change_time >= stuck_threshold_seconds


def handle_stuck_log(task: TriggerTask):
    """画面卡住超过10秒时依次处理关闭页、特殊怪物、卡牌或未知页面。"""
    if not is_frame_stuck(task, stuck_threshold_seconds=10):
        return False

    stuck_seconds = int(time.time() - task._last_change_time)
    close_page = task.find_one(
        feature_name="close_page",
        box=task.box_of_screen(0.921, 0.003, 0.998, 0.100),
    )
    if close_page:
        task.log_info(
            f"画面卡住已持续{stuck_seconds}秒，检测到close_page特征，点击关闭页面"
        )
        task.click_box(close_page)
        task.sleep(1)
        return True

    from utils_sortie import handle_secret_enemy
    handle_secret_enemy(task)
    active_confirm = _find_active_confirm_box(task)
    if active_confirm:
        task.log_info("画面卡住兜底: 检测到确认按钮已激活，优先点击确认避免反选取消已选卡牌")
        task.click_box(active_confirm)
        task.sleep(1)
        return True
    cards = recognize_cards(task, page="画面卡住兜底")
    if cards:
        chosen_card = random.choice(cards)
        task.log_info(
            f"画面卡住兜底: 随机点击卡牌「{chosen_card['name']}」"
        )
        _move_and_click(task, chosen_card["x"], chosen_card["y"])
    else:
        handle_unknown_page(task)
    # 普通随机点屏幕兜底暂时停用。
    # click_x = random.uniform(0.059, 0.985)
    # click_y = random.uniform(0.129, 0.981)
    # _move_and_click(task, click_x, click_y)
    task.log_info(f"画面卡住，已持续{stuck_seconds}秒")
    return False


# ------------------------- 页面处理函数（通用） -------------------------
# 约定: 每个函数处理一种页面, 处理成功返回 True, 未命中返回 False。

def handle_auto_stop(task: TriggerTask):
    """自动停止功能: 如果配置"几轮后停止(0为不停止)"不为0，
    且 node_status 中的 total_rounds 达到配置轮数，则自动 disable 当前任务。"""
    stop_rounds = _get_config_value(task, '几轮后停止(0为不停止)', 0)
    if stop_rounds and stop_rounds != 0:
        ns = getattr(task, 'node_status', None)
        if ns and ns.get('total_rounds', 0) >= stop_rounds:
            task.log_info(f"已达到配置的停止轮数 {stop_rounds}，当前 total_rounds={ns['total_rounds']}，自动停止任务")
            task.disable()
            return True
    return False


def log_credit(task: TriggerTask):
    """记录当前信用点数量（仅记录, 不拦截后续处理）。"""
    credit = _get_current_credit(task)
    if credit > 0:
        task.info_set("当前信用点", f"{credit}")
    return False


# def handle_stage_clear(task: TriggerTask):
#     """成功通关页面: 检测(0.142,0.806)处文本是否包含'战斗结束'，成功次数+1。"""
#     box = find_box_at_point(task, 0.142, 0.806)
#     if box and "战斗结束" in box.name:
#         task.log_info("检测到成功通关页面，success_rounds + 1")
#         if hasattr(task, 'node_status'):
#             task.node_status['success_rounds'] += 1
#     return False


def log_node_status(task: TriggerTask):
    """记录当前胜率（仅记录, 不拦截后续处理）。"""
    ns = getattr(task, 'node_status', None)
    if ns:
        try:
            from src.config import version
            app_version = str(version).strip() or "dev"
        except Exception:
            app_version = "dev"
        task.info_set("版本号", app_version)
        task.info_set("游戏语言", _get_game_language(task))
        total = ns.get('total_rounds', 0)
        node_count = ns.get('node_count', 0)
        node_type = ns.get('node_type', "")
        task.info_set("所处层数，节点，类型", f"第{ns['pass_final_boss_count']+1}层，第{node_count}节点，{node_type}")
        task.info_set("是否到达关底boss", f"{ns['reach_final_boss']}")
        task.info_set("是否进入关底boss战斗", f"{ns['final_boss_battle']}")
        task.info_set("是否已逃脱", f"{ns['is_escaped']}")
        task.info_set(
            "是否已获得特定闪光",
            ns.get("get_specific_flash", False),
        )
        task.info_set(
            "获取刷存档主战员头像",
            ns.get("save_target_member", False),
        )
        task.info_set("本局已移除卡牌", ns.get("removed_card_count", 0))
        task.info_set("本局已获得中立牌", ns.get("neutral_card_count", 0))
        equipment = _equipment_state(task)
        equipment_names = [
            _current_equipment_for_slot(task, equipment, slot)[0]
            for slot in range(3)
        ]
        task.info_set(
            "装备信息",
            "，".join(
                f"{slot + 1}号位：{name or '空'}"
                for slot, name in enumerate(equipment_names)
            ),
        )
        meditation_state = _member_deck_state(task).get("冥想", {})
        if isinstance(meditation_state, dict):
            for card_name, pending in meditation_state.items():
                task.info_set(f"冥想：{card_name}", pending)
        if total > 0:
            task.info_set("当前胜率", f"{ns['success_rounds']}/{total} ({ns['success_rounds']*100//total}%)")
        else:
            task.info_set("当前胜率",f"{ns['success_rounds']}/{total} NaN")
    return False


def handle_battle_crash(task: TriggerTask):
    """战斗信息错乱 / 点击重试: 点击屏幕中央恢复。"""
    if (find_text(task, r'出现错乱')
            or find_text(task, r'点击重试')
            or find_text(task, r'通讯不稳定.*重新尝试')):
        task.log_info("战斗信息出现错乱，点击恢复")
        _move_and_click(task, 0.5, 0.5)
        return True
    return False


def handle_close_page(task: TriggerTask):
    """提示"点击屏幕事件": 点击屏幕。"""
    box = find_text(task, _get_game_text(task, '点击屏幕'))
    if box:
        task.log_info("点击屏幕事件，点击屏幕")
        task.click_box(box)
        return True
    return False


def handle_refine_equipment_credit(task: TriggerTask):
    """提炼装备信用点页面：点击“以信用点接收”。"""
    box = find_box_at_point(task, 0.598, 0.635)
    receive_text = _get_game_text(task, "以信用点接收")
    if box and receive_text in box.name:
        task.log_info(f"检测到提炼装备信用点页面，点击{receive_text}")
        task.click_box(box)
        task.sleep(0.5)
        return True
    return False


def handle_center_confirm(task: TriggerTask):
    """页面中央的"确认"按钮（限定中央弹窗区域，避免误触事件卡片文案）。"""
    confirm_region = (0.42, 0.52, 0.80, 0.76)
    box = next(
        (
            text_box
            for text_box in task.all_texts
            if _clean_match(text_box.name, "确认")
            and confirm_region[0]
            <= (text_box.x + text_box.width / 2) / task.width
            <= confirm_region[2]
            and confirm_region[1]
            <= (text_box.y + text_box.height / 2) / task.height
            <= confirm_region[3]
        ),
        None,
    )
    if box:
        task.log_info("检测到页面中央确认按钮，点击确认")
        task.click_box(box)
        task.sleep(1)
        return True
    return False


def handle_settlement(task: TriggerTask):
    """"结算"按钮。"""
    box = find_box_at_point(task, 0.941, 0.917)
    if box and _clean_match(box.name, "结算"):
        _move_and_click(task, 0.941, 0.917)
        if hasattr(task, 'node_status') and task.node_status.get('reach_final_boss', False):
            task.node_status['pass_final_boss_count'] += 1
            passed = task.node_status['pass_final_boss_count']
            task.log_info(f"检测到boss结算页面且 reach_final_boss=True，通关层数+1 (当前: {passed})")
            reset_layer_status(task)
            _save_chaos_run_state(task)
        task.sleep(1)
        return True
    return False


def handle_skip(task: TriggerTask):
    """"跳过"按钮。"""
    box = find_box_at_point(task, 0.941, 0.917)
    if box and _clean_match(box.name, "跳过"):
        task.log_info("跳过页面触发跳过事件，点击「跳过」按钮")
        task.click_box(box)
        task.sleep(1)
        return True
    return False


def handle_destiny_choice(task: TriggerTask):
    """命运选择奖励页面: 识别三张命运的名称与词条，支持拉黑命运与命运优先级。"""
    box = find_box_at_point(task, 0.499, 0.932)
    if box and _get_game_text(task, '请选择你的命运') in box.name:
        task.log_info("检测到命运选择奖励，进行相应操作")
        task.sleep(2)  # 给按钮一些加载时间
        task.all_texts = _simplify_texts(task.ocr())

        destiny_slots = [
            ((0.130, 0.480, 0.370, 0.830), (0.250, 0.630)),
            ((0.380, 0.480, 0.620, 0.830), (0.500, 0.630)),
            ((0.630, 0.480, 0.870, 0.830), (0.750, 0.630)),
        ]
        cards = []
        for idx, (region, click_pos) in enumerate(destiny_slots, 1):
            text = _get_region_text(task, region).strip()
            if text:
                cards.append({
                    "index": idx,
                    "text": text,
                    "normalized": re.sub(r"\s+", "", text),
                    "click_pos": click_pos,
                })
                task.log_info(f"命运选项{idx}: 「{text}」")

        if cards:
            priority = [
                re.sub(r"\s+", "", str(item))
                for item in _get_card_list(task, "命运优先级")
                if isinstance(item, str) and item.strip()
            ]
            blacklist = [
                re.sub(r"\s+", "", str(item))
                for item in _get_card_list(task, "拉黑命运")
                if isinstance(item, str) and item.strip()
            ]
            allowed = []
            for card in cards:
                hit_black = next(
                    (bw for bw in blacklist if is_subsequence(bw, card["normalized"])),
                    None,
                )
                if hit_black:
                    task.log_info(f"命运选项{card['index']}命中拉黑命运「{hit_black}」，排除")
                else:
                    allowed.append(card)

            if not allowed:
                task.log_info("所有命运均命中拉黑命运，点击跳过")
                skip_box = find_text(task, r'跳过')
                if skip_box:
                    task.click_box(skip_box)
                else:
                    _move_and_click(task, 0.762, 0.931)
                task.sleep(1)
                return True

            chosen = None
            for kw in priority:
                chosen = next(
                    (c for c in allowed if is_subsequence(kw, c["normalized"])),
                    None,
                )
                if chosen:
                    task.log_info(
                        f"命运选项{chosen['index']}命中命运优先级「{kw}」，选择: 「{chosen['text']}」"
                    )
                    break

            if chosen is None:
                chosen = random.choice(allowed)
                task.log_info(f"未命中命运优先级，从安全命运中随机选择命运{chosen['index']}: 「{chosen['text']}」")

            _move_and_click(task, *chosen["click_pos"])
            task.sleep(1)
            return True

        # 兜底：若三张命运区域均未识别到文本，按原逻辑在标题区域随机选择一个
        titles = [
            b for b in task.all_texts
            if 0.202 <= (b.x + b.width / 2) / task.width <= 0.800
            and 0.474 <= (b.y + b.height / 2) / task.height <= 0.600
            and len(b.name.strip()) > 1
            and b.name not in ["确认", "返回", "跳过"]
        ]
        if titles:
            chosen = random.choice(titles)
            task.log_info(f"随机选择命运: {chosen.name}")
            task.click_box(chosen)
            task.sleep(1)
            return True
    return False


_TARGET_MEMBER_FEATURE_NAMES = (
    "target_member",
    "target_member_small",
    "target_member_in_select_card",
    "target_member_tiny",
    "target_member_in_mask_card",
    "target_member_large",
)


def _clear_target_member_features(task: TriggerTask):
    """清除内存与磁盘上缓存的刷存档主战员头像特征，防止切换队伍或主战员后误用旧头像。"""
    executor = getattr(task, "executor", None)
    feature_set = getattr(executor, "feature_set", None) if executor is not None else None
    if feature_set is not None:
        lock = getattr(feature_set, "lock", None)
        if lock is not None:
            with lock:
                for name in _TARGET_MEMBER_FEATURE_NAMES:
                    feature_set.feature_dict.pop(name, None)
                    feature_set.box_dict.pop(name, None)
        else:
            for name in _TARGET_MEMBER_FEATURE_NAMES:
                feature_set.feature_dict.pop(name, None)
                feature_set.box_dict.pop(name, None)

    try:
        from ok.util.config import Config
        from ok.util.file import get_relative_path

        config_folder = get_relative_path(Config.config_folder)
        for name in _TARGET_MEMBER_FEATURE_NAMES:
            feature_path = os.path.join(config_folder, f"{name}.png")
            if os.path.exists(feature_path):
                os.remove(feature_path)
    except Exception:
        pass


def _has_valid_target_member_feature(task: TriggerTask, feature_name: str) -> bool:
    """判断当前局目标主战员头像特征是否已刷新且有效。"""
    if "刷存档主战员" in getattr(task, "default_config", {}) and hasattr(task, "node_status"):
        if not task.node_status.get("save_target_member", False):
            return False
    return bool(task.feature_exists(feature_name))


def _prioritize_target_member_click(task: TriggerTask, click_positions, search_region):
    """匹配目标成员头像，并将距离最近的候选点击位置移到最前。"""
    if not click_positions:
        task.log_info("刷存档主战员匹配失败：没有可绑定的候选点击位置")
        return click_positions
    if not _has_valid_target_member_feature(task, "target_member_large"):
        task.log_info(
            "刷存档主战员匹配跳过：尚未保存当前局target_member_large头像特征，"
            "保持原主战员点击顺序"
        )
        return click_positions
    target_member = task.find_one(
        feature_name="target_member_large",
        box=task.box_of_screen(*search_region),
        threshold=0.50,
    )
    if not target_member:
        task.log_info(
            "刷存档主战员头像匹配失败："
            f"在区域{search_region}内未找到target_member_large（阈值=0.50），"
            "保持原主战员点击顺序"
        )
        return click_positions

    center_x = (target_member.x + target_member.width / 2) / task.width
    center_y = (target_member.y + target_member.height / 2) / task.height
    target_position = min(
        click_positions,
        key=lambda position: (
            (position[0] - center_x) ** 2 + (position[1] - center_y) ** 2
        ),
    )
    task.log_info(
        f"刷存档主战员头像匹配成功，相似度={target_member.confidence:.4f}，"
        f"绑定点击位置{target_position}并设为最高优先级"
    )
    return [target_position] + [
        position for position in click_positions if position != target_position
    ]


def handle_main_member_flash(task: TriggerTask):
    """主战员闪光选择页面: 依次尝试主战员，直到出现确认特征。"""
    box = find_box_at_point(task, 0.495, 0.936)
    if not (box and _get_game_text(task, "请选择获得") in box.name):
        return False

    task.log_info("检测主战员闪光选择，进行相应操作")
    confirm_box = task.box_of_screen(0.145, 0.044, 0.856, 0.214)
    click_positions = [(0.228, 0.510), (0.504, 0.504), (0.755, 0.508)]
    click_positions = _prioritize_target_member_click(
        task, click_positions, (0.173, 0.232, 0.858, 0.508)
    )

    for cx, cy in click_positions:
        task.log_info(f"点击位置({cx}, {cy})")
        _move_and_click(task, cx, cy)
        task.sleep(0.5)

        feature = task.wait_feature(
            "flashmemberconfirm",
            box=confirm_box,
            threshold=0.7,
            time_out=2,
        )
        if feature:
            task.log_info(
                f"点击位置({cx}, {cy})后成功找到flashmemberconfirm"
            )
            return True
        task.log_info(
            f"点击位置({cx}, {cy})后未找到flashmemberconfirm，继续尝试"
        )

    task.log_info("所有尝试均未找到flashmemberconfirm")
    return True


def handle_card_reward(task: TriggerTask):
    """卡牌奖励页面: 按类型特征识别卡牌，并按优先级选择。"""
    page_title = _get_region_text(task, (0.345, 0.012, 0.642, 0.141))
    if "卡牌奖励" not in page_title:
        return False

    task.log_info("检测到卡牌奖励页面")
    active_confirm = _find_active_confirm_box(task)
    if active_confirm:
        task.log_info("卡牌奖励页面：检测到确认按钮已激活（卡牌已选中），直接点击确认避免重复点击取消选中")
        _commit_pending_copy_card(task)
        task.click_box(active_confirm)
        task.sleep(1)
        return True

    cards = recognize_cards(task, page="卡牌奖励页面")
    if not cards:
        task.log_info("卡牌奖励页面未识别到卡牌，等待下一轮处理")
        return True

    ns = getattr(task, "node_status", None)
    if isinstance(ns, dict):
        ns["pending_reward_card"] = ""

    raw_configured_rewards = _get_card_reward_list_raw(task)
    priority = _get_card_reward_priority(task)

    initial_card_name = _get_config_value(task, "刷初始卡牌", "")
    initial_card_name = initial_card_name.strip() if isinstance(initial_card_name, str) else ""
    node_status = getattr(task, "node_status", {})
    is_initial_node = (
        node_status.get("pass_final_boss_count", 0) == 0
        and node_status.get("node_count", 0) == 0
    )
    if initial_card_name and is_initial_node:
        initial_card = next(
            (card for card in cards if _text_contains(initial_card_name, card["name"])),
            None,
        )
        if initial_card:
            task.log_info(
                f"刷初始卡牌命中「{initial_card_name}」，点击该卡牌"
            )
            _move_and_click(task, initial_card["x"], initial_card["y"])
            task.sleep(1)
            return True
        task.log_info(
            f"刷初始卡牌未找到「{initial_card_name}」，点击ESC重新开始"
        )
        _move_and_click(task, 0.960, 0.053)
        task.sleep(1)
        return True

    target_matches = _match_target_cards(task, cards)
    configured_priorities = [p for p in priority if p]
    if raw_configured_rewards:
        if not configured_priorities:
            task.log_info("卡牌奖励页面: 本局卡牌奖励列表配额已全部完成，跳过本次选卡")
        for click_position, matched_card in target_matches:
            if not matched_card:
                continue
            matched_pri = next(
                (
                    pri_name for pri_name in configured_priorities
                    if _text_matches_reward_keyword(pri_name, matched_card["name"])
                ),
                None,
            )
            if matched_pri:
                task.log_info(
                    f"卡牌奖励页面: target卡牌「{matched_card['name']}」命中卡牌奖励列表「{matched_pri}」，优先点击位置{click_position}"
                )
                if isinstance(ns, dict):
                    ns["pending_reward_card"] = matched_pri
                _move_and_click(task, *click_position)
                task.sleep(1)
                return True
    elif target_matches:
        click_position = target_matches[0][0]
        task.log_info(
            f"卡牌奖励页面: 卡牌奖励列表为空，使用target卡牌兜底点击位置{click_position}"
        )
        _move_and_click(task, *click_position)
        task.sleep(1)
        return True

    chosen_card = None
    chosen_pri_name = ""
    for pri_name in configured_priorities:
        chosen_card = next(
            (
                card for card in cards
                if pri_name
                and _text_matches_reward_keyword(pri_name, card["name"])
            ),
            None,
        )
        if chosen_card:
            chosen_pri_name = pri_name
            task.log_info(
                f"按卡牌奖励列表选择卡牌: {chosen_card['name']}（配置: {pri_name}）"
            )
            break

    if chosen_card is None and configured_priorities:
        refresh_boxes = []
        for attempt in range(3):
            refresh_boxes = []
            has_any_refresh_counter = False
            for box in task.all_texts:
                center_x = (box.x + box.width / 2) / task.width
                center_y = (box.y + box.height / 2) / task.height
                if not (
                    0.105 <= center_x <= 0.903
                    and 0.764 <= center_y <= 0.851
                ):
                    continue
                match = re.fullmatch(r"\s*(\d)\s*/\s*3\s*", box.name)
                if match:
                    has_any_refresh_counter = True
                    if int(match.group(1)) != 0:
                        refresh_boxes.append((box, int(match.group(1)), 3))
            if len(refresh_boxes) >= 3 or (not has_any_refresh_counter and attempt >= 1):
                break
            if attempt < 2 and (has_any_refresh_counter or len(cards) < 3):
                task.sleep(1)
                task.all_texts = _simplify_texts(task.ocr())
                cards = recognize_cards(task, page="卡牌奖励页面") or cards
                for pri_name in priority:
                    chosen_card = next(
                        (
                            card for card in cards
                            if pri_name
                            and _text_matches_reward_keyword(pri_name, card["name"])
                        ),
                        None,
                    )
                    if chosen_card:
                        chosen_pri_name = pri_name
                        task.log_info(
                            f"按卡牌奖励列表选择卡牌: {chosen_card['name']}（配置: {pri_name}）"
                        )
                        break
                if chosen_card is not None:
                    break
        if chosen_card is None and refresh_boxes:
            for refresh_box, remaining, maximum in refresh_boxes:
                task.log_info(
                    f"卡牌奖励页面未命中优先级卡牌，"
                    f"点击刷新次数「{remaining}/{maximum}」刷新卡牌"
                )
                task.click_box(refresh_box)
            task.sleep(1.5)
            return True

    if chosen_card is None and cards:
        task.log_info("未命中优先级卡牌，跳过非优先级卡牌")
        # 在区域(0.620,0.883,0.990,0.983)内查找包含"跳过"的box并点击
        skip_box = next((b for b in task.all_texts
                         if 0.620 <= (b.x + b.width / 2) / task.width <= 0.990
                         and 0.883 <= (b.y + b.height / 2) / task.height <= 0.983
                         and "跳过" in b.name), None)
        if skip_box:
            task.log_info("卡牌奖励页面触发跳过事件，点击「跳过」按钮")
            task.click_box(skip_box)
        else:
            task.log_info("未找到跳过按钮，点击固定位置")
            _move_and_click(task, 0.745, 0.933)
        task.sleep(0.5)
        return True

    if chosen_card:
        task.log_info(f"卡牌奖励页面触发选卡事件，点击「{chosen_card['name']}」")
        if isinstance(ns, dict) and chosen_pri_name:
            ns["pending_reward_card"] = chosen_pri_name
        _move_and_click(task, chosen_card["x"], chosen_card["y"])
        task.sleep(1)
        return True
    return False


_EQUIPMENT_TYPE_SLOTS = {"攻击力": 0, "防御力": 1, "生命值": 2}
_EQUIPMENT_QUALITY_RANKS = {"": 0, "普通": 1, "史诗": 2, "传说": 3}
_EQUIPMENT_NORMAL_RGB = (61, 76, 138)
_EQUIPMENT_EPIC_RGB = (160, 88, 69)
_EQUIPMENT_EMPTY_RGB = (15, 15, 15)
_EQUIPMENT_RGB_TOLERANCE = 30


def _equipment_slot(task: TriggerTask, type_text):
    """根据装备类型文本返回 equipment 下标，无法识别时返回 None。"""
    return next((slot for equipment_type, slot in _EQUIPMENT_TYPE_SLOTS.items()
                 if _get_game_text(task, equipment_type) in type_text), None)


def _equipment_priority(task: TriggerTask, slot):
    """读取指定装备位的优先级配置。"""
    priority = _get_config_value(task, f"装备{slot + 1}号位优先级", [])
    return list(priority) if isinstance(priority, (list, tuple)) else []


_EQUIPMENT_NAME_SYNONYM_GROUPS = (
    ("混沌之识", "混沌指控"),
    ("乱世之触", "混沌触手"),
    ("怪异之壳", "异常外壳"),
    ("灾难之像", "祸之圣炮"),
    ("错乱之骰", "错乱骰子"),
    ("翠绿之昼", "深绿白昼"),
    ("翠绿之夜", "深绿黑夜"),
    ("翠绿的枷锁", "深绿桎梏"),
)

_OCTOPUS_WEAPON_NAMES = (
    "混沌之识",
    "混沌指控",
    "乱世之触",
    "混沌触手",
    "怪异之壳",
    "异常外壳",
    "灾难之像",
    "祸之圣炮",
    "错乱之骰",
    "错乱骰子",
)


def _equipment_name_variants(name):
    """展开已知简繁同义装备名，使装备优先级匹配同时兼容简/繁客户端及大小写/空白差异。"""
    normalized = _normalize_match_text(name)
    if not normalized:
        return []
    variants = [normalized]
    for group in _EQUIPMENT_NAME_SYNONYM_GROUPS:
        for alias in group:
            norm_alias = _normalize_match_text(alias)
            if norm_alias in normalized:
                for other in group:
                    norm_other = _normalize_match_text(other)
                    if norm_other != norm_alias:
                        variants.append(normalized.replace(norm_alias, norm_other))
    return variants


def _match_equipment_name(ocr_name, priority):
    """用双向包含匹配装备名（兼容简繁同义装备名），返回配置中的标准名称及优先级下标。"""
    ocr_variants = _equipment_name_variants(ocr_name)
    if not ocr_variants:
        return None, None
    for index, config_name in enumerate(priority):
        if not config_name:
            continue
        cfg_variants = _equipment_name_variants(config_name)
        if any(
            ov in cv or cv in ov
            for ov in ocr_variants
            for cv in cfg_variants
        ):
            return config_name, index
    return None, None


def _equipment_rank(name, priority):
    """返回已记录装备的优先级下标，未命中配置时排在配置装备之后。"""
    _, rank = _match_equipment_name(name, priority)
    return rank if rank is not None else len(priority)


def _equipment_state(task: TriggerTask):
    """获取并修正目标主战员的装备状态字典。"""
    member_status = getattr(task, "member_status", None)
    if not isinstance(member_status, dict):
        member_status = _initial_member_status()
        task.member_status = member_status
    equipment = member_status.setdefault("equipment", {})
    if not isinstance(equipment, dict):
        equipment = {
            "names": ["", "", ""],
            "descriptions": ["", "", ""],
            "qualities": ["", "", ""],
        }
        member_status["equipment"] = equipment
    elif "names" not in equipment or "descriptions" not in equipment:
        old_equipment = equipment
        equipment = {
            "names": ["", "", ""],
            "descriptions": ["", "", ""],
            "qualities": ["", "", ""],
        }
        for equipment_name, description in old_equipment.items():
            for slot in range(3):
                if _match_equipment_name(
                    equipment_name,
                    _equipment_priority(task, slot),
                )[0]:
                    equipment["names"][slot] = equipment_name
                    equipment["descriptions"][slot] = description
                    break
        member_status["equipment"] = equipment
    for key in ("names", "descriptions", "qualities"):
        values = equipment.get(key)
        if not isinstance(values, list):
            values = []
        equipment[key] = (values + ["", "", ""])[:3]
    engravings = equipment.get("engravings")
    if not isinstance(engravings, list):
        engravings = [
            {"type": "", "text": "", "rank": None},
            {"type": "", "text": "", "rank": None},
            {"type": "", "text": "", "rank": None},
        ]
        legacy = equipment.get("engraving")
        if isinstance(legacy, dict) and isinstance(legacy.get("slot"), int) and 0 <= legacy["slot"] < 3:
            engravings[legacy["slot"]] = {
                "type": str(legacy.get("type", "") or ""),
                "text": str(legacy.get("text", "") or ""),
                "rank": legacy.get("rank") if isinstance(legacy.get("rank"), int) else None,
            }
    normalized_engravings = []
    for i in range(3):
        item = engravings[i] if i < len(engravings) and isinstance(engravings[i], dict) else {}
        normalized_engravings.append({
            "type": str(item.get("type", "") or ""),
            "text": str(item.get("text", "") or ""),
            "rank": item.get("rank") if isinstance(item.get("rank"), int) else None,
        })
    equipment["engravings"] = normalized_engravings
    if not isinstance(member_status.get("deck"), dict):
        member_status["deck"] = {}
    return equipment


def _member_deck_state(task: TriggerTask):
    """获取并修正目标主战员的卡组状态字典。"""
    member_status = getattr(task, "member_status", None)
    if not isinstance(member_status, dict):
        member_status = _initial_member_status()
        task.member_status = member_status
    deck = member_status.setdefault("deck", {})
    if not isinstance(deck, dict):
        deck = {}
        member_status["deck"] = deck
    return deck


def _reset_meditation_state(task: TriggerTask):
    """按当前配置重建目标主战员的冥想状态。"""
    configured_cards = _get_config_value(task, "需要冥想的卡牌", [])
    if not isinstance(configured_cards, (list, tuple)):
        configured_cards = []

    meditation_state = {}
    for card_name in configured_cards:
        normalized_name = str(card_name).strip()
        if normalized_name and normalized_name not in meditation_state:
            meditation_state[normalized_name] = False

    _member_deck_state(task)["冥想"] = meditation_state


def _matching_meditation_card_names(task: TriggerTask, cards):
    """返回与识别卡牌名称匹配的冥想配置名称。"""
    meditation_state = _member_deck_state(task).get("冥想", {})
    if not isinstance(meditation_state, dict):
        return []

    matched_names = []
    for configured_name in meditation_state:
        for card in cards:
            recognized_name = str(card.get("name", "")).strip()
            if _text_matches_bidirectional(configured_name, recognized_name, max_dist=1):
                matched_names.append(configured_name)
                break
    return matched_names


def _current_equipment_for_slot(task: TriggerTask, equipment, slot):
    """按槽位读取当前装备名称及其优先级。"""
    priority = _equipment_priority(task, slot)
    names = equipment.get("names", [])
    equipment_name = names[slot] if slot < len(names) else ""
    if not equipment_name:
        return "", len(priority)
    return equipment_name, _equipment_rank(equipment_name, priority)


def _pixel_rgb(task: TriggerTask, point):
    """读取归一化坐标的像素，并将 OpenCV BGR 转为 RGB。"""
    if task.frame is None:
        return None
    x = min(task.width - 1, max(0, round(point[0] * task.width)))
    y = min(task.height - 1, max(0, round(point[1] * task.height)))
    blue, green, red = (int(value) for value in task.frame[y, x, :3])
    return red, green, blue


def _rgb_is_close(rgb, target, tolerance=_EQUIPMENT_RGB_TOLERANCE):
    """判断 RGB 各通道是否均在指定容差内。"""
    return rgb is not None and all(
        abs(value - expected) <= tolerance
        for value, expected in zip(rgb, target)
    )


def _equipment_quality_at(task: TriggerTask, point, allow_empty=False):
    """按指定点颜色识别装备品质；安装槽位可额外识别空槽。"""
    rgb = _pixel_rgb(task, point)
    if rgb is None:
        return None, None
    if allow_empty and _rgb_is_close(rgb, _EQUIPMENT_EMPTY_RGB):
        return "", rgb
    if _rgb_is_close(rgb, _EQUIPMENT_NORMAL_RGB):
        return "普通", rgb
    if _rgb_is_close(rgb, _EQUIPMENT_EPIC_RGB):
        return "史诗", rgb
    return "传说", rgb


def _member_equipment_qualities(task: TriggerTask, level_box):
    """根据等级文本的相对位置读取该主战员三个装备槽的品质。"""
    level_center_x = (level_box.x + level_box.width / 2) / task.width
    level_center_y = (level_box.y + level_box.height / 2) / task.height
    relative_offsets = (
        (0.130, -0.044),
        (0.201, -0.044),
        (0.270, -0.044),
    )
    # 以1号主战员等级特征中心(1209, 347.5)/1920x1080为锚点，
    # 将指定空槽检测点平移到其他主战员的同一槽位。
    level_anchor_x = 1209 / 1920
    level_anchor_y = 347.5 / 1080
    empty_offsets = tuple(
        (x - level_anchor_x, y - level_anchor_y)
        for x, y in ((0.779, 0.319), (0.850, 0.326), (0.920, 0.321))
    )
    qualities = []
    for slot, (offset_x, offset_y) in enumerate(relative_offsets):
        empty_offset_x, empty_offset_y = empty_offsets[slot]
        empty_point = (level_center_x + empty_offset_x, level_center_y + empty_offset_y)
        empty_rgb = _pixel_rgb(task, empty_point)
        if _rgb_is_close(empty_rgb, _EQUIPMENT_EMPTY_RGB):
            quality, rgb = "", empty_rgb
        else:
            point = (level_center_x + offset_x, level_center_y + offset_y)
            quality, rgb = _equipment_quality_at(task, point, allow_empty=True)
        qualities.append(quality)
        task.log_info(
            f"第{slot + 1}号装备位空槽检测RGB={empty_rgb}，品质检测RGB={rgb}，"
            f"识别品质={quality or '未安装'}"
        )
    return qualities


_ENGRAVING_TEMPLATE_CACHE = {}


def _load_engraving_template(filename):
    """加载并缓存装备刻印相关模板图像。"""
    if filename in _ENGRAVING_TEMPLATE_CACHE:
        return _ENGRAVING_TEMPLATE_CACHE[filename]
    path = os.path.join(os.path.dirname(__file__), "assets", "images", filename)
    img = cv2.imread(path) if os.path.exists(path) else None
    _ENGRAVING_TEMPLATE_CACHE[filename] = img
    return img


def _match_engraving_template(task: TriggerTask, filename, region, base_scales, threshold):
    """在归一化区域内多尺度匹配刻印/翻页模板，返回 (最高置信度, 匹配中心归一化坐标或None)。"""
    if getattr(task, "frame", None) is None or not getattr(task, "width", 0) or not getattr(task, "height", 0):
        return 0.0, None
    tmpl = _load_engraving_template(filename)
    if tmpl is None:
        return 0.0, None

    x1 = max(0, min(task.width - 1, int(region[0] * task.width)))
    y1 = max(0, min(task.height - 1, int(region[1] * task.height)))
    x2 = max(x1 + 1, min(task.width, int(region[2] * task.width)))
    y2 = max(y1 + 1, min(task.height, int(region[3] * task.height)))
    patch = task.frame[y1:y2, x1:x2, :3]
    if patch.size == 0:
        return 0.0, None

    width_scale = task.width / 1022.0
    best_val = 0.0
    best_center = None
    for base_scale in base_scales:
        scale = base_scale * width_scale
        tw = max(4, int(round(tmpl.shape[1] * scale)))
        th = max(4, int(round(tmpl.shape[0] * scale)))
        if tw >= patch.shape[1] or th >= patch.shape[0]:
            continue
        resized = cv2.resize(tmpl, (tw, th), interpolation=cv2.INTER_AREA)
        res = cv2.matchTemplate(patch, resized, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val > best_val:
            best_val = float(max_val)
            cx = (x1 + max_loc[0] + tw / 2.0) / task.width
            cy = (y1 + max_loc[1] + th / 2.0) / task.height
            best_center = (cx, cy)

    if best_val >= threshold:
        return best_val, best_center
    return best_val, None


def _detect_engraving_icon(task: TriggerTask, region, base_scales=(0.58, 0.65, 0.72), threshold=0.75):
    """识别指定区域内的光明/黑暗刻印图标，返回 (刻印类型, 置信度, 中心坐标或None)。"""
    sun_score, sun_center = _match_engraving_template(
        task, "engraving_sun.png", region, base_scales, threshold
    )
    moon_score, moon_center = _match_engraving_template(
        task, "engraving_moon.png", region, base_scales, threshold
    )
    if sun_center is not None and (moon_center is None or sun_score >= moon_score):
        return "光明", sun_score, sun_center
    if moon_center is not None:
        return "黑暗", moon_score, moon_center
    return "", max(sun_score, moon_score), None


def _is_engraving_farm_enabled(task: TriggerTask):
    """判断是否开启了刻印刷取开关。"""
    return bool(_get_config_value(task, "刻印刷取", False))


def _engraving_priority(task: TriggerTask):
    """读取并清洗刻印优先级列表。"""
    raw = _get_config_value(task, "刻印优先级", [])
    if not isinstance(raw, (list, tuple)):
        return []
    result = []
    for item in raw:
        kw = re.sub(r"\s+", "", str(item or ""))
        if kw:
            result.append(kw)
    return result


def _match_engraving_text(engraving_text, priority):
    """按优先级列表顺序匹配刻印词条，返回 (命中的配置关键字, 下标) 或 (None, None)。"""
    if not engraving_text or not priority:
        return None, None
    normalized = re.sub(r"\s+", "", engraving_text)
    if not normalized:
        return None, None
    for idx, kw in enumerate(priority):
        if is_subsequence(kw, normalized):
            return kw, idx
    return None, None


def _extract_engraving_description(task: TriggerTask, description_region, icon_center):
    """从装备描述区提取刻印词条文本；若已定位到行内刻印图标，则仅拼接该行及以下文本。"""
    x1, y1, x2, y2 = description_region
    min_y = (icon_center[1] - 0.022) if icon_center is not None else y1
    boxes = [
        b for b in getattr(task, "all_texts", [])
        if x1 <= (b.x + b.width / 2) / task.width <= x2
        and max(y1, min_y) <= (b.y + b.height / 2) / task.height <= y2
        and b.name.strip()
    ]
    boxes = _sort_ocr_boxes_reading_order(boxes)
    text = "".join(b.name.strip() for b in boxes)
    return text if text else _get_region_text(task, description_region)


def _count_matched_engravings(task: TriggerTask, equipment=None):
    """统计目标主战员当前 3 个装备槽位中已命中刻印词条的数量（0~3）。"""
    if equipment is None:
        equipment = _equipment_state(task)
    engravings = equipment.get("engravings", [])
    if _engraving_priority(task):
        return sum(1 for eng in engravings if isinstance(eng, dict) and eng.get("rank") is not None)
    return sum(1 for eng in engravings if isinstance(eng, dict) and bool(eng.get("type")))


def _get_specified_octopus_weapons(task: TriggerTask):
    """读取“指定章鱼武器”配置关键字列表，留空返回空列表。"""
    raw = str(_get_config_value(task, "指定章鱼武器", "") or "").strip()
    if not raw:
        return []
    return [item.strip() for item in re.split(r"[,，\n]+", raw) if item.strip()]


def _is_octopus_weapon(equipment_info):
    """判断待选装备是否属于章鱼事件掉落的 5 种神话武器之一（兼容简繁同义名）。"""
    if not isinstance(equipment_info, dict):
        return False
    for key in ("ocr_name", "name"):
        val = str(equipment_info.get(key) or "").strip()
        if val and _match_equipment_name(val, _OCTOPUS_WEAPON_NAMES)[0] is not None:
            return True
    return False


def _check_graduation_before_final_boss(task: TriggerTask):
    """检查“不毕业不换图”条件：3个位置装备均须为各自优先级第1位；开启刻印刷取时还要求3个槽位刻印均为刻印优先级第1位。"""
    equipment = _equipment_state(task)
    names = equipment.get("names", ["", "", ""])
    for slot in range(3):
        priority = _equipment_priority(task, slot)
        top_equip = next((str(item).strip() for item in priority if str(item).strip()), "")
        if not top_equip:
            return False, f"未配置装备{slot + 1}号位优先级第1位"
        current_name = str(names[slot] or "").strip()
        if not current_name or _match_equipment_name(current_name, [top_equip])[0] is None:
            return False, (
                f"装备{slot + 1}号位未毕业（当前={current_name or '空'}，要求={top_equip}）"
            )

    if _is_engraving_farm_enabled(task):
        engraving_priority = _engraving_priority(task)
        if engraving_priority:
            top_engraving = engraving_priority[0]
            engravings = equipment.get("engravings", [])
            for slot in range(3):
                eng = engravings[slot] if slot < len(engravings) and isinstance(engravings[slot], dict) else {}
                rank = eng.get("rank")
                if rank is None and eng.get("text"):
                    _, rank = _match_engraving_text(eng.get("text", ""), engraving_priority)
                if rank != 0:
                    current_eng_text = eng.get("text") or "无"
                    return False, (
                        f"装备{slot + 1}号位刻印未毕业（当前={current_eng_text}，要求第1位={top_engraving}）"
                    )
    return True, ""


_ENGRAVING_EXEMPT_MYTHIC_NAMES = (
    "混沌之识",
    "混沌指控",
    "乱世之触",
    "混沌触手",
    "翠绿之昼",
    "深绿白昼",
    "翠绿之夜",
    "深绿黑夜",
    "翠绿的枷锁",
    "深绿桎梏",
)


def _is_engraving_exempt_mythic(name_or_equipment):
    """判断是否为允许在未命中刻印时仍正常装备的特例神话装备。"""
    if isinstance(name_or_equipment, dict):
        candidates = (
            name_or_equipment.get("name", ""),
            name_or_equipment.get("ocr_name", ""),
        )
    else:
        candidates = (name_or_equipment or "",)
    for raw_name in candidates:
        normalized = _normalize_text(str(raw_name or "")).strip()
        if not normalized:
            continue
        if any(
            mythic_name in normalized
            or (len(normalized) >= 3 and normalized in mythic_name)
            for mythic_name in _ENGRAVING_EXEMPT_MYTHIC_NAMES
        ):
            return True
    return False


def _should_install_equipment_with_engraving(
    task,
    current_name,
    current_quality,
    current_engraving,
    new_equipment,
    is_purchase_page=False,
):
    """开启刻印刷取时：
    - 若新装备带刻印：命中刻印优先级时按刻印优先级（同级再比对装备优先级与品质）；
      未命中时，若当前槽位已命中，或非特例神话装备且（在商店页面或该装备在装备优先级中），则不装；
      非商店的白嫖非优先级装备及特例神话装备（混沌之识/混沌指控、乱世之触/混沌触手）在当前槽位尚未命中刻印时，按原装备逻辑决定是否穿戴。
    - 若新装备不带刻印：当前尚未命中目标刻印，且非特例神话装备且（在商店页面或该装备在装备优先级中）时不装（直接取消/提炼）；
      否则按原装备优先级正常比对替换。
    """
    if _is_engraving_farm_enabled(task):
        eng_priority = _engraving_priority(task)
        cur_type = (current_engraving or {}).get("type", "")
        cur_rank = (current_engraving or {}).get("rank")
        new_type = new_equipment.get("engraving_type", "")
        new_rank = new_equipment.get("engraving_rank")
        is_exempt_mythic = _is_engraving_exempt_mythic(new_equipment)
        should_reject_unmatched = not is_exempt_mythic and (
            is_purchase_page or new_equipment.get("rank") is not None
        )
        if eng_priority:
            if new_type:
                if new_rank is None:
                    if cur_rank is not None or should_reject_unmatched:
                        return False, "新带刻印装备未命中刻印优先级"
                else:
                    if cur_rank is None or new_rank < cur_rank:
                        return True, f"刻印词条优先级更高({new_equipment.get('engraving_keyword')})"
                    if cur_rank < new_rank:
                        return False, f"当前刻印词条优先级更高({(current_engraving or {}).get('text', '')[:16]})"
            else:
                if cur_rank is None and should_reject_unmatched:
                    return False, "当前与新装备均未命中刻印优先级"
        else:
            if new_type:
                if not cur_type:
                    return True, f"新装备带有{new_type}刻印"
            else:
                if not cur_type and should_reject_unmatched:
                    return False, "当前与新装备均不带刻印"
    return _should_install_equipment(task, current_name, current_quality, new_equipment)


def _should_install_equipment(task, current_name, current_quality, new_equipment):
    """先比较配置装备优先级，优先级相同时再比较品质。"""
    priority = new_equipment["priority"]
    _, current_rank = _match_equipment_name(current_name, priority)
    new_rank = new_equipment["rank"]
    if new_rank is not None or current_rank is not None:
        if new_rank is not None and (
            current_rank is None or new_rank < current_rank
        ):
            return True, "配置优先级更高"
        if current_rank is not None and (
            new_rank is None or current_rank < new_rank
        ):
            return False, "当前装备配置优先级更高"

    current_quality_rank = _EQUIPMENT_QUALITY_RANKS.get(current_quality or "", 0)
    new_quality_rank = _EQUIPMENT_QUALITY_RANKS.get(
        new_equipment.get("quality") or "", 0
    )
    return (
        new_quality_rank > current_quality_rank,
        f"品质{new_equipment.get('quality') or '未知'}"
        f"{'高于' if new_quality_rank > current_quality_rank else '不高于'}"
        f"{current_quality or '未安装'}",
    )


def _equipment_info(task: TriggerTask, name_region, type_region, description_region):
    """从指定区域读取装备名称、类型和描述，并解析槽位、品质与配置优先级。"""
    ocr_name = _get_region_text(task, name_region).strip()
    type_text = _get_region_text(task, type_region).strip()
    description = _get_region_text(task, description_region).strip()
    if not ocr_name or not type_text:
        return None
    slot = _equipment_slot(task, type_text)
    if slot is None:
        return None
    priority = _equipment_priority(task, slot)
    canonical_name, rank = _match_equipment_name(ocr_name, priority)
    quality, quality_rgb = _equipment_quality_at(task, (0.117, 0.409))
    task.log_info(f"待选装备颜色RGB={quality_rgb}，识别品质={quality or '未知'}")
    return {
        "ocr_name": ocr_name,
        "name": canonical_name or ocr_name,
        "type": type_text,
        "description": description,
        "slot": slot,
        "priority": priority,
        "rank": rank,
        "quality": quality,
    }


def _find_member_level_tags(task: TriggerTask, region, page="主战员选择页面"):
    """在指定区域识别leveltag，按位置去重并从上到下返回最多三个。"""
    level_tags = task.find_feature(
        feature_name="leveltag",
        box=task.box_of_screen(*region),
        threshold=0.7,
    ) or []
    deduplicated_level_tags = []
    for level_tag in sorted(
        level_tags,
        key=lambda feature: feature.confidence,
        reverse=True,
    ):
        level_center_x = level_tag.x + level_tag.width / 2
        level_center_y = level_tag.y + level_tag.height / 2
        if any(
            (
                (level_center_x - (kept.x + kept.width / 2)) ** 2
                + (level_center_y - (kept.y + kept.height / 2)) ** 2
            ) ** 0.5
            < max(level_tag.width, level_tag.height, kept.width, kept.height)
            for kept in deduplicated_level_tags
        ):
            continue
        deduplicated_level_tags.append(level_tag)

    kept_level_tags = sorted(
        deduplicated_level_tags,
        key=lambda feature: feature.y,
    )[:3]
    task.log_info(
        f"{page}识别到{len(level_tags)}个leveltag特征，"
        f"去重并限制后保留{len(kept_level_tags)}个"
    )
    for index, level_tag in enumerate(kept_level_tags, 1):
        task.log_info(
            f"第{index}号主战员leveltag: "
            f"中心=({(level_tag.x + level_tag.width / 2) / task.width:.4f}, "
            f"{(level_tag.y + level_tag.height / 2) / task.height:.4f})，"
            f"置信度={level_tag.confidence:.4f}"
        )
    return kept_level_tags


def _find_target_member_index(
    task: TriggerTask,
    lv_texts,
    region,
    feature_name="target_member_small",
):
    """在指定区域匹配目标成员头像，并返回距离最近的等级文本索引。"""
    if not lv_texts or not _has_valid_target_member_feature(task, feature_name):
        return None
    target_member_box = task.find_one(
        feature_name=feature_name,
        box=task.box_of_screen(*region),
        threshold=0.55,
    )
    if not target_member_box:
        return None

    target_center_x = target_member_box.x + target_member_box.width / 2
    target_center_y = target_member_box.y + target_member_box.height / 2
    target_member_index = min(
        range(len(lv_texts)),
        key=lambda index: (
            (lv_texts[index].x + lv_texts[index].width / 2 - target_center_x) ** 2
            + (lv_texts[index].y + lv_texts[index].height / 2 - target_center_y) ** 2
        ),
    )
    task.log_info(
        f"刷存档主战员头像匹配成功，相似度={target_member_box.confidence:.4f}，"
        f"绑定第{target_member_index + 1}号主战员"
    )
    return target_member_index


def handle_equipment(task: TriggerTask):
    """装备选择/安装界面: 按装备位优先级选择，并维护目标主战员的装备状态。"""
    title = find_box_at_point(task, 0.499, 0.126)
    if not (title and title.name == "装备"):
        return False

    task.log_info("检测到装备页面")
    equipment = _equipment_state(task)
    equip_hint = find_box_at_point(task, 0.921, 0.135)

    if equip_hint and _get_game_text(task, '请选择主战员') in equip_hint.name:
        task.log_info("检测到安装装备界面")
        purchase_bottom_boxes = [
            box for box in task.all_texts
            if 0.013 <= (box.x + box.width / 2) / task.width <= 0.992
            and 0.881 <= (box.y + box.height / 2) / task.height <= 0.994
            and box.name.strip()
        ]
        cancel_box = next(
            (box for box in purchase_bottom_boxes if "取消" in box.name), None
        )
        purchase_box = next(
            (box for box in purchase_bottom_boxes if "购买" in box.name), None
        )
        price_box = next(
            (box for box in purchase_bottom_boxes
             if re.fullmatch(r"\d+", box.name.strip())),
            None,
        )
        is_purchase_page = bool(cancel_box and purchase_box)
        equipment_price = None
        current_credit = None
        if is_purchase_page:
            pending_item = getattr(task, "_shop_pending_item", None)
            if pending_item is not None:
                inspected = getattr(task, "_shop_inspected_items", set())
                inspected.add(pending_item)
                task._shop_inspected_items = inspected
                task._shop_pending_item = None
            task.log_info("检测到购买装备页面")
            equipment_price = (
                _parse_discounted_price(price_box.name) if price_box else None
            )
            current_credit = _get_current_credit(task)
            task.log_info(
                f"购买装备页面: 当前信用点={current_credit}，"
                f"OCR价格=「{price_box.name if price_box else ''}」，"
                f"实际价格={equipment_price}"
            )
            if equipment_price is None:
                task.log_info("购买装备页面未识别到价格，按价格低于当前信用点继续购买")
            elif equipment_price > current_credit:
                task.log_info(
                    f"装备价格{equipment_price}大于当前信用点{current_credit}，点击「取消」"
                )
                task.click_box(cancel_box)
                task.sleep(1)
                return True

        bottom_buttons = [
            box for box in task.all_texts
            if 0.563 <= (box.x + box.width / 2) / task.width <= 0.998
            and 0.881 <= (box.y + box.height / 2) / task.height <= 0.997
            and box.name.strip()
        ]
        refine_boxes = [box for box in bottom_buttons if "提炼" in box.name]
        if refine_boxes and len(refine_boxes) == len(bottom_buttons):
            task.log_info("安装装备界面只有提炼按钮，直接点击提炼")
            task.click_box(refine_boxes[0])
            return True

        new_equipment = _equipment_info(
            task,
            (0.217, 0.379, 0.469, 0.436),
            (0.188, 0.444, 0.323, 0.489),
            (0.179, 0.492, 0.542, 0.668),
        )
        if not new_equipment:
            task.log_info("未能识别待安装装备的名称或类型")
            if is_purchase_page:
                task.log_info("购买装备无法识别装备信息，点击「取消」")
                task.click_box(cancel_box)
                task.sleep(1)
                return True
            return False

        if not is_purchase_page and _is_octopus_weapon(new_equipment):
            octopus_targets = _get_specified_octopus_weapons(task)
            if octopus_targets:
                matched_octopus = any(
                    str(new_equipment.get(k) or "").strip()
                    and _match_equipment_name(new_equipment.get(k), octopus_targets)[0] is not None
                    for k in ("ocr_name", "name")
                )
                ns = getattr(task, "node_status", None)
                if matched_octopus:
                    if isinstance(ns, dict):
                        ns["octopus_weapon_missed"] = False
                        _save_chaos_run_state(task)
                    task.log_info(
                        f"刷出章鱼武器「{new_equipment['ocr_name']}」，命中指定章鱼武器 {octopus_targets}，继续后续流程"
                    )
                else:
                    if isinstance(ns, dict) and not ns.get("octopus_weapon_missed", False):
                        ns["octopus_weapon_missed"] = True
                        _save_chaos_run_state(task)
                        passed_cp = bool(ns.get("first_checkpoint_checked", False))
                        task.log_info(
                            f"刷出章鱼武器「{new_equipment['ocr_name']}」，未命中指定章鱼武器 {octopus_targets}（"
                            f"{'已过第1层检查点，返回路线页后将直接退出重来' if passed_cp else '尚未过第1层检查点，将在第1层检查点操作完成后退出重来'}）"
                        )
        equipment_desc = new_equipment["description"]
        task.log_info(f"待安装装备描述: 「{equipment_desc}」")

        if _is_engraving_farm_enabled(task):
            engraving_type, eng_score, _ = _detect_engraving_icon(
                task,
                (0.210, 0.370, 0.480, 0.445),
                base_scales=(0.58, 0.65, 0.72),
                threshold=0.75,
            )
            if engraving_type:
                if getattr(task, "_engraving_scroll_equip_name", "") != new_equipment["ocr_name"]:
                    task._engraving_scroll_equip_name = new_equipment["ocr_name"]
                    task._engraving_scroll_count = 0
                desc_eng_type, _, desc_icon_center = _detect_engraving_icon(
                    task,
                    (0.175, 0.490, 0.235, 0.665),
                    base_scales=(0.48, 0.533, 0.59),
                    threshold=0.75,
                )
                if desc_icon_center is None:
                    tri_score, tri_center = _match_engraving_template(
                        task,
                        "engraving_scroll_down.png",
                        (0.330, 0.630, 0.390, 0.675),
                        base_scales=(0.58, 0.65, 0.72),
                        threshold=0.80,
                    )
                    scroll_count = getattr(task, "_engraving_scroll_count", 0)
                    if tri_center is not None and scroll_count < 5:
                        task._engraving_scroll_count = scroll_count + 1
                        task.log_info(
                            f"刻印刷取: 检测到{engraving_type}刻印(置信度={eng_score:.3f})，"
                            f"未见行内刻印词条且存在下翻按钮(置信度={tri_score:.3f})，"
                            f"第{task._engraving_scroll_count}次点击下翻"
                        )
                        _move_and_click(task, tri_center[0], tri_center[1])
                        task.sleep(0.6)
                        return True
                engraving_text = _extract_engraving_description(
                    task, (0.179, 0.492, 0.542, 0.668), desc_icon_center
                )
                eng_priority = _engraving_priority(task)
                eng_kw, eng_rank = _match_engraving_text(engraving_text, eng_priority)
                new_equipment["engraving_type"] = engraving_type
                new_equipment["engraving_text"] = engraving_text
                new_equipment["engraving_keyword"] = eng_kw
                new_equipment["engraving_rank"] = eng_rank
                task.log_info(
                    f"刻印刷取: 识别到{engraving_type}刻印(置信度={eng_score:.3f})，"
                    f"词条=「{engraving_text}」，"
                    f"匹配配置={f'「{eng_kw}」(优先级={eng_rank + 1})' if eng_kw else '未命中'}"
                )

        lv_texts = _find_member_level_tags(
            task,
            (0.609, 0.290, 0.652, 0.789),
            page="安装装备页面",
        )
        target_member_index = _find_target_member_index(
            task,
            lv_texts,
            (0.607, 0.192, 0.739, 0.856),
            feature_name="target_member_tiny",
        )
        tracks_target_member = "刷存档主战员" in getattr(task, "default_config", {})
        if (
            tracks_target_member
            and target_member_index is None
            and _has_valid_target_member_feature(task, "target_member_tiny")
        ):
            task.log_info("安装装备页面: 首次未匹配到目标主战员头像，等待0.5秒后刷新帧重试一次")
            task.sleep(0.5)
            task.next_frame()
            task.all_texts = _simplify_texts(task.ocr())
            lv_texts = _find_member_level_tags(
                task,
                (0.609, 0.290, 0.652, 0.789),
                page="安装装备页面",
            )
            target_member_index = _find_target_member_index(
                task,
                lv_texts,
                (0.607, 0.192, 0.739, 0.856),
                feature_name="target_member_tiny",
            )
        preferred_member_index = (
            target_member_index if tracks_target_member else (0 if lv_texts else None)
        )

        slot = new_equipment["slot"]
        current_name, _ = _current_equipment_for_slot(task, equipment, slot)
        current_quality = equipment["qualities"][slot]
        should_install_first = False
        install_reason = "未找到目标主战员"
        if preferred_member_index is not None:
            live_qualities = _member_equipment_qualities(
                task, lv_texts[preferred_member_index]
            )
            for equipment_slot, live_quality in enumerate(live_qualities):
                if live_quality is None:
                    continue
                equipment["qualities"][equipment_slot] = live_quality
                if not live_quality:
                    if equipment["names"][equipment_slot]:
                        task.log_info(
                            f"第{equipment_slot + 1}号装备位实际为空，清除记录装备"
                            f"「{equipment['names'][equipment_slot]}」"
                        )
                    equipment["names"][equipment_slot] = ""
                    equipment["descriptions"][equipment_slot] = ""
                    equipment["engravings"][equipment_slot] = {"type": "", "text": "", "rank": None}
            current_name, _ = _current_equipment_for_slot(task, equipment, slot)
            current_quality = equipment["qualities"][slot]
            should_install_first, install_reason = _should_install_equipment_with_engraving(
                task,
                current_name,
                current_quality,
                equipment["engravings"][slot],
                new_equipment,
                is_purchase_page=is_purchase_page,
            )
            if (
                is_purchase_page
                and _is_engraving_farm_enabled(task)
                and not _is_engraving_exempt_mythic(new_equipment)
                and new_equipment.get("engraving_type")
                and new_equipment.get("engraving_rank") is None
                and new_equipment.get("rank") is None
            ):
                should_install_first = False
                install_reason = "商店带刻印装备未命中刻印优先级且未命中装备优先级"
            has_legendary_in_other_slot = any(
                quality == "传说" and equipment_slot != slot
                for equipment_slot, quality in enumerate(live_qualities)
            )
            if (
                new_equipment["quality"] == "传说"
                and has_legendary_in_other_slot
            ):
                should_install_first = False
                install_reason = "该主战员其他装备位已有传说装备"
                task.log_info(
                    "目标主战员已安装传说装备，新传说装备改由其他主战员安装"
                )

        if should_install_first and preferred_member_index is not None:
            chosen = lv_texts[preferred_member_index]
            if not tracks_target_member or target_member_index is not None:
                equipment["names"][slot] = new_equipment["name"]
                equipment["descriptions"][slot] = equipment_desc
                equipment["qualities"][slot] = new_equipment["quality"] or ""
                if new_equipment.get("engraving_type"):
                    equipment["engravings"][slot] = {
                        "type": new_equipment["engraving_type"],
                        "text": new_equipment.get("engraving_text", ""),
                        "rank": new_equipment.get("engraving_rank"),
                    }
                    task.log_info(
                        f"刻印刷取: 已记录目标主战员{slot + 1}号位当前刻印={equipment['engravings'][slot]}"
                    )
                elif equipment["engravings"][slot].get("type"):
                    task.log_info(
                        f"刻印刷取: 新装备无刻印，保留目标主战员{slot + 1}号位原有刻印={equipment['engravings'][slot]}"
                    )
                else:
                    equipment["engravings"][slot] = {"type": "", "text": "", "rank": None}
            member_label = (
                "刷存档主战员"
                if target_member_index is not None
                else "第一主战员"
            )
            task.log_info(
                f"{slot + 1}号位装备「{new_equipment['name']}」优于当前装备「{current_name}」，"
                f"原因={install_reason}，"
                f"安装给{member_label}"
            )
            _move_and_click(task, 0.756, (chosen.y + chosen.height / 2) / task.height)
            task.sleep(1)
            if is_purchase_page:
                task.log_info(
                    f"购买装备分配完成，价格={equipment_price}，"
                    f"当前信用点={current_credit}，点击「购买」"
                )
                task.click_box(purchase_box)
                task.sleep(1)
                return True
            return False

        if is_purchase_page and (
            (tracks_target_member and target_member_index is not None)
            or (_is_engraving_farm_enabled(task) and new_equipment.get("engraving_type"))
        ):
            task.log_info(
                f"商店装备「{new_equipment['name']}」无需安装给目标主战员"
                f"({install_reason})，点击「取消」"
            )
            task.click_box(cancel_box)
            task.sleep(1)
            return True

        refine_box = next(
            (b for b in task.all_texts
             if 0.522 <= (b.x + b.width / 2) / task.width <= 0.999
             and 0.879 <= (b.y + b.height / 2) / task.height <= 0.996
             and "提炼" in b.name),
            None
        )
        if tracks_target_member and target_member_index is not None and refine_box:
            task.log_info(
                f"{slot + 1}号位无需替换当前装备「{current_name}」({install_reason})，"
                "刷存档主战员不需要的装备直接点击「提炼」"
            )
            task.click_box(refine_box)
            task.sleep(1)
            return True

        other_members = [
            level_box for index, level_box in enumerate(lv_texts)
            if index != preferred_member_index
        ]
        if other_members:
            chosen = random.choice(other_members)
            if tracks_target_member and target_member_index is None:
                task.log_info("未识别到刷存档主战员，随机安装给其他主战员")
            else:
                task.log_info(
                    f"{slot + 1}号位无需替换当前装备「{current_name}」，"
                    f"原因={install_reason}，"
                    "随机安装给其他主战员"
                )
            _move_and_click(task, 0.756, (chosen.y + chosen.height / 2) / task.height)
            task.sleep(1)
            if is_purchase_page:
                task.log_info(
                    f"购买装备分配给其他主战员，价格={equipment_price}，"
                    f"当前信用点={current_credit}，点击「购买」"
                )
                task.click_box(purchase_box)
                task.sleep(1)
                return True
            return False

        if is_purchase_page:
            task.log_info("购买装备无法分配给任何主战员，点击「取消」")
            task.click_box(cancel_box)
            task.sleep(1)
            return True

        refine_box = next(
            (b for b in task.all_texts
             if 0.522 <= (b.x + b.width / 2) / task.width <= 0.999
             and 0.879 <= (b.y + b.height / 2) / task.height <= 0.996
             and "提炼" in b.name),
            None
        )
        if refine_box:
            task.log_info(f"{slot + 1}号位无需替换且没有其他主战员可选，点击提炼")
            task.click_box(refine_box)
            task.sleep(1)
            return True

        task.log_info("未找到可选择的主战员或提炼按钮")
        return False

    candidates = []
    candidate_specs = [
        (
            (0.409, 0.219, 0.678, 0.276),
            (0.384, 0.275, 0.562, 0.319),
            (0.382, 0.324, 0.723, 0.496),
            (0.518, 0.454),
        ),
        (
            (0.410, 0.551, 0.699, 0.608),
            (0.384, 0.613, 0.573, 0.653),
            (0.380, 0.658, 0.720, 0.836),
            (0.521, 0.600),
        ),
    ]
    for name_region, type_region, description_region, click_position in candidate_specs:
        candidate = _equipment_info(
            task, name_region, type_region, description_region
        )
        if not candidate:
            task.log_info("选择装备界面的候选装备信息不完整，等待下轮重新识别")
            return True
        if _is_engraving_farm_enabled(task):
            eng_region = (
                name_region[0],
                max(0.0, name_region[1] - 0.005),
                min(1.0, name_region[2] + 0.050),
                min(1.0, name_region[3] + 0.005),
            )
            eng_type, _, _ = _detect_engraving_icon(
                task, eng_region, base_scales=(0.58, 0.65, 0.72), threshold=0.75
            )
            if eng_type:
                eng_kw, eng_rank = _match_engraving_text(
                    candidate["description"], _engraving_priority(task)
                )
                candidate["engraving_type"] = eng_type
                candidate["engraving_keyword"] = eng_kw
                candidate["engraving_rank"] = eng_rank
        candidate["click_position"] = click_position
        candidates.append(candidate)
    task.log_info(
        f"检测到选择装备界面，候选装备: "
        f"{[(candidate['ocr_name'], candidate['slot'] + 1) for candidate in candidates]}"
    )

    chosen_index = None
    if _is_engraving_farm_enabled(task):
        engravings = equipment.get("engravings", [])
        best_eng_candidate = min(
            (
                (idx, cand)
                for idx, cand in enumerate(candidates)
                if cand.get("engraving_rank") is not None
                and (
                    engravings[cand["slot"]].get("rank") is None
                    or cand["engraving_rank"] < engravings[cand["slot"]]["rank"]
                )
            ),
            key=lambda item: item[1]["engraving_rank"],
            default=None,
        )
        if best_eng_candidate is not None:
            chosen_index = best_eng_candidate[0]
            cand = best_eng_candidate[1]
            task.log_info(
                f"刻印刷取: 优先选择带目标刻印「{cand.get('engraving_keyword')}」的装备「{cand['name']}」"
            )
    if chosen_index is None:
        for slot in range(3):
            current_name, current_rank = _current_equipment_for_slot(task, equipment, slot)
            for index, candidate in enumerate(candidates):
                if candidate["slot"] != slot or candidate["rank"] is None:
                    continue
                if not current_name or candidate["rank"] < current_rank:
                    chosen_index = index
                    task.log_info(
                        f"优先选择{slot + 1}号位装备「{candidate['name']}」，当前装备「{current_name}」"
                    )
                    break
            if chosen_index is not None:
                break

    if chosen_index is None:
        empty_slot_candidates = [
            candidate for candidate in candidates
            if not _current_equipment_for_slot(task, equipment, candidate["slot"])[0]
        ]
        if empty_slot_candidates:
            chosen_candidate = random.choice(empty_slot_candidates)
            click_position = chosen_candidate["click_position"]
            task.log_info(
                f"候选装备均未命中升级条件，优先选择空缺的"
                f"{chosen_candidate['slot'] + 1}号位装备「{chosen_candidate['ocr_name']}」"
            )
        else:
            task.log_info("候选装备均未命中升级条件且对应位置均非空，随机选择一个装备")
            click_position = random.choice([spec[3] for spec in candidate_specs])
    else:
        click_position = candidates[chosen_index]["click_position"]
    _move_and_click(task, *click_position)
    task.sleep(2)
    return False


# 卡牌操作关键词 → 配置 key 映射
_SELECT_CARD_CONFIG_KEYS = {
    "移除": "移除卡牌列表",
    "复制": "复制卡牌列表",
    "闪光": "闪光卡牌列表",
    "灵光": "闪光卡牌列表",
}


def _scroll_to_target_member_for_card_removal(task: TriggerTask):
    """移除卡牌前滚动成员列表，直到目标成员出现或到达底部。"""
    feature_name = "target_member_in_select_card"
    page = "移除卡牌目标主战员查找"
    if not _has_valid_target_member_feature(task, feature_name):
        task.log_info(f"{page}: 尚未保存当前局{feature_name}特征，跳过查找")
        return

    search_region = (0.079, 0.092, 0.209, 0.675)
    search_box = task.box_of_screen(*search_region)
    scroll_x = (search_region[0] + search_region[2]) / 2
    scroll_y = (search_region[1] + search_region[3]) / 2
    scrollbar_white_ratio = region_white_ratio(
        task, (0.976, 0.119, 0.988, 0.858)
    )
    single_page = scrollbar_white_ratio < 0.01
    task.log_info(
        f"{page}: 滚动条区域白色像素占比={scrollbar_white_ratio:.2%}，"
        f"是否仅一页卡牌={single_page}"
    )

    max_scrolls = 20
    scroll_count = 0
    while True:
        target_member = task.find_one(
            feature_name=feature_name,
            box=search_box,
            threshold=0.55,
        )
        if target_member:
            task.log_info(
                f"{page}: 找到目标主战员，相似度={target_member.confidence:.4f}"
            )
            return
        if single_page:
            task.log_info(f"{page}: 当前仅一页，未找到目标主战员")
            return
        if _point_is_white(task, 0.982, 0.846, page):
            task.log_info(f"{page}: 已到达底部，未找到目标主战员")
            return
        if scroll_count >= max_scrolls:
            task.log_info(f"{page}: 向下滚动已达到{max_scrolls}次限制")
            return
        _scroll_card_page(
            task,
            scroll_x,
            scroll_y,
            -3,
            page,
            distance=(search_region[3] - search_region[1]) / 4,
        )
        scroll_count += 1


def handle_select_card(task: TriggerTask):
    """统一卡牌选择页面: 在(0.198,0.039)处检测文本，按移除/复制/闪光等关键字匹配配置并选择卡牌。"""
    box = find_box_at_point(task, 0.198, 0.039)
    if not box:
        return False
    m = re.search(r'请选择(\d*)张*.*?(移除|复制|闪光|灵光).*?卡牌', box.name)
    if not m:
        return False
    count_text = m.group(1)
    action = m.group(2)
    count = int(count_text) if count_text else 1
    config_key = _SELECT_CARD_CONFIG_KEYS.get(action)
    if config_key is None:
        return False
    task.log_info(f"检测到卡牌{action}选择，需选择{count}张，配置key={config_key}")

    # 日志打印右下角选牌操作提示
    action_tip = find_box_at_point(task, 0.945, 0.918)
    if action_tip:
        task.log_info(f"右下角选牌操作提示: 「{action_tip.name}」")

    if (
        action in ("移除", "复制", "闪光", "灵光")
        and task.name == "自动卡厄思模式"
    ):
        _scroll_to_target_member_for_card_removal(task)

    result = select_card(task, _get_card_list(task, config_key), count=count, action=action)
    if not result and action in ("闪光", "灵光"):
        skip_box = next(
            (
                b for b in task.all_texts
                if 0.620 <= (b.x + b.width / 2) / task.width <= 0.990
                and 0.883 <= (b.y + b.height / 2) / task.height <= 0.983
                and "跳过" in b.name
            ),
            None,
        )
        if skip_box:
            task.log_info(f"卡牌{action}选择无可用卡牌，点击「跳过」")
            task.click_box(skip_box)
            return True
    return result


def handle_copy_card_choice(task: TriggerTask):
    """复制卡牌选择页面: 按类型特征识别卡牌，并按target标记和复制卡牌列表优先级选择；未命中则返回False交由handle_skip点击跳过。"""
    box = find_box_at_point(task, 0.498, 0.133)
    copy_card_prompt = _get_game_text(task, "请选择要复制的卡牌")
    if not (box and copy_card_prompt in box.name):
        return False

    task.log_info("检测到复制卡牌选择页面")
    active_confirm = _find_active_confirm_box(task)
    if active_confirm:
        task.log_info("复制卡牌选择: 检测到确认按钮已激活（卡牌已选中），直接点击确认避免重复点击取消选中")
        _commit_pending_copy_card(task)
        task.click_box(active_confirm)
        task.sleep(1)
        return True

    cards = recognize_cards(task, page="复制卡牌选择页面")
    priority = [
        str(p).strip()
        for p in (_get_config_value(task, '复制卡牌列表', []) or [])
        if str(p).strip()
    ]

    ns = getattr(task, "node_status", None)
    if isinstance(ns, dict):
        ns["pending_copy_card"] = ""

    # 仅填1张时所有复制事件均允许复制该卡；填2张及以上时按填写次数作为配额限制（不限先后顺序）
    use_quota = len(priority) >= 2
    quota = {}
    copied_counts = ns.get("copied_card_counts", {}) if isinstance(ns, dict) else {}
    if use_quota:
        for name in priority:
            quota[name] = quota.get(name, 0) + 1
        remaining_entries = []
        for name in priority:
            if name not in remaining_entries and copied_counts.get(name, 0) < quota[name]:
                remaining_entries.append(name)
    else:
        remaining_entries = list(priority)

    if use_quota and not remaining_entries:
        task.log_info(f"复制卡牌选择: 本局复制配额已全部完成({copied_counts})，跳过本次复制")
        return False

    target_matches = _match_target_cards(task, cards)
    if remaining_entries:
        for click_position, matched_card in target_matches:
            if not matched_card:
                continue
            matched_pri = next(
                (pri_name for pri_name in remaining_entries if _text_contains(pri_name, matched_card["name"])),
                None,
            )
            if matched_pri:
                task.log_info(
                    f"复制卡牌选择: target卡牌「{matched_card['name']}」命中复制卡牌列表「{matched_pri}」，优先点击位置{click_position}"
                )
                if isinstance(ns, dict):
                    ns["pending_copy_card"] = matched_pri
                _move_and_click(task, *click_position)
                task.sleep(0.5)
                return True
    elif not priority and target_matches:
        click_position = target_matches[0][0]
        task.log_info(
            f"复制卡牌选择: 复制卡牌列表为空，使用target卡牌兜底点击位置{click_position}"
        )
        _move_and_click(task, *click_position)
        task.sleep(0.5)
        return True

    for pri_name in remaining_entries:
        for card in cards:
            if card["name"] and _text_contains(pri_name, card["name"]):
                quota_info = (
                    f"，已复制={copied_counts.get(pri_name, 0)}/{quota[pri_name]}"
                    if use_quota
                    else ""
                )
                task.log_info(
                    f"复制卡牌选择: 按优先级选择「{card['name']}」(匹配「{pri_name}」{quota_info})"
                )
                if isinstance(ns, dict):
                    ns["pending_copy_card"] = pri_name
                _move_and_click(task, card["x"], card["y"])
                task.sleep(0.5)
                return True

    task.log_info("复制卡牌选择: 未命中任何剩余可复制优先级，return False")
    return False


def handle_copy_member(task: TriggerTask):
    """选择要复制卡牌的主战员页面。"""
    box = find_box_at_point(task, 0.502, 0.932)
    copy_member_prompt = _get_game_text(task, "选择要复制卡牌的主战员")
    if not (box and copy_member_prompt in box.name):
        return False

    task.log_info("检测到卡牌复制主战员选择事件，进行相应操作")

    confirm_box = task.box_of_screen(0.145, 0.044, 0.856, 0.214)
    click_positions = [(0.228, 0.510), (0.504, 0.504), (0.755, 0.508)]
    click_positions = _prioritize_target_member_click(
        task, click_positions, (0.173, 0.232, 0.858, 0.508)
    )

    for i, (cx, cy) in enumerate(click_positions):
        task.log_info(f"点击位置({cx}, {cy})")
        _move_and_click(task, cx, cy)
        task.sleep(0.5)

        feature = task.wait_feature("copymemberconfirm", box=confirm_box, time_out=2)
        if feature:
            task.log_info(f"点击位置({cx}, {cy})后成功找到copymemberconfirm")
            return True
        else:
            task.log_info(f"点击位置({cx}, {cy})后未找到copymemberconfirm，继续尝试")

    task.log_info("所有尝试均未找到copymemberconfirm")
    return True


def handle_convert_card(task: TriggerTask):
    """转换卡牌页面: 跳过转换。"""
    box = find_box_at_point(task, 0.226, 0.046)
    if box and _get_game_text(task, '转换的卡牌') in box.name:
        task.log_info("检测到卡牌转换选择，进行跳过操作")
        _move_and_click(task, 0.776, 0.926)
        task.sleep(0.5)
        _move_and_click(task, 0.661, 0.632)
        return True
    return False


def handle_negotiation(task: TriggerTask):
    """谈判失败页面: 点击下一步跳过。"""
    title = find_box_at_point(task, 0.498, 0.683)
    if title and title.name in "失败":
        task.log_info("检测到掷骰子失败，跳过掷骰子")
        _move_and_click(task, 0.665, 0.899)
        return True
    return False


def handle_continue(task: TriggerTask):
    """通用"继续"按钮。"""
    continue_region = (0.459, 0.858, 0.992, 0.988)
    continue_text = _get_game_text(task, '继续')
    box = next(
        (
            text_box
            for text_box in task.all_texts
            if _clean_match(text_box.name, continue_text)
            and continue_region[0]
            <= (text_box.x + text_box.width / 2) / task.width
            <= continue_region[2]
            and continue_region[1]
            <= (text_box.y + text_box.height / 2) / task.height
            <= continue_region[3]
        ),
        None,
    )
    if box:
        task.log_info("检测到下一步操作，点击继续")
        task.click_box(box)
        task.sleep(1)
        return True
    return False


def handle_confirm(task: TriggerTask):
    """通用"确认"按钮。"""
    box = _find_confirm_box(task)
    if box:
        if is_button_active(task, box):
            task.log_info("检测到确认操作，点击确认")
            _commit_pending_copy_card(task)
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("确认按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_convert(task: TriggerTask):
    """通用"转换"按钮: 按钮激活则点击转换，未激活则点击跳过(0.776,0.926)。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _clean_match(box.name, "转换"):
        if is_button_active(task, box):
            task.log_info("检测到转换按钮，点击转换")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("转换按钮未激活（灰色），点击跳过")
            _move_and_click(task, 0.776, 0.926)
            task.sleep(1)
            return True
    return False

def handle_remove(task: TriggerTask):
    """通用"移除"按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _clean_match(box.name, "移除"):
        if is_button_active(task, box):
            task.log_info("检测到移除操作，点击移除")
            task.click_box(box)
            removed_count = max(
                1,
                getattr(task, "_pending_removed_card_count", 0),
            )
            _record_removed_cards(task, removed_count)
            task._pending_removed_card_count = 0
            task.sleep(1)
            return True
        else:
            task.log_info("移除按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_three_choice_card_remove(task: TriggerTask):
    """三选一卡牌移除页面：点击指定区域内已激活的“移除”按钮。"""
    region = (0.507, 0.889, 0.740, 0.967)
    remove_box = next(
        (
            box for box in task.all_texts
            if region[0] <= (box.x + box.width / 2) / task.width <= region[2]
            and region[1] <= (box.y + box.height / 2) / task.height <= region[3]
            and box.name == "移除"
        ),
        None,
    )
    if not remove_box:
        return False
    if not is_button_active(task, remove_box):
        task.log_info("三选一卡牌移除页面的移除按钮未激活（灰色），跳过点击")
        return False

    task.log_info("检测到三选一卡牌移除页面，点击移除")
    task.click_box(remove_box)
    _record_removed_cards(task, 1)
    task._pending_removed_card_count = 0
    return True

def handle_flash(task: TriggerTask):
    """通用"闪光"按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _get_game_text(task, '闪光') in box.name:
        if is_button_active(task, box):
            task.log_info("检测到闪光操作，点击闪光")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("闪光按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_reflash(task: TriggerTask):
    """通用"重新闪光"按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _get_game_text(task, '重新闪光') in box.name:
        if is_button_active(task, box):
            task.log_info("检测到重新闪光操作，点击重新闪光")
            task.click_box(box)
            task.sleep(2)
            return True
        else:
            task.log_info("重新闪光按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_grant_flash(task: TriggerTask):
    """通用"赋予闪光"按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _clean_match(box.name, "赋予闪光"):
        if is_button_active(task, box):
            task.log_info("检测到赋予闪光操作，点击赋予闪光")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("赋予闪光按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_copy(task: TriggerTask):
    """通用"复制"按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _clean_match(box.name, "复制"):
        if is_button_active(task, box):
            task.log_info("检测到复制操作，点击复制")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("复制按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_enter(task: TriggerTask):
    """通用"进入"按钮。"""
    enter_region = (0.017, 0.771, 0.996, 0.992)
    box = next(
        (
            text_box
            for text_box in task.all_texts
            if _clean_match(text_box.name, "进入")
            and enter_region[0]
            <= (text_box.x + text_box.width / 2) / task.width
            <= enter_region[2]
            and enter_region[1]
            <= (text_box.y + text_box.height / 2) / task.height
            <= enter_region[3]
        ),
        None,
    )
    if box:
        task.log_info("检测到进入按钮，点击进入")
        task.click_box(box)
        reset_mission_status(task)
        task.sleep(1)
        return True
    return False

def handle_equipment_recast(task: TriggerTask):
    """装备重铸页面: 点击确认重铸。"""
    box = find_box_at_point(task, 0.501, 0.128)
    if box and _get_game_text(task, '装备重铸') in box.name:
        task.log_info("检测到装备重铸页面，点击跳过")
        _move_and_click(task, 0.749, 0.932)
        task.sleep(1)
        return True
    return False


def handle_event_task(task: TriggerTask):
    """事件任务页面: 识别事件选项特征和描述，按任务优先级选择推进。"""
    bottom_box = find_box_at_point(task, 0.516, 0.971)
    if bottom_box and re.search(r'\d+/\d+', bottom_box.name):
        return False
    data_collected_box = find_box_at_point(task, 0.505, 0.111)
    if data_collected_box and _get_game_text(task, '存储数据收集完成') in data_collected_box.name:
        return False
    if _get_game_text(task, "存储数据") in _get_region_text(task, (0.111, 0.103, 0.338, 0.243)):
        return False

    rewards = task.find_feature(
        feature_name=["taskreward", "task_reward2", "taskreward3"],
        box=task.box_of_screen(0.434, 0.292, 0.979, 0.688),
    )
    if not rewards:
        rewards = task.find_feature(
            feature_name=["treasure2", "treasure3"],
            box=task.box_of_screen(0.350, 0.250, 0.950, 0.700),
            threshold=0.75,
        )
    if rewards:
        reward = rewards[0]
        cx = (reward.x + reward.width / 2) / task.width
        cy = (reward.y + reward.height / 2) / task.height
        if 0.350 <= cx <= 0.950 and 0.250 <= cy <= 0.700:
            task.log_info("检测到任务奖励图标，优先点击")
            _move_and_click(task, cx, cy)
            return True

    tasks_info = recognize_event_options(task, page="事件任务页面")
    if not tasks_info:
        return False

    selectable_tasks = []
    for task_info in tasks_info:
        event_x = task_info["x"]
        event_y = task_info["y"]
        forbidden_region = (
            max(0.0, event_x - 0.131),
            max(0.0, event_y - 0.257),
            min(1.0, event_x - 0.090),
            min(1.0, event_y - 0.189),
        )
        forbidden_feature = task.find_one(
            feature_name="forbidden_event",
            box=task.box_of_screen(*forbidden_region),
        )
        if forbidden_feature:
            task.log_info(
                f"事件选项已被禁止，过滤描述「{task_info['description']}」，"
                f"forbidden_event相似度={forbidden_feature.confidence:.4f}"
            )
            continue
        selectable_tasks.append(task_info)
    tasks_info = selectable_tasks
    if not tasks_info:
        task.log_info("事件任务页面的所有选项均被禁止，跳过本次选择")
        return False

    check_region = task.box_of_screen(0.396, 0.286, 0.960, 0.718)
    check_features = [
        feature
        for feature_name in ("check", "check2")
        if (feature := task.find_one(feature_name=feature_name, box=check_region))
    ]
    check_feature = max(
        check_features,
        key=lambda feature: feature.confidence,
        default=None,
    )
    if check_feature:
        task.log_info(
            f"事件任务页面检测到check特征，相似度={check_feature.confidence:.4f}，优先点击"
        )
        task.click_box(check_feature)
        task.sleep(1)
        return True

    def click_event_option(event_task):
        left, top, right, bottom = event_task["description_region"]
        description_x = (left + right) / 2
        description_y = (top + bottom) / 2
        task._last_change_time = time.time()
        _move_and_click(task, description_x, description_y)
        task._last_change_time = time.time()

    # 「精密加工记忆 / 雕琢记忆」事件：未进入过时优先进入雕琢记忆；进入过且出来后持续选择离开（需两次点击确认）结束事件
    event_status = getattr(task, "node_status", {})
    if event_status.get("precision_memory_visited"):
        leave_task = next(
            (
                task_info
                for task_info in tasks_info
                if any(
                    kw in task_info["description"]
                    for kw in ("就此离开", "离开", "事件结束")
                )
            ),
            None,
        )
        if leave_task is not None:
            task.log_info("已进入过精密加工记忆/雕琢记忆，选择「离开」结束事件")
            click_event_option(leave_task)
            task.sleep(1)
            return True
    else:
        sculpt_task = next(
            (
                task_info
                for task_info in tasks_info
                if any(
                    kw in task_info["description"]
                    for kw in ("雕琢记忆", "记忆雕琢", "精密加工")
                )
            ),
            None,
        )
        if sculpt_task is not None:
            task.log_info(
                f"尚未进入过精密加工记忆，优先选择「{sculpt_task['description']}」"
            )
            click_event_option(sculpt_task)
            task.sleep(1)
            return True

    def handle_initial_node_task(description_keyword, purpose):
        """初始节点按描述选择任务；未找到目标描述时点击ESC重新开始。"""
        matched_task = next(
            (
                task_info
                for task_info in tasks_info
                if description_keyword in task_info["description"]
            ),
            None,
        )
        if matched_task:
            task.log_info(
                f"{purpose}：选择包含“{description_keyword}”的事件任务"
            )
            click_event_option(matched_task)
        else:
            task.log_info(
                f"{purpose}：未找到包含“{description_keyword}”的事件任务，"
                "点击ESC重新开始"
            )
            _move_and_click(task, 0.959, 0.053)
        task.sleep(1)
        return True

    # 检查任务区域中是否有 treasure、treasure2、treasure3、memoryshards、data_of_light 或 eyes 特征
    treasure_box = task.box_of_screen(0.084, 0.121, 0.991, 0.762)
    reward_features = task.find_feature(
        feature_name=["treasure", "treasure2", "treasure3", "memoryshards", "data_of_light", "eyes"],
        box=treasure_box,
        threshold=0.7,
    )
    if reward_features:
        task.log_info(f"检测到事件任务区域中有{reward_features[0].name}特征，优先点击")
        reward_feature = reward_features[0]
        task._last_change_time = time.time()
        _move_and_click(
            task,
            (reward_feature.x + reward_feature.width / 2) / task.width,
            (reward_feature.y + reward_feature.height / 2) / task.height,
        )
        task.sleep(2)
        task._last_change_time = time.time()
        return True

    upper_event_task = next(
        (task_info for task_info in tasks_info if task_info["y"] < 0.925),
        None,
    )
    if upper_event_task is not None:
        task.log_info(
            f"检测到Y坐标小于0.925的任务，立即选择: {upper_event_task['description']}"
        )
        click_event_option(upper_event_task)
        task.sleep(1)
        return True

    initial_card_name = _get_config_value(task, "刷初始卡牌", "")
    initial_card_name = initial_card_name.strip() if isinstance(initial_card_name, str) else ""
    node_status = getattr(task, "node_status", {})
    is_initial_node = (
        node_status.get("pass_final_boss_count", 0) == 0
        and node_status.get("node_count", 0) == 0
    )
    reroll_empty_deck = _get_config_value(task, "刷空档", False)
    if initial_card_name and reroll_empty_deck is True and is_initial_node:
        task.log_info(
            "“刷初始卡牌”和“刷空档”不能同时进行，"
            "本轮优先执行“刷初始卡牌”"
        )
    if initial_card_name and is_initial_node:
        return handle_initial_node_task(
            "传说卡牌",
            f"刷初始卡牌「{initial_card_name}」",
        )

    if reroll_empty_deck is True and is_initial_node:
        return handle_initial_node_task("移除2张", "刷空档")

    # 读取拉黑任务列表
    blacklist = _get_config_value(task, '拉黑任务', ["咒术卡牌"])
    blacklist = list(blacklist) if isinstance(blacklist, (list, tuple)) else []
    if blacklist:
        # 过滤掉描述包含拉黑关键词的任务
        filtered_tasks = [
            t for t in tasks_info
            if not any(is_subsequence(bk, t['description']) for bk in blacklist)
        ]
        if len(filtered_tasks) < len(tasks_info):
            task.log_info(f"拉黑任务关键词: {blacklist}，过滤前{len(tasks_info)}个，过滤后{len(filtered_tasks)}个")
            for t in tasks_info:
                if t not in filtered_tasks:
                    task.log_info(f"  已拉黑: 描述: {t['description']}")
        # 如果全部被拉黑，兜底用原列表
        if not filtered_tasks:
            task.log_info("所有任务均被拉黑，兜底使用原列表")
            filtered_tasks = tasks_info
        tasks_info = filtered_tasks

    equipment_priority = []
    for slot in range(1, 4):
        equipment_priority.extend(
            _get_card_list(task, f"装备{slot}号位优先级")
        )
    priority = [
        *equipment_priority,
        *_get_card_list(task, "任务优先级"),
    ]
    chosen = None
    for keyword in priority:
        variants = _equipment_name_variants(keyword) or [keyword]
        for t in tasks_info:
            if any(is_subsequence(variant, t['description']) for variant in variants):
                chosen = t
                task.log_info(f"优先选择「{keyword}」-> 描述: {t['description']}")
                break
        if chosen is not None:
            break

    if chosen is None and task.name == "自动卡厄思模式":
        attack_event_features = task.find_feature(
            feature_name="attack_event",
            threshold=0.95,
        ) or []
        if attack_event_features:
            attack_event = max(
                attack_event_features,
                key=lambda feature: feature.confidence,
            )
            task.log_info(
                f"未命中任务优先级，检测到attack_event特征，"
                f"相似度={attack_event.confidence:.4f}，点击进入战斗任务"
            )
            task.click_box(attack_event)
            task.sleep(1)
            return True

    if chosen is None:
        chosen = random.choice(tasks_info)
        task.log_info(
            f"未命中优先级描述，从{len(tasks_info)}个可选任务中随机选择: "
            f"{chosen['description']}"
        )

    click_event_option(chosen)
    task.sleep(1)
    return True


def handle_route_selection(task: TriggerTask):
    """路线选择页面: 识别节点类型，按优先级排序后依次点击所有节点，每次间隔1秒。
    同时负责节点计数：离开路线页面时 node_count +1。"""
    position_box = task.box_of_screen(0.335, 0.568, 0.453, 0.751)
    position_feature = task.find_feature(feature_name="position", box=position_box)
    cant_receive = find_box_at_point(task, 0.186, 0.850)
    is_route_page = position_feature or (cant_receive and "无法接收到梦境号" in cant_receive.name)

    # 如果当前页面不是路线选择页面，但 enter_new_node 为 True（刚离开路线页面），计数+1
    if not is_route_page:
        if hasattr(task, 'node_status') and task.node_status.get('enter_new_node', False):
            task.node_status['enter_new_node'] = False
            task.node_status['node_count'] += 1
            task.node_status['precision_memory_visited'] = False
            task.node_status['memory_process_done'] = False
            task.log_info(f"离开路线选择页面，当前节点计数: {task.node_status['node_count']}")
            _save_chaos_run_state(task)
        return False

    # 是路线选择页面，标记进入新节点
    if hasattr(task, 'node_status'):
        if task.node_status.get('memory_escape_pending', False):
            task._force_delete_archive_no_engraving = True
            task.log_info("路线选择页面：因未刷到指定记忆卡牌，点击右上角菜单按钮执行退出并强制删档重来")
            _move_and_click(task, 0.959, 0.053)
            task.sleep(1.5)
            return True
        if (
            not task.node_status.get('first_checkpoint_checked', False)
            and task.node_status.get('node_type') == "结算"
        ):
            task.node_status['first_checkpoint_checked'] = True
            _save_chaos_run_state(task)
            if task.node_status.get('octopus_weapon_missed', False):
                task._force_delete_archive_no_engraving = True
                task.log_info(
                    "第1层检查点（结算节点）已完成且本局刷出的章鱼武器未命中「指定章鱼武器」，点击右上角菜单按钮执行强制删档重来"
                )
                _move_and_click(task, 0.959, 0.053)
                task.sleep(1.5)
                return True
        if (
            task.node_status.get('first_checkpoint_checked', False)
            and task.node_status.get('octopus_weapon_missed', False)
        ):
            task._force_delete_archive_no_engraving = True
            task.log_info(
                "已过第1层检查点且刷出的章鱼武器未命中「指定章鱼武器」，点击右上角菜单按钮直接退出并强制删档重来"
            )
            _move_and_click(task, 0.959, 0.053)
            task.sleep(1.5)
            return True
        task.node_status['enter_new_node'] = True

    task.log_info("检测到路线选择页面，按优先级依次点击节点")

    # 更新节点状态：进入路线选择页面时 flash_or_rest 置为 True
    if hasattr(task, 'node_status'):
        task.node_status['flash_or_rest'] = True
        task.log_info("检测到路线选择页面，更新 node_status['flash_or_rest']=True")
        # 检查"进入商店"配置，若为 True 则同时更新 shop 状态
        if _get_config_value(task, '进入商店', False):
            task.node_status['shop'] = True
            task.log_info(f"进入商店配置为True，更新 node_status['shop']=True")
    task.sleep(1)

    route_box = task.box_of_screen(0.656, 0.053, 0.977, 0.908)
    node_feature_types = {
        "safezone": "休息",
        "enemy": "小怪",
        "elite": "精英",
        "event": "事件",
        "settlement": "结算",
    }
    def _scan_route_nodes():
        scanned = []
        for feature_name, node_type in node_feature_types.items():
            for feature_box in task.find_feature(feature_name=feature_name, box=route_box):
                scanned.append({
                    "feature_name": feature_name,
                    "node_type": node_type,
                    "box": feature_box,
                    "special_features": [],
                })
        return scanned

    nodes = _scan_route_nodes()
    if not nodes:
        # 路线页面刚切入或动画未稳定时偶发漏检普通节点，等待 0.5 秒复检一次避免误判为 Boss
        task.sleep(0.5)
        nodes = _scan_route_nodes()

    if nodes and hasattr(task, 'node_status') and task.node_status.get('reach_final_boss', False):
        task.node_status['reach_final_boss'] = False
        task.log_info("检测到普通路线节点，清除残留的 reach_final_boss=True 标记")

    # 找不到任何普通节点类型特征时，当前路线节点即为boss。
    if not nodes:
        current_layer = task.node_status.get('pass_final_boss_count', 0) if hasattr(task, 'node_status') else 0
        if current_layer >= 1:
            if _get_config_value(task, '不毕业不换图', False) is True:
                graduated, reason = _check_graduation_before_final_boss(task)
                if not graduated:
                    task._force_delete_archive_no_engraving = True
                    task.log_info(
                        f"第2层最终Boss前（最后一个休息点后）触发「不毕业不换图」：{reason}，退出并强制删档重来"
                    )
                    _move_and_click(task, 0.959, 0.053)
                    task.sleep(1.5)
                    return True
            elif _is_engraving_farm_enabled(task):
                try:
                    min_engravings = int(_get_config_value(task, '最终战前已命中词条至少为多少', 0))
                except (TypeError, ValueError):
                    min_engravings = 0
                if min_engravings > 0:
                    matched_count = _count_matched_engravings(task)
                    if matched_count < min_engravings:
                        task._force_delete_archive_no_engraving = True
                        task.log_info(
                            f"第2层最终Boss前（最后一个休息点后）已命中刻印词条数={matched_count} < 要求{min_engravings}，"
                            "退出并删档重来"
                        )
                        _move_and_click(task, 0.959, 0.053)
                        task.sleep(1.5)
                        return True
            octopus_targets = _get_specified_octopus_weapons(task)
            if octopus_targets:
                current_equips = _equipment_state(task).get("names", ["", "", ""])
                has_target_octopus = any(
                    name and _match_equipment_name(name, octopus_targets)[0] is not None
                    for name in current_equips
                )
                if not has_target_octopus:
                    task._force_delete_archive_no_engraving = True
                    task.log_info(
                        f"第2层最终Boss前（最后一个休息点后）未获得指定章鱼武器 {octopus_targets}"
                        f"（当前装备={current_equips}），退出并强制删档重来"
                    )
                    _move_and_click(task, 0.959, 0.053)
                    task.sleep(1.5)
                    return True
        task.log_info("检测到最终boss节点，点击进入")
        if hasattr(task, 'node_status'):
            task.node_status['reach_final_boss'] = True
            task.node_status['node_type'] = "boss"

        # 检查"第几层boss前自动暂停"配置
        pause_config = _get_config_value(task, '第几层boss前自动暂停', "不暂停")
        if pause_config != "不暂停":
            try:
                pause_layer = int(pause_config)
                current_layer = task.node_status.get('pass_final_boss_count', 0)
                if pause_layer - 1 == current_layer:
                    task.log_info(f"配置在第{pause_layer}层boss前暂停（当前已通过{current_layer}层），暂停工具")
                    from ok import og
                    og.executor.pause()
                    task.sleep(5)
                    return True
            except (ValueError, TypeError):
                pass

        _move_and_click(task, 0.815, 0.492)
        task.sleep(2)
        return True

    def relative_center(box):
        return (
            (box.x + box.width / 2) / task.width,
            (box.y + box.height / 2) / task.height,
        )

    # 特殊特征优先级：负数高于普通节点，正数低于普通节点。
    special_feature_priorities = {
        "shop": -1,
        "kalei": -1,
        "seal": -1,
        "hard": 1,
    }

    # 每个特殊特征只归属到距离最近的一个节点类型特征。
    for special_name in special_feature_priorities:
        for special_box in task.find_feature(feature_name=special_name, box=route_box):
            special_x, special_y = relative_center(special_box)
            nearest_node = min(
                nodes,
                key=lambda node: (
                    (relative_center(node["box"])[0] - special_x) ** 2
                    + (relative_center(node["box"])[1] - special_y) ** 2
                ),
            )
            nearest_node["special_features"].append(special_name)
            task.log_info(
                f"特殊特征「{special_name}」分配给"
                f"「{nearest_node['node_type']}」节点"
            )

    priority = _get_route_priority(task)
    task.log_info(f"路线优先级配置: {priority}")
    task.log_info(
        f"识别到的路线节点: "
        f"{[(node['node_type'], node['special_features']) for node in nodes]}"
    )

    priority_index = {node_type: index for index, node_type in enumerate(priority)}

    def sort_key(node):
        # 商店节点是固定最高优先级，不受用户配置的节点类型顺序影响。
        shop_priority = 0 if "shop" in node["special_features"] else 1
        if node["node_type"] == "结算":
            type_priority = len(priority) + 1
        else:
            type_priority = priority_index.get(node["node_type"], len(priority))
        special_priority = min(
            (special_feature_priorities[name] for name in node["special_features"]),
            default=0,
        )
        center_x, center_y = relative_center(node["box"])
        return shop_priority, type_priority, special_priority, center_y, center_x

    # 先根据左下角小地图的完整连通关系规划路线，再用右侧当前可点击节点
    # 校验规划结果。两边识别不一致时，使用当前节点识别结果兜底。
    map_info = recognize_map_connections(task)
    route_plan = find_best_map_route_by_priority(map_info, priority)
    visible_nodes = sorted(nodes, key=lambda item: relative_center(item["box"])[1])
    node = None
    if route_plan and route_plan["next_row"] is not None:
        planned_index = route_plan["next_row"] - 1
        if 0 <= planned_index < len(visible_nodes):
            planned_node = visible_nodes[planned_index]
            expected_specials = {
                name.removesuffix("_in_map")
                for name in route_plan["next_special_features"]
            }
            actual_specials = set(planned_node["special_features"])
            type_matches = (
                planned_node["node_type"] == route_plan["next_node_type"]
            )
            specials_match = actual_specials == expected_specials
            task.log_info(
                f"小地图规划路线={route_plan['route']}，"
                f"下一列第{route_plan['next_row']}个节点，"
                f"预计={route_plan['next_node_type']}+{sorted(expected_specials)}，"
                f"当前节点识别={planned_node['node_type']}+{sorted(actual_specials)}"
            )
            if type_matches and specials_match:
                node = planned_node
                task.log_info("小地图规划与当前节点识别一致，按规划结果进入")
            else:
                task.log_info(
                    "小地图规划与当前节点识别不一致，"
                    "改用当前节点的路线优先级兜底选择"
                )
        else:
            task.log_info(
                f"小地图规划要求进入下一列第{route_plan['next_row']}个节点，"
                f"但当前仅识别到{len(visible_nodes)}个节点，改用优先级兜底"
            )
    else:
        if (map_info and map_info.get("nodes")) or len(visible_nodes) > 1:
            task.log_info("小地图路线规划失败，改用当前节点的路线优先级兜底")

    if node is None:
        node = sorted(nodes, key=sort_key)[0]

    # 更新 node_type 为最优先的节点类型
    if hasattr(task, 'node_status'):
        task.node_status['node_type'] = node["node_type"]
        task.log_info(f"更新 node_type 为「{node['node_type']}」")

    center_x, center_y = relative_center(node["box"])
    click_x = center_x - 0.095
    click_y = center_y - 0.0065
    task.log_info(
        f"点击{node['node_type']}节点"
        f"（特殊特征: {node['special_features']}，位置: {click_x:.3f}, {click_y:.3f}）"
    )
    _move_and_click(task, click_x, click_y)

    task.sleep(2)

    return True


def handle_obtain_reward(task: TriggerTask):
    """获得奖励页面: 点击领取。若此时 reach_final_boss 为 True，说明已通关关底boss，过层+1并重置层状态。"""
    box = find_box_at_point(task, 0.924, 0.922)
    if box and _clean_match(box.name, "获得"):
        task.log_info("检测到获得奖励页面，点击领取")
        task.click_box(box)
        task.sleep(1)
        return True
    return False


def handle_leave(task: TriggerTask):
    """离开按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _clean_match(box.name, "离开"):
        if is_button_active(task, box):
            task.log_info("检测到离开按钮，点击离开")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("离开按钮未激活（灰色），跳过点击")
            return False
    return False
def handle_next_step(task: TriggerTask):
    """通用"下一步"按钮: 在区域(0.833,0.885,0.954,0.957)内检测文本，编辑距离<=2即匹配。"""
    x1, y1, x2, y2 = 0.833, 0.885, 0.954, 0.957
    for b in task.all_texts:
        cx = (b.x + b.width / 2) / task.width
        cy = (b.y + b.height / 2) / task.height
        if x1 <= cx <= x2 and y1 <= cy <= y2:
            if _edit_distance(b.name, "下一步", max_dist=2):
                task.log_info(f"检测到下一步按钮「{b.name}」，点击")
                task.click_box(b)
                task.sleep(1)
                return True
    return False


def handle_craft(task: TriggerTask):
    """合成按钮。"""
    box = find_box_at_point(task, 0.938, 0.903)
    if box and _clean_match(box.name, "合成"):
        if is_button_active(task, box):
            task.log_info("检测到合成按钮，点击合成")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("合成按钮未激活（灰色），跳过点击")
            return False
    return False

def handle_select(task: TriggerTask):
    """通用"选择"按钮。"""
    box = find_box_at_point(task, 0.945, 0.918)
    if box and _clean_match(box.name, "选择"):
        if is_button_active(task, box):
            task.log_info("检测到选择按钮，点击选择")
            task.click_box(box)
            task.sleep(1)
            return True
        else:
            task.log_info("选择按钮未激活（灰色），跳过点击")
            return False
    return False


def _find_rest_feature(task: TriggerTask):
    """在休息区域查找rest特征，命中时输出置信度。"""
    search_box = task.box_of_screen(0.157, 0.503, 0.467, 0.863)
    rest_feature = task.find_one(feature_name="rest", box=search_box)
    if rest_feature:
        task.log_info(f"检测到rest特征，匹配置信度: {rest_feature.confidence:.2%}")
    return rest_feature


def _wait_for_rest_confirm(task: TriggerTask):
    """等待休息操作后的确认按钮出现。"""
    confirm_boxes = task.wait_ocr(
        0.170, 0.554, to_x=0.855, to_y=0.769,
        match=re.compile(r"确认|確認|确定|確定"), time_out=2,
    )
    if not confirm_boxes:
        task.log_info("等待休息确认按钮超时")
        return False
    return True


def handle_rest(task: TriggerTask):
    """休息界面: 优先训练开启时只执行训练；否则根据血量、信用点和冥想状态选择休息或冥想。"""
    special_flash = task.find_one(
        feature_name=["special_flash_luosi", "special_flash_luosi2", "special_flash_luosi3"],
        box=task.box_of_screen(0.219, 0.208, 0.786, 0.814),
    )
    if special_flash:
        _move_and_click(
            task,
            (special_flash.x + special_flash.width / 2) / task.width,
            (special_flash.y + special_flash.height / 2) / task.height,
        )
        task.sleep(1)
        return True

    rest_feature = _find_rest_feature(task)
    free_text = _get_region_text(task, (0.154, 0.602, 0.359, 0.847))
    flash_or_rest = (
        hasattr(task, 'node_status')
        and task.node_status.get('flash_or_rest', False)
    )
    meditation_region = (0.671, 0.433, 0.945, 0.801)
    meditate_feature = task.find_one(
        feature_name="meditate",
        box=task.box_of_screen(*meditation_region),
    )
    shop_box = find_box_at_point(task, 0.360, 0.138)
    is_rest_page = bool(
        rest_feature
        or meditate_feature
        or (shop_box and "德朗商店" in shop_box.name)
    )

    if _get_config_value(task, "优先训练", False) is True:
        if flash_or_rest and is_rest_page:
            train_region = (0.70, 0.16, 0.97, 0.46)
            train_box = next(
                (
                    text_box for text_box in task.all_texts
                    if train_region[0] <= (text_box.x + text_box.width / 2) / task.width <= train_region[2]
                    and train_region[1] <= (text_box.y + text_box.height / 2) / task.height <= train_region[3]
                    and "训练" in text_box.name
                ),
                None,
            )
            if train_box:
                task.log_info("优先训练已开启，检测到训练按钮，点击训练")
                task.click_box(train_box)
                if not _wait_for_rest_confirm(task):
                    return True
                task.node_status['flash_or_rest'] = False
                return True
        if shop_box and "德朗商店" in shop_box.name and hasattr(task, 'node_status') and task.node_status.get('shop', False):
            task.log_info("检测到德朗商店，且 node_status['shop']=True，进入商店")
            task.click_box(shop_box)
            task.sleep(2)
            return True
        return False

    can_rest = bool(rest_feature and "免费" in free_text and flash_or_rest)
    meditation_cost_boxes = [
        text_box for text_box in task.all_texts
        if re.fullmatch(r"\d+", text_box.name.strip())
        and meditation_region[0] <= (text_box.x + text_box.width / 2) / task.width <= meditation_region[2]
        and meditation_region[1] <= (text_box.y + text_box.height / 2) / task.height <= meditation_region[3]
    ]
    if meditate_feature and meditation_cost_boxes:
        feature_center = (
            meditate_feature.x + meditate_feature.width / 2,
            meditate_feature.y + meditate_feature.height / 2,
        )
        meditation_cost_box = min(
            meditation_cost_boxes,
            key=lambda text_box: (
                (text_box.x + text_box.width / 2 - feature_center[0]) ** 2
                + (text_box.y + text_box.height / 2 - feature_center[1]) ** 2
            ),
        )
        meditation_cost = int(meditation_cost_box.name.strip())
    else:
        meditation_cost = None

    meditation_state = _member_deck_state(task).get("冥想", {})
    has_pending_meditation = (
        isinstance(meditation_state, dict)
        and any(value is True for value in meditation_state.values())
    )
    current_credit = _get_current_credit(task)
    meditation_credit_threshold = _get_config_value(
        task, "多少信用点以上冥想", 300,
    )
    try:
        meditation_credit_threshold = int(meditation_credit_threshold)
    except (TypeError, ValueError):
        meditation_credit_threshold = 300
    can_meditate = bool(
        flash_or_rest
        and meditate_feature
        and meditation_cost is not None
        and has_pending_meditation
        and current_credit > meditation_credit_threshold
        and current_credit > meditation_cost
    )

    if can_rest and can_meditate:
        hp_percent = _get_current_hp_percent(task)
        choose_rest = hp_percent is not False and hp_percent < 50
        task.log_info(
            f"休息与冥想均可用，当前血量="
            f"{hp_percent if hp_percent is not False else '未识别'}%，"
            f"选择{'休息' if choose_rest else '冥想'}"
        )
    else:
        choose_rest = can_rest

    if choose_rest:
        task.log_info("检测到休息界面，点击休息")
        task.move_relative(
            (rest_feature.x + rest_feature.width / 2) / task.width,
            (rest_feature.y + rest_feature.height / 2) / task.height,
        )
        task.click_box(rest_feature)
        if not _wait_for_rest_confirm(task):
            return True
        task.node_status['flash_or_rest'] = False
        return True

    if can_meditate:
        pending_cards = [
            name for name, pending in meditation_state.items() if pending is True
        ]
        task.log_info(
            f"检测到可冥想卡牌{pending_cards}，当前信用点={current_credit}，"
            f"冥想费用={meditation_cost}，点击冥想"
        )
        task.click_box(meditate_feature)
        if not _wait_for_rest_confirm(task):
            return True
        task.node_status['flash_or_rest'] = False
        _save_chaos_run_state(task)
        return True

    if rest_feature and "免费" not in free_text:
        task.log_info("检测到rest特征，但休息区域未找到「免费」，跳过点击休息")

    # 检测是否需要进入德朗商店
    shop_box = find_box_at_point(task, 0.360, 0.138)
    if shop_box and "德朗商店" in shop_box.name and hasattr(task, 'node_status') and task.node_status.get('shop', False):
        task.log_info("检测到德朗商店，且 node_status['shop']=True，进入商店")
        task.click_box(shop_box)
        task.sleep(2)
        return True
    return False


def handle_shop(task: TriggerTask):
    """德朗商店: 优先移除卡牌，其次按配置购买卡牌或装备，最后尝试免费或付费刷新。"""
    box = find_box_at_point(task, 0.729, 0.261)
    soldout = find_box_at_point(task, 0.727, 0.286)
    if (box and "移除卡牌" in box.name) or (soldout and "售" in soldout.name):
        task.log_info("handle_shop: 通过页面判定（移除卡牌或售罄）")
        if soldout and "售" in soldout.name:
            task.log_info(f"德朗商店: 移除卡牌已售罄")
            task.node_status['shop'] = False
        else:
            current_credit = _get_current_credit(task)
            removed_card_count = task.node_status.get("removed_card_count", 0)
            task.log_info(f"handle_shop: 当前信用点={current_credit}")
            cost_box = find_box_at_point(task, 0.724, 0.319)
            task.log_info(f"handle_shop: 0.724,0.319处费用文本='{cost_box.name if cost_box else None}'")
            remove_card_list = _get_card_list(task, "移除卡牌列表")
            if not remove_card_list and not task.node_status.get("remove_list_exhausted", False):
                task.node_status["remove_list_exhausted"] = True
                _save_chaos_run_state(task)
            if task.node_status.get("remove_list_exhausted", False):
                task.log_info("德朗商店: 移除卡牌列表已清空或为空，跳过商店金币移除卡牌")
            elif cost_box and cost_box.name.isdigit():
                cost = int(cost_box.name)
                if removed_card_count >= 5:
                    task.log_info(
                        f"本局已移除{removed_card_count}张卡牌，"
                        "达到5张上限，不再使用信用点移除卡牌"
                    )
                elif cost <= current_credit and task.node_status['shop'] is True:
                    task.log_info(f"德朗商店: 移除卡牌需{cost}信用点，当前{current_credit}，足够，点击移除")
                    task._shop_remove_pending = True
                    task.click_box(box)
                    task.sleep(1)
                    task.node_status['shop'] = False
                    return True
                else:
                    task.log_info(f"德朗商店: 移除卡牌需{cost}信用点，当前{current_credit}，不足，继续挑选其他商品")
            else:
                task.log_info("handle_shop: 移除卡牌费用读取失败，继续挑选其他商品")
            task.node_status['shop'] = False

        current_credit = _get_current_credit(task)
        task.log_info(f"德朗商店挑选商品: 当前信用点={current_credit}")
        credit_icons = sorted(
        task.find_feature(
            feature_name="credit_icon",
            box=task.box_of_screen(0.019, 0.761, 0.979, 0.890),
        ) or [],
        key=lambda feature: feature.x,
        )

        card_type_features = []
        card_type_region = task.box_of_screen(0.032, 0.669, 0.968, 0.799)
        for feature_name in (
            "attack_in_shop",
            "skill_in_shop",
            "enhance_in_shop",
        ):
            for feature in task.find_feature(
            feature_name=feature_name,
            box=card_type_region,
            ) or []:
                card_type_features.append((feature_name, feature))

        card_icon_indexes = set()
        for feature_name, feature in card_type_features:
            if not credit_icons:
                break
            feature_x = feature.x + feature.width / 2
            feature_y = feature.y + feature.height / 2
            closest_index = min(
            range(len(credit_icons)),
            key=lambda index: (
                credit_icons[index].x + credit_icons[index].width / 2 - feature_x
            ) ** 2 + (
                credit_icons[index].y + credit_icons[index].height / 2 - feature_y
            ) ** 2,
            )
            card_icon_indexes.add(closest_index)
            task.log_info(f"德朗商店: {feature_name}特征绑定第{closest_index + 1}个信用点图标")

        card_priority = _get_card_reward_priority(task)
        equipment_priorities = [_equipment_priority(task, slot) for slot in range(3)]
        engraving_farm = _is_engraving_farm_enabled(task)
        shop_items = []
        for index, credit_icon in enumerate(credit_icons):
            icon_x = (credit_icon.x + credit_icon.width / 2) / task.width
            icon_y = (credit_icon.y + credit_icon.height / 2) / task.height
            price_box = find_box_at_point(task, icon_x + 0.099, icon_y - 0.001)
            if not price_box:
                price_box = next(
                    (b for b in sorted(task.all_texts, key=lambda item: item.x, reverse=True)
                     if icon_x + 0.040 <= (b.x + b.width / 2) / task.width <= icon_x + 0.155
                     and icon_y - 0.025 <= (b.y + b.height / 2) / task.height <= icon_y + 0.025
                     and _parse_discounted_price(b.name) is not None),
                    None,
                )
            price = _parse_discounted_price(price_box.name) if price_box else None
            item_name = _get_region_text(task, (
                max(0.0, icon_x - 0.013),
                max(0.0, icon_y - 0.247),
                min(1.0, icon_x + 0.120),
                min(1.0, icon_y - 0.105),
            )).strip()
            shop_items.append((index, credit_icon, icon_x, icon_y, item_name, price))
        shop_sig = tuple(
            (item[0], re.sub(r'[^\u4e00-\u9fffa-zA-Z0-9]', '', item[4]), item[5])
            for item in shop_items
        )
        prev_sig = getattr(task, "_shop_page_sig", None)
        if prev_sig is None or len(prev_sig) != len(shop_sig) or sum(
            1 for a, b in zip(prev_sig, shop_sig) if a != b
        ) >= 2:
            task._shop_page_sig = shop_sig
            task._shop_inspected_items = set()
            task._shop_click_attempts = {}
            task._shop_pending_item = None
        inspected_items = getattr(task, "_shop_inspected_items", set())
        click_attempts = getattr(task, "_shop_click_attempts", {})

        unaffordable_items = []
        for index, credit_icon, icon_x, icon_y, item_name, price in shop_items:
            is_card = index in card_icon_indexes
            item_type = "卡牌" if is_card else "装备"
            task.log_info(f"德朗商店第{index + 1}个商品: 类型={item_type}，名称=「{item_name}」，价格={price}")
            if not item_name or price is None:
                continue

            if is_card:
                if _neutral_card_limit_reached(task):
                    neutral_card_count = task.node_status.get(
                        "neutral_card_count", 0,
                    )
                    neutral_card_limit = _neutral_card_limit(task)
                    task.log_info(
                        f"本局已获得{neutral_card_count}张中立牌，"
                        f"达到固定上限{neutral_card_limit}张，跳过商店卡牌"
                    )
                    continue
                matched_name = next(
                (name for name in card_priority
                 if name and (name in item_name or item_name in name)),
                None,
                )
            else:
                item_key = (index, item_name)
                if item_key in inspected_items or click_attempts.get(item_key, 0) >= 2:
                    task.log_info(f"德朗商店: 装备「{item_name}」本页已检查并跳过，不再重复点击")
                    continue
                matched_name = next(
                (canonical_name
                 for priority in equipment_priorities
                 for canonical_name, rank in [_match_equipment_name(item_name, priority)]
                 if rank is not None),
                None,
                )
                if engraving_farm:
                    eng_region = (
                        max(0.0, icon_x - 0.045),
                        max(0.0, icon_y - 0.175),
                        min(1.0, icon_x + 0.050),
                        max(0.0, icon_y - 0.020),
                    )
                    eng_type, eng_score, _ = _detect_engraving_icon(
                        task, eng_region, base_scales=(0.55, 0.60, 0.68), threshold=0.75
                    )
                    if eng_type:
                        task.log_info(
                            f"德朗商店: 装备「{item_name}」检测到{eng_type}刻印(置信度={eng_score:.3f})"
                        )
                        if not matched_name:
                            matched_name = f"{eng_type}刻印"
                    else:
                        if _count_matched_engravings(task) <= 0 and not _is_engraving_exempt_mythic(item_name):
                            matched_name = None
            if not matched_name:
                task.log_info(f"德朗商店: {item_type}「{item_name}」未命中配置，跳过")
                continue
            if price >= current_credit:
                unaffordable_items.append(item_name)
                reason = "余额不足" if price > current_credit else "余额等于价格，当前购买规则要求余额大于价格"
                task.log_info(
                    f"德朗商店: {item_type}「{item_name}」命中配置「{matched_name}」，"
                    f"价格={price}，当前信用点={current_credit}，"
                    f"{reason}，跳过购买"
                )
                continue

            if not is_card:
                item_key = (index, item_name)
                click_attempts[item_key] = click_attempts.get(item_key, 0) + 1
                task._shop_click_attempts = click_attempts
                task._shop_pending_item = item_key
            task.log_info(
            f"德朗商店: {item_type}「{item_name}」命中配置「{matched_name}」，"
            f"价格{price}小于当前信用点{current_credit}，点击信用点图标"
            )
            task.click_box(credit_icon)
            task.sleep(1)
            return True

        free_box = next(
        (text_box for text_box in task.all_texts
         if 0.012 <= (text_box.x + text_box.width / 2) / task.width <= 0.258
         and 0.892 <= (text_box.y + text_box.height / 2) / task.height <= 0.979
         and "免费" in text_box.name),
        None,
        )
        if free_box:
            if unaffordable_items:
                task.log_info(
                    f"德朗商店找到配置商品{unaffordable_items}，但余额未满足购买条件，"
                    "点击「免费」刷新"
                )
            else:
                task.log_info("德朗商店没有符合要求的商品，点击「免费」刷新")
            task._shop_inspected_items = set()
            task._shop_page_sig = None
            task.click_box(free_box)
            task.sleep(1)
            return True

        # 免费次数用完后按钮只显示「剩余刷新次数 + 信用点价格」，按阈值决定是否付费刷新
        refresh_count_text = "".join(
            text_box.name.strip()
            for text_box in sorted(task.all_texts, key=lambda item: item.x)
            if 0.045 <= (text_box.x + text_box.width / 2) / task.width <= 0.115
            and 0.912 <= (text_box.y + text_box.height / 2) / task.height <= 0.952
        )
        count_match = re.search(r"(\d+)\s*[/／]\s*(\d+)", refresh_count_text)
        if not count_match:
            task.log_info(
                f"德朗商店未识别到刷新次数（识别值「{refresh_count_text}」），不付费刷新"
            )
            return False
        refresh_remaining = int(count_match.group(1))
        if refresh_remaining <= 0:
            task.log_info(
                f"德朗商店付费刷新次数已用完（{refresh_count_text}），不再刷新"
            )
            return False

        refresh_credit_threshold = _get_config_value(task, "商店刷新信用点阈值", 300)
        try:
            refresh_credit_threshold = int(refresh_credit_threshold)
        except (TypeError, ValueError):
            refresh_credit_threshold = 300
        if current_credit <= refresh_credit_threshold:
            task.log_info(
                f"德朗商店免费刷新已用完，当前信用点{current_credit}未超过阈值"
                f"{refresh_credit_threshold}，不付费刷新"
            )
            return False

        refresh_price_box = next(
        (text_box for text_box in task.all_texts
         if 0.160 <= (text_box.x + text_box.width / 2) / task.width <= 0.220
         and 0.915 <= (text_box.y + text_box.height / 2) / task.height <= 0.950
         and text_box.name.strip().isdigit()),
        None,
        )
        if not refresh_price_box:
            task.log_info("德朗商店免费刷新已用完，未识别到刷新价格，不付费刷新")
            return False

        refresh_price = int(refresh_price_box.name.strip())
        if refresh_price > current_credit:
            task.log_info(
                f"德朗商店付费刷新需{refresh_price}信用点，当前{current_credit}，"
                "不足，不刷新"
            )
            return False

        task.log_info(
            f"德朗商店免费刷新已用完，当前信用点{current_credit}超过阈值"
            f"{refresh_credit_threshold}，付费刷新需{refresh_price}信用点，点击刷新"
        )
        task._shop_inspected_items = set()
        task._shop_page_sig = None
        task.click_box(refresh_price_box)
        task.sleep(1)
        return True
    return False


def handle_view_original(task: TriggerTask):
    """卡牌闪光（查看原件）事件: 按类型特征识别卡牌，并按闪光优先级选择。"""
    title_text = _get_region_text(task, (0.400, 0.070, 0.600, 0.175)).replace(" ", "")
    if "加工记忆" in title_text or "记忆加工" in title_text:
        return False
    box1 = find_box_at_point(task, 0.890, 0.051)
    box2 = find_box_at_point(task, 0.896, 0.131)
    view_keywords = (
        _get_game_text(task, '查看原件'),
        _get_game_text(task, '查看之前的闪光'),
    )
    if not any(
        box and any(kw in box.name for kw in view_keywords)
        for box in (box1, box2)
    ):
        return False

    flash_priority = _normalize_flash_priority_list(_get_card_list(task, '闪光优先级'))

    cards = []
    chosen_card = None
    chosen_keyword = None
    # 闪光特效刚弹出时卡面文字可能被白光遮挡（如“明灭剑”漏识别成“灭剑”），等待并重试检测
    for attempt in range(3):
        if attempt > 0:
            task.sleep(0.8)
            task.all_texts = _simplify_texts(task.ocr())
        cards = recognize_cards(task, page="卡牌闪光页面")
        if not cards:
            continue

        for desc_keyword in flash_priority:
            for card in cards:
                if not _is_flash_entry_available_for_card(
                    task, card['name'], desc_keyword, flash_priority
                ):
                    continue
                if is_subsequence(
                    desc_keyword,
                    card['name'] + "：:" + card['description'],
                ):
                    chosen_card = card
                    chosen_keyword = desc_keyword
                    task.log_info(f"优先选择「{card['name']}」({desc_keyword})")
                    if (
                        _get_config_value(task, "首层刷特定闪光", False) is True
                        and flash_priority
                        and desc_keyword == flash_priority[0]
                    ):
                        task.node_status["get_specific_flash"] = True
                        _save_chaos_run_state(task)
                        task.log_info("已命中闪光优先级第一项，记录已获得特定闪光")
                    break
            if chosen_card:
                break

        # 已命中优先闪光卡牌，或卡面置信度已足够稳定（>=3张且平均置信度>=0.85且重试过至少1次）则结束重试
        avg_conf = sum(c["confidence"] for c in cards) / len(cards) if cards else 0
        if chosen_card or (len(cards) >= 3 and avg_conf >= 0.85 and attempt >= 1):
            break
        if attempt < 2:
            task.log_info(
                f"卡牌闪光页面：第{attempt + 1}次检测未命中优先级或卡面特效未稳定(平均置信度={avg_conf:.4f})，等待后重试"
            )

    if not cards:
        return False

    if chosen_card and chosen_keyword:
        if _record_flash_picked(task, chosen_card['name'], chosen_keyword, flash_priority):
            task.log_info(
                f"已记录闪光配额「{chosen_keyword}」，当前计数="
                f"{task.node_status.get('flash_picked_counts', {})}"
            )

    target_boxes, target_click_positions = find_target_card(task)
    matched_meditation_cards = _matching_meditation_card_names(task, cards)
    if matched_meditation_cards:
        meditation_state = _member_deck_state(task)["冥想"]
        meditation_completed = chosen_card is None and not target_boxes
        for configured_name in matched_meditation_cards:
            if (
                not meditation_completed
                and chosen_card
                and _card_has_unfulfilled_flash_quota(task, chosen_card['name'], flash_priority)
            ):
                meditation_state[configured_name] = True
                task.log_info(
                    f"冥想卡牌「{configured_name}」仍有未完成的闪光优先级配额，保持待冥想状态"
                )
            else:
                meditation_state[configured_name] = meditation_completed
                task.log_info(
                    f"冥想卡牌「{configured_name}」状态更新为"
                    f"{'待冥想' if meditation_completed else '无需冥想'}"
                )
        _save_chaos_run_state(task)

    if chosen_card is None and target_boxes:
        click_position = target_click_positions[0]
        task.log_info(
            f"卡牌闪光事件: 未命中闪光优先级，检测到target卡牌，点击位置{click_position}"
        )
        _move_and_click(task, *click_position)
        task.sleep(1.5)
        return True

    if not chosen_card:
        chosen_card = random.choice(cards)
        task.log_info(f"随机选择「{chosen_card['name']}」")

    _move_and_click(task, chosen_card['x'], chosen_card['y'])
    task.sleep(1.5)
    return True


def handle_escape(task: TriggerTask):
    """逃脱页面: 检测到逃脱按钮后点击逃脱。"""
    escape_box = find_box_at_point(task, 0.952, 0.928)
    if escape_box and (
        _get_game_text(task, '逃脱') in escape_box.name
        or "脱逃" in escape_box.name
    ):
        task.log_info("检测到逃脱页面，点击逃脱")
        task.click_box(escape_box)
        task.node_status["is_escaped"] = True
        task.node_status["memory_escape_pending"] = False
        task._memory_escape_tried_esc = False
        _clear_chaos_run_state(task)
        task.sleep(0.5)
        return True
    return False


# def handle_battle_failed(task: TriggerTask):
#     """战斗失败页面: 记录失败并重置boss状态。"""
#     box = find_box_at_point(task, 0.291, 0.718)
#     if box and box.name == "战斗失败":
#         task.log_info("检测到战斗失败，记录失败并重置boss状态")
#         if hasattr(task, 'node_status'):
#             task.node_status['total_rounds'] += 1
#             task.log_info(f"战斗失败，total_rounds={task.node_status['total_rounds']}")
#             task.node_status['pass_final_boss_count'] = 0
#             task.node_status['reach_final_boss'] = False
#             task.node_status['final_boss_battle'] = False
#     return False

def handle_expedition_result(task: TriggerTask):
    """探险结果页面: 如果0.625,0.122处有"探险结果"，则为探险结果页面。
    如果0.928,0.122处有"完成"，则success_rounds+1。"""
    expedition_result_text = _get_game_text(task, "探险结果")
    title_box = find_box_at_point(task, 0.625, 0.122)
    if not (title_box and expedition_result_text in title_box.name):
        return False
    task.sleep(2)
    task.all_texts = _simplify_texts(task.ocr())
    title_box = find_box_at_point(task, 0.625, 0.122)
    if not (title_box and expedition_result_text in title_box.name):
        return False

    task.log_info("检测到探险结果页面")
    complete_box = find_box_at_point(task, 0.928, 0.122)
    failed_box = find_box_at_point(task, 0.296, 0.719)
    if hasattr(task, 'node_status'):
        task.node_status['total_rounds'] += 1
    succeeded = False
    if complete_box and "完成" in complete_box.name:
        if hasattr(task, 'node_status'):
            task.node_status['success_rounds'] += 1
            task.log_info("出击模式探险结果: 成功")
        succeeded = True
    elif complete_box and "失败" in complete_box.name:
        if not _get_config_value(task, '只打第一层', False):
            task.log_info("出击模式探险结果: 失败")
        elif task.node_status.get('pass_final_boss_count', 0) == 0:
            task.log_info("出击模式探险结果: 失败")
    elif not complete_box and not failed_box:
        if _get_config_value(task, '只打第一层', False) and task.node_status.get('pass_final_boss_count', 0) >= 1: # 完成第一层任务
            task.log_info("卡厄思模式探险结果: 成功")
            succeeded = True
        elif not _get_config_value(task, '只打第一层', False) and not task.node_status.get('is_escaped', 0): # 完成了任务且没有逃脱
            task.node_status['success_rounds'] += 1
            task.log_info("卡厄思模式探险结果: 成功")
            succeeded = True
        else:
            task.log_info("卡厄思模式探险结果: 失败")
    else:
        task.log_info("卡厄思模式探险结果: 失败")
    if hasattr(task, 'node_status') and isinstance(task.node_status, dict):
        task.node_status['expedition_succeeded'] = succeeded
    task.log_info(f"探险完成，成功次数/总次数={task.node_status['success_rounds']}/{task.node_status['total_rounds']}")
    if hasattr(task, 'node_status'):
        reset_mission_status(task, clear_trauma_state=False)
    return False


def _initial_node_status():
    """返回 node_status 的初始副本。"""
    return {"shop": False, "flash_or_rest": False, "reach_final_boss": False, "final_boss_battle": False,
            "pass_final_boss_count": 0, "total_rounds": 0, "success_rounds": 0,
            "node_count": 0, "enter_new_node": False, "node_type": "", "is_escaped": False,
            "save_target_member": False, "target_mask_card_position": -1,
            "get_specific_flash": False, "removed_card_count": 0,
            "neutral_card_count": 0, "memory_escape_pending": False,
            "memory_process_done": False, "first_checkpoint_checked": False,
            "octopus_weapon_missed": False,
            "copied_card_counts": {}, "pending_copy_card": "",
            "reward_card_counts": {}, "pending_reward_card": "",
            "flash_picked_counts": {},
            "remove_list_exhausted": False,
            "expedition_succeeded": None, "force_delete_storage_data": False,
            "target_archive_deleted": False}


def _initial_member_status():
    """返回目标主战员状态的初始副本。"""
    return {
        "equipment": {
            "names": ["", "", ""],
            "descriptions": ["", "", ""],
            "qualities": ["", "", ""],
            "engravings": [
                {"type": "", "text": "", "rank": None},
                {"type": "", "text": "", "rank": None},
                {"type": "", "text": "", "rank": None},
            ],
        },
        "deck": {},
    }


def _finish_only_first_layer(task: TriggerTask) -> bool:
    """检查并完成只打第一层的退出操作：如果 pass_final_boss_count >= 1 且配置'只打第一层'为 True，则成功次数+1、点击退出并返回 True。"""
    if not (
        hasattr(task, 'node_status')
        and task.node_status.get('pass_final_boss_count', 0) >= 1
    ):
        return False

    if (
        _get_config_value(task, "首层刷特定闪光", False) is True
        and task.node_status.get("get_specific_flash", False) is False
    ):
        task.node_status['success_rounds'] += 1
        task.log_info("未刷到指定闪光且已通关第一层，退出重刷")
        _move_and_click(task, 0.959, 0.051)
        task.sleep(1)
        return True

    if (
        _is_engraving_farm_enabled(task)
        and _get_config_value(task, "首层未刷到刻印重开", False) is True
    ):
        if _count_matched_engravings(task) <= 0:
            task.node_status['success_rounds'] += 1
            task._force_delete_archive_no_engraving = True
            task.log_info("未刷到目标刻印且已通关第一层，退出重刷（结算时将强制删档）")
            _move_and_click(task, 0.959, 0.051)
            task.sleep(1)
            return True

    if _get_config_value(task, '只打第一层', False):
        task.node_status['success_rounds'] += 1
        task.log_info(f"只打第一层任务已完成，success_rounds + 1 (当前: {task.node_status['success_rounds']}), 退出结算页面")
        _move_and_click(task, 0.959, 0.051)
        task.sleep(1)
        return True
    return False


_CHAOS_RUN_STATE_NODE_KEYS = (
    "pass_final_boss_count",
    "first_checkpoint_checked",
    "octopus_weapon_missed",
    "get_specific_flash",
    "removed_card_count",
    "neutral_card_count",
    "reward_card_counts",
    "copied_card_counts",
    "flash_picked_counts",
    "remove_list_exhausted",
    "memory_escape_pending",
)


def _chaos_run_state_path():
    """返回卡厄思单局运行时状态快照文件路径。"""
    from ok.util.config import Config
    from ok.util.file import get_relative_path

    config_folder = get_relative_path(Config.config_folder)
    os.makedirs(config_folder, exist_ok=True)
    return os.path.join(config_folder, "chaos_run_state.json")


def _save_chaos_run_state(task: TriggerTask):
    """持久化当前卡厄思单局关键进度与配额，供中途重启恢复使用。"""
    if "刷存档主战员" not in getattr(task, "default_config", {}):
        return
    ns = getattr(task, "node_status", None)
    if not isinstance(ns, dict):
        return
    try:
        import json

        target_name = str(_get_config_value(task, "刷存档主战员", "") or "").strip()
        node_payload = {k: ns.get(k) for k in _CHAOS_RUN_STATE_NODE_KEYS}
        node_payload["card_reward_counts"] = dict(ns.get("reward_card_counts", {}) or {})
        meditation_state = dict(_member_deck_state(task).get("冥想", {}) or {})
        payload = {
            "target_member_name": target_name,
            "updated_at": time.time(),
            "node_status": node_payload,
            "meditation_state": meditation_state,
        }
        path = _chaos_run_state_path()
        tmp_path = path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        pass


def _clear_chaos_run_state(task: TriggerTask = None):
    """清除本地卡厄思单局运行时快照文件。"""
    if task is not None:
        task._restored_from_run_state = False
    try:
        path = _chaos_run_state_path()
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def _load_chaos_run_state(task: TriggerTask, max_age_seconds: int = 7200):
    """任务启动初始化时按条件恢复有效快照（同目标主战员且2小时内）。"""
    if "刷存档主战员" not in getattr(task, "default_config", {}):
        return False
    task._restored_from_run_state = False
    try:
        import json

        path = _chaos_run_state_path()
        if not os.path.exists(path):
            return False
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            _clear_chaos_run_state(task)
            return False

        saved_target = str(payload.get("target_member_name") or "").strip()
        current_target = str(_get_config_value(task, "刷存档主战员", "") or "").strip()
        updated_at = float(payload.get("updated_at") or 0)
        age = time.time() - updated_at
        if saved_target != current_target or age < 0 or age > max_age_seconds:
            task.log_info(
                f"旧局状态快照已失效（目标={saved_target}->{current_target}，耗时={int(age)}秒），已清除"
            )
            _clear_chaos_run_state(task)
            return False

        saved_ns = payload.get("node_status")
        if isinstance(saved_ns, dict) and isinstance(getattr(task, "node_status", None), dict):
            for key in _CHAOS_RUN_STATE_NODE_KEYS:
                if key in saved_ns and saved_ns[key] is not None:
                    task.node_status[key] = saved_ns[key]
            if not task.node_status.get("reward_card_counts") and isinstance(
                saved_ns.get("card_reward_counts"), dict
            ):
                task.node_status["reward_card_counts"] = dict(saved_ns["card_reward_counts"])

        saved_meditation = payload.get("meditation_state")
        if isinstance(saved_meditation, dict):
            deck = _member_deck_state(task)
            deck["冥想"] = dict(saved_meditation)

        task._restored_from_run_state = True
        task.log_info(
            f"已从本地快照恢复卡厄思单局状态（目标主战员={current_target}，"
            f"通关层数={task.node_status.get('pass_final_boss_count', 0)}，"
            f"已过首检查点={task.node_status.get('first_checkpoint_checked', False)}，"
            f"奖励计数={task.node_status.get('reward_card_counts', {})}，"
            f"复制计数={task.node_status.get('copied_card_counts', {})}）"
        )
        return True
    except Exception:
        _clear_chaos_run_state(task)
        return False


def _discard_restored_run_state_if_new_run(task: TriggerTask, source: str = "新局页面"):
    """若启动后首次进入新局初始/首页，丢弃恢复的快照并按新局重置。"""
    has_restored = getattr(task, "_restored_from_run_state", False)
    if not has_restored:
        try:
            has_restored = os.path.exists(_chaos_run_state_path())
        except Exception:
            has_restored = False
    if has_restored:
        task.log_info(f"检测到{source}，丢弃恢复的旧局快照并按新局重置")
        reset_mission_status(task)


def reset_all_status(task: TriggerTask):
    """重置所有状态：恢复节点状态和目标主战员状态，并尝试恢复有效单局快照。"""
    if getattr(task, 'node_status', None) is not None:
        task.node_status = _initial_node_status()
    task.member_status = _initial_member_status()
    _clear_target_member_features(task)
    _reset_meditation_state(task)
    task._pending_removed_card_count = 0
    task._season_observe_clicked = False
    task._season_observe_last_sig = None
    task._season_observe_unchanged_count = 0
    task._season_observe_exhausted = False
    task._memory_escape_tried_esc = False
    task._engraving_scroll_count = 0
    task._engraving_scroll_equip_name = ""
    task._shop_inspected_items = set()
    task._shop_page_sig = None
    task._in_data_collected_page = False
    task._force_delete_archive_no_engraving = False
    task._shop_remove_pending = False
    _load_chaos_run_state(task)


def _clear_trauma_run_state(task: TriggerTask):
    """清空创伤中心判定所需的上一局品质与删档标记（仅在回到首页开新局时调用）。"""
    task._force_delete_archive_no_engraving = False
    task._in_data_collected_page = False
    ns = getattr(task, 'node_status', None)
    if isinstance(ns, dict):
        ns['expedition_succeeded'] = None
        ns['is_escaped'] = False
        ns['force_delete_storage_data'] = False
        ns['target_archive_deleted'] = False


def reset_mission_status(task: TriggerTask, clear_trauma_state: bool = True):
    """重置任务状态：保留任务统计和目标成员特征状态，重置其他状态并清除单局快照。"""
    ns = getattr(task, 'node_status', None)
    if ns is not None:
        keep = {'total_rounds': ns.get('total_rounds', 0),
                'success_rounds': ns.get('success_rounds', 0),
                'save_target_member': ns.get('save_target_member', False)}
        if not clear_trauma_state:
            keep['expedition_succeeded'] = ns.get('expedition_succeeded')
            keep['is_escaped'] = ns.get('is_escaped', False)
            keep['force_delete_storage_data'] = ns.get('force_delete_storage_data', False)
            keep['target_archive_deleted'] = ns.get('target_archive_deleted', False)
        task.node_status = _initial_node_status()
        task.node_status['total_rounds'] = keep['total_rounds']
        task.node_status['success_rounds'] = keep['success_rounds']
        task.node_status['save_target_member'] = keep['save_target_member']
        if not clear_trauma_state:
            task.node_status['expedition_succeeded'] = keep['expedition_succeeded']
            task.node_status['is_escaped'] = keep['is_escaped']
            task.node_status['force_delete_storage_data'] = keep['force_delete_storage_data']
            task.node_status['target_archive_deleted'] = keep['target_archive_deleted']
    task.member_status = _initial_member_status()
    _clear_chaos_run_state(task)
    _reset_meditation_state(task)
    task._pending_removed_card_count = 0
    task._season_observe_clicked = False
    task._season_observe_last_sig = None
    task._season_observe_unchanged_count = 0
    task._season_observe_exhausted = False
    task._memory_escape_tried_esc = False
    task._engraving_scroll_count = 0
    task._engraving_scroll_equip_name = ""
    task._shop_inspected_items = set()
    task._shop_page_sig = None


def reset_layer_status(task: TriggerTask):
    """重置层状态：保留通关计数、任务统计和目标成员特征状态。"""
    ns = getattr(task, 'node_status', None)
    if ns is not None:
        keep = {'pass_final_boss_count': ns.get('pass_final_boss_count', 0),
                'total_rounds': ns.get('total_rounds', 0),
                'success_rounds': ns.get('success_rounds', 0),
                'save_target_member': ns.get('save_target_member', False),
                'target_mask_card_position': ns.get('target_mask_card_position', -1),
                'get_specific_flash': ns.get('get_specific_flash', False),
                'removed_card_count': ns.get('removed_card_count', 0),
                'neutral_card_count': ns.get('neutral_card_count', 0),
                'memory_escape_pending': ns.get('memory_escape_pending', False),
                'first_checkpoint_checked': ns.get('first_checkpoint_checked', False),
                'octopus_weapon_missed': ns.get('octopus_weapon_missed', False),
                'copied_card_counts': dict(ns.get('copied_card_counts', {}) or {}),
                'reward_card_counts': dict(ns.get('reward_card_counts', {}) or {}),
                'flash_picked_counts': dict(ns.get('flash_picked_counts', {}) or {}),
                'remove_list_exhausted': ns.get('remove_list_exhausted', False)}
        task.node_status = _initial_node_status()
        task.node_status['pass_final_boss_count'] = keep['pass_final_boss_count']
        task.node_status['total_rounds'] = keep['total_rounds']
        task.node_status['success_rounds'] = keep['success_rounds']
        task.node_status['save_target_member'] = keep['save_target_member']
        task.node_status['target_mask_card_position'] = keep['target_mask_card_position']
        task.node_status['get_specific_flash'] = keep['get_specific_flash']
        task.node_status['removed_card_count'] = keep['removed_card_count']
        task.node_status['neutral_card_count'] = keep['neutral_card_count']
        task.node_status['memory_escape_pending'] = keep['memory_escape_pending']
        task.node_status['first_checkpoint_checked'] = keep['first_checkpoint_checked']
        task.node_status['octopus_weapon_missed'] = keep['octopus_weapon_missed']
        task.node_status['copied_card_counts'] = keep['copied_card_counts']
        task.node_status['reward_card_counts'] = keep['reward_card_counts']
        task.node_status['flash_picked_counts'] = keep['flash_picked_counts']
        task.node_status['remove_list_exhausted'] = keep['remove_list_exhausted']


def handle_close_button(task: TriggerTask):
    """通用关闭按钮: 检测到关闭按钮则点击关闭。"""
    box = find_box_at_point(task, 0.512, 0.929)
    if box and box.name == "关闭":
        task.log_info("检测到关闭按钮，点击关闭")
        task.click_box(box)
        task.sleep(1)
        return True
    return False


def handle_card_assign(task: TriggerTask):
    """卡牌分配页面: 按奖励优先级刷新或跳过，并优先分配给目标主战员。"""
    title_box = find_box_at_point(task, 0.863, 0.133)
    assign_prompt = _get_game_text(task, "请选择要接受卡牌的主战员")
    if not (title_box and assign_prompt in title_box.name):
        return False

    task.log_info("检测到卡牌分配页面")

    purchase_title_region = (0.326, 0.057, 0.671, 0.210)
    purchase_title_boxes = [
        b for b in task.all_texts
        if purchase_title_region[0] <= (b.x + b.width / 2) / task.width <= purchase_title_region[2]
        and purchase_title_region[1] <= (b.y + b.height / 2) / task.height <= purchase_title_region[3]
    ]
    is_purchase_page = any("购买卡牌" in b.name for b in purchase_title_boxes)
    purchase_box = None
    cancel_box = None
    card_price = None
    current_credit = None
    if is_purchase_page:
        task.log_info("检测到购买卡牌页面")
        current_credit = _get_current_credit(task)
        purchase_bottom_boxes = [
            b for b in task.all_texts
            if 0.016 <= (b.x + b.width / 2) / task.width <= 0.995
            and 0.878 <= (b.y + b.height / 2) / task.height <= 0.996
        ]
        cancel_box = next((b for b in purchase_bottom_boxes if "取消" in b.name), None)
        purchase_box = next((b for b in purchase_bottom_boxes if "购买" in b.name), None)
        price_box = next(
            (b for b in purchase_bottom_boxes if re.fullmatch(r"\d+", b.name.strip())),
            None,
        )
        if price_box:
            card_price = _parse_discounted_price(price_box.name)
        task.log_info(
            f"购买卡牌页面: 当前信用点={current_credit}，"
            f"OCR价格=「{price_box.name if price_box else ''}」，实际价格={card_price}"
        )

        if not (cancel_box and purchase_box):
            task.log_info("购买卡牌页面未完整识别取消和购买按钮")
            if cancel_box:
                task.log_info("购买卡牌页面触发识别失败取消事件，点击「取消」")
                task.click_box(cancel_box)
                task.sleep(1)
                return True
            return False
        if card_price is None:
            task.log_info("购买卡牌页面未识别到价格，按价格低于当前信用点继续购买")
        if _neutral_card_limit_reached(task):
            neutral_card_count = task.node_status.get("neutral_card_count", 0)
            neutral_card_limit = _neutral_card_limit(task)
            task.log_info(
                f"本局已获得{neutral_card_count}张中立牌，"
                f"达到固定上限{neutral_card_limit}张，点击「取消」"
            )
            task.click_box(cancel_box)
            task.sleep(1)
            return True

    assigned_cards = recognize_cards(
        task,
        region=(0.101, 0.217, 0.291, 0.365),
        page="卡牌分配页面",
    )
    assigned_card = assigned_cards[0] if assigned_cards else None
    card_name = assigned_card["name"] if assigned_card else ""
    card_desc = assigned_card["description"] if assigned_card else ""
    task.log_info(f"待分配卡牌: 名称=「{card_name}」，描述=「{card_desc}」")

    bottom_boxes = [
        b for b in task.all_texts
        if 0.290 <= (b.x + b.width / 2) / task.width <= 0.998
        and 0.878 <= (b.y + b.height / 2) / task.height <= 0.997
    ]
    refresh_text = _get_game_text(task, "刷新")
    refresh_box = next((b for b in bottom_boxes if refresh_text in b.name), None)
    skip_box = next((b for b in bottom_boxes if "跳过" in b.name), None)
    refresh_count = None
    for bottom_box in bottom_boxes:
        count_match = re.search(r'(\d+)/(\d+)', bottom_box.name)
        if count_match:
            refresh_count = (int(count_match.group(1)), int(count_match.group(2)))
            break

    reward_priority_config = _get_remaining_card_reward_list(task)
    has_reward_priority = bool(reward_priority_config)
    priority = _get_card_reward_priority(task)
    matched_card_name = next(
        (config_name for config_name in priority
         if _text_matches_bidirectional(config_name, card_name)),
        None,
    )
    if matched_card_name:
        task.log_info(f"卡牌「{card_name}」命中奖励优先级「{matched_card_name}」")
    else:
        task.log_info(f"卡牌「{card_name}」未命中奖励优先级")
        if is_purchase_page:
            task.log_info("购买卡牌未命中奖励优先级，点击「取消」")
            task.click_box(cancel_box)
            task.sleep(1)
            return True
        if (
            has_reward_priority
            and refresh_box
            and refresh_count
            and refresh_count[0] > 0
        ):
            task.log_info(f"剩余刷新次数: {refresh_count[0]}/{refresh_count[1]}，点击刷新")
            task.click_box(refresh_box)
            return True
        if skip_box:
            task.log_info("无可用刷新或刷新次数，点击跳过非优先级卡牌")
            task.click_box(skip_box)
            task.sleep(1)
            return True
        if "记忆" not in card_name and getattr(task, "frame", None) is not None:
            sx1 = max(0, int(0.64 * task.width))
            sy1 = max(0, int(0.91 * task.height))
            sx2 = min(task.width, int(0.76 * task.width))
            sy2 = min(task.height, int(0.95 * task.height))
            skip_patch = task.frame[sy1:sy2, sx1:sx2, :3]
            if skip_patch.size > 0 and float(skip_patch.mean()) > 180:
                task.log_info("无可用刷新或刷新次数且检测到白色跳过按钮，点击跳过固定坐标")
                _move_and_click(task, 0.703, 0.931)
                task.sleep(1)
                return True

    lv_texts = _find_member_level_tags(
        task,
        (0.426, 0.292, 0.473, 0.783),
        page="卡牌分配页面",
    )
    if not lv_texts:
        task.log_info("未找到主战员leveltag特征")
        if is_purchase_page:
            task.log_info("购买卡牌页面未找到可分配战员，点击「取消」")
            task.click_box(cancel_box)
            task.sleep(1)
            return True
        return False

    target_member_index = _find_target_member_index(
        task, lv_texts, (0.484, 0.169, 0.652, 0.858)
    )

    available_members = []
    for index, level_box in enumerate(lv_texts):
        level_center_x = (level_box.x + level_box.width / 2) / task.width
        level_center_y = (level_box.y + level_box.height / 2) / task.height
        unavailable_box = find_box_at_point(
            task,
            level_center_x + 0.0615,
            level_center_y - 0.0795,
        )
        if unavailable_box and "无法获得" in unavailable_box.name:
            task.log_info(f"第{index + 1}号主战员无法获得该卡牌，排除")
            continue
        available_members.append((index, level_box))

    if not available_members:
        task.log_info("所有主战员均无法获得该卡牌")
        if is_purchase_page:
            task.log_info("购买卡牌无法分配给任何战员，点击「取消」")
            task.click_box(cancel_box)
            task.sleep(1)
            return True
        if skip_box:
            task.log_info("尝试点击跳过")
            task.click_box(skip_box)
            return True
        task.log_info("未找到跳过按钮")
        return False

    target_available = next(
        (member for member in available_members if member[0] == target_member_index),
        None,
    )
    chosen_idx, chosen_lv = target_available or available_members[0]
    if target_available:
        task.log_info(f"优先选择刷存档主战员（第{chosen_idx + 1}号）接受卡牌")
    else:
        task.log_info(f"优先选择第{chosen_idx + 1}号主战员接受卡牌")

    if (
        is_purchase_page
        and card_price is not None
        and current_credit <= card_price
    ):
        task.log_info(
            f"购买卡牌需要{card_price}信用点，当前{current_credit}，信用点不足，点击「取消」"
        )
        task.click_box(cancel_box)
        task.sleep(1)
        return True

    tracks_target_member = "刷存档主战员" in getattr(task, "default_config", {})
    if (
        target_member_index is not None and chosen_idx == target_member_index
    ) or (
        not tracks_target_member and chosen_idx == 0
    ):
        deck = _member_deck_state(task)
        deck[matched_card_name or card_name] = card_desc
    _move_and_click(task, 0.756, (chosen_lv.y + chosen_lv.height / 2) / task.height)
    task.sleep(1)
    if is_purchase_page:
        task.log_info(
            f"购买卡牌需要{card_price}信用点，当前{current_credit}，点击「购买」"
        )
        task.click_box(purchase_box)
        if matched_card_name:
            _record_reward_card_taken(task, matched_card_name)
        _record_neutral_card(task)
        task.sleep(1)
        return True
    if matched_card_name:
        _record_reward_card_taken(task, matched_card_name)
    _record_neutral_card(task)
    return False

def handle_held_cards_page(task: TriggerTask):
    """持有卡牌页面: 检测到持有卡牌则关闭页面。"""
    box = find_box_at_point(task, 0.500, 0.056)
    if box and box.name == _get_game_text(task, '持有卡牌'):
        task.log_info("检测到持有卡牌页面，点击关闭")
        _move_and_click(task, 0.966, 0.053)
        return True
    return False

def handle_weakness_info(task: TriggerTask):
    """怪物信息页面: 检测到弱点信息则关闭页面。"""
    box = find_box_at_point(task, 0.387, 0.107)
    if box and "弱点" in box.name:
        task.log_info("检测到怪物信息页面，点击关闭")
        _move_and_click(task, 0.502, 0.092)
        return True
    return False

def handle_minimizemap(task: TriggerTask):
    """地图页面: 检测到小地图按钮则点击关闭小地图。"""
    boxes = task.find_feature(feature_name="minimizemap")
    if boxes:
        task.log_info("检测到地图页面，点击关闭小地图")
        task.click_box(boxes[0])
        return True
    return False

def handle_non_battle_page(task: TriggerTask):
    """非出击/卡厄思页面: 检测到故事/营救/方舟城市时自动停止当前模式，优先级最高。"""
    box = find_box_at_point(task, 0.887, 0.160)
    if box and box.name == "故事":
        task.log_info("检测到故事页面，停止当前模式")
        task.disable()
        return True
    box = find_box_at_point(task, 0.101, 0.046)
    if box and box.name == "营救":
        task.log_info("检测到营救页面，停止当前模式")
        task.disable()
        return True
    box = find_box_at_point(task, 0.124, 0.049)
    if box and box.name == "方舟城市":
        task.log_info("检测到方舟城市页面，停止当前模式")
        task.disable()
        return True
    return False

def handle_unknown_page(task: TriggerTask):
    """检测到待确认的未知页面: 确认按钮不可点击时随机点击页面中央区域。"""
    box = find_box_at_point(task, 0.916, 0.931)
    if box and _clean_match(box.name, "确认") and not is_button_active(task, box):
        task.log_info("检测到待确认的未知页面，确认按钮不可点击，随机点击页面区域")
        import random
        rx = random.uniform(0.043, 0.972)
        ry = random.uniform(0.149, 0.843)
        _move_and_click(task, rx, ry)
        task.sleep(1)
        return True
    return False
