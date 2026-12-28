"""Offline collection presets generated from the current account's library."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import time
import unicodedata

from .collection_plan import Plan, PlanCollection, PlanGame, PlanError
from . import catalog


@dataclass(frozen=True)
class Preset:
    title: str
    prefix: str
    description: str


PRESETS = {
    "genre": Preset(
        "游戏类型", "类型", "按 Steam 玩法标签细分，缺少标签时参考商店类型。每款最多归入两组。"
    ),
    "theme": Preset(
        "题材与风格", "题材", "按题材、背景和画面风格整理，优先选取排名靠前的标签，每款最多两组。"
    ),
    "mode": Preset(
        "游玩方式", "玩法", "按单人、多人、合作和对战等功能整理。同一款游戏可以支持多种方式。"
    ),
    "developer": Preset("开发商", "开发", "采用 Steam 列出的开发团队。联合开发的作品可归入多个团队。"),
    "publisher": Preset(
        "发行商", "发行", "按发行商整理，保留联合发行信息。厂商名称沿用 Steam 的署名。"
    ),
    "franchise": Preset(
        "游戏系列", "系列", "优先使用 Steam 登记的系列。缺失时按共同厂商和标题推测，推测结果单独标记。"
    ),
    "year": Preset(
        "发行年代", "年代", "按 Steam 上架年份分组，近二十年每五年一组。上架时间可能晚于首发。"
    ),
    "language": Preset(
        "中文支持", "中文", "按 Steam 标注的简繁中文与配音支持整理。未标注中文不代表没有汉化。"
    ),
}

# Stable Steam tag IDs work even when localconfig has no translated tag table.
GENRES = {
    "飞行模拟": (15045, 37799),
    "文字与问答": (24003, 10437, 71389, 1674),
    "点击放置": (560542, 615955),
    "沉浸式模拟": (9204,),
    "收集养成": (916648,),
    "迷宫探索": (1720, 198631),
    "指向点击": (1698,),
    "回合制": (1677, 4325),
    "跑酷": (4036, 8666),
    "工作模拟": (35079, 1220528, 1100688, 23491, 16689),
    "视觉小说": (3799, 11014, 9551, 18594),
    "射击": (
        1663,
        1774,
        3814,
        4637,
        4758,
        4885,
        5547,
        620519,
        353880,
        1199779,
        4255,
        56690,
        1023537,
        723991,
    ),
    "策略战术": (9, 1645, 1670, 1676, 1708, 1723, 1741, 3813, 4364, 14139, 1084988),
    "角色扮演": (122, 4231, 4434, 4474, 10695, 17305, 21725, 1754),
    "解谜": (1664, 1665, 1730, 1738, 5537, 6129, 769306),
    "模拟经营": (
        599,
        3920,
        4328,
        4520,
        4695,
        5300,
        8945,
        10235,
        12472,
        22602,
        87918,
        91114,
        220585,
        255534,
    ),
    "沙盒建造": (1643, 3810, 7332, 1100689),
    "生存": (1662, 3978, 176981),
    "恐怖": (1667, 1721),
    "卡牌桌游": (1666, 1770, 9271, 17389, 32322, 791774, 1091588, 7556, 4184, 6835, 33572, 13070),
    "肉鸽": (1716, 3959, 42804, 454187),
    "动作格斗": (1646, 1743, 3955, 4158, 4736, 4777, 6506, 6915),
    "类魂": (29482,),
    "平台跳跃": (1625, 1628, 3877, 5379, 5395),
    "音乐节奏": (1752, 8253),
    "竞速驾驶": (699, 1644, 4102, 1100687),
    "体育": (
        701,
        1254546,
        12190,
        7038,
        1746,
        5727,
        47827,
        1753,
        4852,
        22955,
        1254552,
        5914,
        324176,
        7328,
        7309,
        28444,
        847164,
        158638,
        49213,
    ),
    "潜行": (1687,),
    "开放世界": (1695,),
    "休闲派对": (597, 7178, 8093, 745697, 7108),
}
BROAD = {
    19: "动作",
    21: "冒险",
    4106: "动作冒险",
    3834: "探索冒险",
    128: "大型多人在线",
    1718: "多人竞技",
    5900: "探索冒险",
    1773: "街机",
}
STORE = {
    1: "动作",
    2: "策略战术",
    3: "角色扮演",
    4: "休闲派对",
    9: "竞速驾驶",
    18: "体育",
    25: "冒险",
    28: "模拟经营",
    29: "大型多人在线",
}
THEMES = {
    "航海海战": (6910, 13577, 4994, 19780),
    "政治外交": (6310, 26921),
    "工业交通": (1616, 10383, 5981),
    "抽象极简": (4400, 4094),
    "黑客编程": (5502, 5432),
    "音乐世界": (1621, 61357, 189941, 337964),
    "动物伙伴": (507423, 6214, 20486, 1352486, 46348, 6041),
    "医疗健康": (1100686, 1100688),
    "日常生活": (35079, 23491, 889937),
    "体素世界": (1732,),
    "科幻未来": (3942, 4295, 5752, 4821, 7926, 5794, 10679),
    "星际太空": (1673, 1755, 6702, 16598),
    "赛博与蒸汽朋克": (4115, 1777),
    "奇幻魔法": (1684, 4046, 4057, 4535, 6054, 16094, 4604),
    "武侠与东方": (1688, 6915, 10617, 25959, 760247),
    "末日废土": (3835, 1659, 5030),
    "军事战争": (1678, 4150, 4168, 5179, 4684, 5382, 13276, 11104),
    "历史古典": (3987, 4172, 4598, 1647, 11634, 6948),
    "悬疑推理": (5613, 5716, 8369, 745697),
    "犯罪谍战": (6378, 1776, 6052),
    "恐怖惊悚": (1667, 1721, 3978, 4064, 7432, 42089),
    "灵异怪谈": (9541, 10808, 12686, 17015, 52406),
    "爱情故事": (4947, 9551),
    "动漫漫画": (4085, 1751, 9130),
    "自然田园": (30358, 4520, 22602, 87918, 15564, 9626, 1637, 17894, 9157, 5160),
    "休闲治愈": (1654, 97376, 552282, 5350, 4726),
    "喜剧幽默": (1719, 4136, 4878, 5923, 19995, 1651, 10397),
    "复古像素": (3964, 4004, 3916, 6691, 7743),
    "手绘卡通": (6815, 4195, 4562),
    "黑暗哥特": (4342, 3952),
    "超现实": (1710, 1714),
    "剧情叙事": (1742, 3854, 7702, 3796, 6426, 5608, 42152, 4145, 6971, 15277),
    "荒野求生": (1662, 1100689, 9564),
    "都市生活": (4328, 10235, 91114),
    "海盗冒险": (1681,),
    "超级英雄": (1671,),
    "赛车与运动": (699, 701, 1644, 4102, 7622, 15868, 1100687, 198913, 123332),
    "竞技对抗": (5055, 3878, 1718, 176981),
    "桌游棋牌": (1770, 17389, 1666, 791774),
    "物理与机械": (3968, 255534),
    "虚拟现实": (21978,),
    "暗杀潜行": (97070, 7423, 1687),
}


def _index(groups):
    return {tag: label for label, tags in groups.items() for tag in tags}


GENRE_TAGS = _index(GENRES)
THEME_TAGS = _index(THEMES)
CREDITS = {"developer": "developers", "publisher": "publishers", "franchise": "franchises"}


def _ranked(game, index):
    return list(dict.fromkeys(index[t] for t in game.tags if t in index))


def _labels(game, key):
    if key == "genre":
        specialized = _ranked(game, GENRE_TAGS)
        broad = _ranked(game, BROAD)
        if specialized:
            main = [GENRE_TAGS[t] for t in game.tags[:10] if t in GENRE_TAGS]
            # Do not displace a defining genre with "casual" or "open world".
            focused = [label for label in main if label not in ("休闲派对", "开放世界")]
            return list(dict.fromkeys(focused + main + broad[:1] + specialized))[:2]
        return broad[:1] or [STORE[n] for n in (game.primary_genre, *game.genres) if n in STORE][:1]
    if key == "theme":
        return (
            _ranked(game, THEME_TAGS)[:2]
            or _ranked(
                game,
                {
                    1775: "竞技对抗",
                    3871: "2D 画面",
                    4191: "3D 画面",
                    4975: "2.5D 画面",
                    4175: "拟真风格",
                    4305: "多彩画面",
                    4166: "氛围体验",
                    4252: "风格化画面",
                },
            )[:1]
        )
    if key == "mode":
        tags = set(game.tags)
        features = game.features
        out = []
        if 2 in features or 4182 in tags:
            out.append("单人")
        if 38 in features or 3843 in tags:
            out.append("在线合作")
        if 39 in features or 3841 in tags:
            out.append("本地合作")
        if (9 in features or 1685 in tags) and not any("合作" in v for v in out):
            out.append("合作")
        if features & {24, 37, 39} or tags & {7368, 10816, 4840, 3841}:
            out.append("本地多人")
        if features & {36, 37, 49} or 1775 in tags:
            out.append("玩家对战")
        if 1 in features or tags & {3859, 17770}:
            out.append("多人")
        return out
    if key == "year":
        if not 0 < game.release_time < 4102444800:
            return []
        year = datetime.fromtimestamp(game.release_time, timezone.utc).year
        if year < 2000:
            return ["2000 年前"]
        start = year - year % 5
        return [f"{start}–{start + 4}"]
    if key == "language":
        if not any(game.languages.values()):
            return []
        out = []
        for code, label in (("schinese", "简体"), ("tchinese", "繁体")):
            flags = game.languages.get(code, set())
            if flags & {"supported", "subtitles", "full_audio"}:
                out.append(label + "中文")
            if "full_audio" in flags:
                out.append(label + "中文配音")
        return out or ["未标注中文"]
    return getattr(game, CREDITS[key])


def labels_for(game, key):
    """Fall back only for missing classifications. Never modify the Steam scan."""
    labels = _labels(game, key)
    if key in CREDITS:
        labels = [v for v in labels if _credit(v, key)]
    if labels:
        return labels, ""
    fields, topic, series = catalog.bundled().lookup(game.appid)
    if fields:
        if key == "franchise" and series:
            return [series + "（推测）"], "inferred"
        extra = _labels(replace(game, **fields), key)
        if extra:
            return extra, "catalog"
        if key == "theme" and topic:
            return [topic], "inferred"
    return [], ""


def universal(key, *, compact=True, include_missing=False):
    if (
        not isinstance(key, str)
        or key not in PRESETS
        or type(compact) is not bool
        or type(include_missing) is not bool
    ):
        raise PlanError("通用分类方案无效或版本过新")
    return Plan(
        "通用 · " + PRESETS[key].title,
        [],
        created=int(time.time()),
        preset={"key": key, "compact": compact, "include_missing": include_missing},
    )


def _credit(name, key):
    name = " ".join(unicodedata.normalize("NFC", name).split())
    if name.casefold() in {"", "-", "n/a", "none", "unknown", "tba", "tbd"}:
        return ""
    if key == "franchise" and name.isdecimal() and len(name) > 6:
        return ""
    return name


def _letter_group(name):
    first = name[0].upper()
    for start, end in ("AF", "GL", "MR", "SZ"):
        if start <= first <= end:
            return f"单作 {start}–{end}"
    return "单作 数字与其他"


def eligible(ctx):
    return [g for g in ctx.games if g.is_game and not ctx.state.is_skipped(g.appid)]


def build(
    ctx, key: str, *, compact=True, include_missing=False, selection: set[int] | None = None
) -> Plan:
    preset = PRESETS[key]
    games = [g for g in eligible(ctx) if selection is None or g.appid in selection]
    groups = defaultdict(set)
    display = {}
    supplemented = set()
    inferred = set()
    for g in games:
        labels, fallback = labels_for(g, key)
        if fallback:
            supplemented.add(g.appid)
            if fallback == "inferred":
                inferred.add(g.appid)
        for raw in labels:
            label = _credit(raw, key)
            if label:
                canonical = label.casefold()
                if key in ("developer", "publisher"):
                    # Common variants of the same Steam credit.
                    canonical = {"capcom co., ltd.": "capcom", "visual arts/key": "visualarts/key"}.get(
                        canonical, canonical
                    )
                    label = {"capcom": "CAPCOM", "visualarts/key": "VisualArts/Key"}.get(
                        canonical, label
                    )
                display.setdefault(canonical, label)
                groups[canonical].add(g.appid)
    if compact and key in CREDITS:
        # Keep a game under its recurring studios instead of duplicating it
        # in an alphabetical bucket for each extra single-title credit.
        recurring = {aid for ids in groups.values() if len(ids) > 1 for aid in ids}
        singletons = set()
        for k, ids in list(groups.items()):
            if len(ids) != 1:
                continue
            aid = next(iter(groups.pop(k)))
            if aid not in recurring and aid not in singletons:
                label = _letter_group(display[k])
                display[("single", label)] = label
                groups[("single", label)].add(aid)
                singletons.add(aid)
    matched = {aid for ids in groups.values() for aid in ids}
    if include_missing:
        missing = {g.appid for g in games} - matched
        if missing:
            groups[None] = missing
            display[None] = "待整理"
    entries = {}
    for g in games:
        rec = ctx.state.apps.get(str(g.appid), {})
        names = [rec.get("zh_name"), g.name, g.official_zh, rec.get("orig_name")]
        entries[g.appid] = PlanGame(g.appid, list(dict.fromkeys(n for n in names if n)))
    collections = []
    used = set()
    for k in sorted(
        groups,
        key=lambda k: (
            k is None,
            isinstance(k, tuple),
            0 if isinstance(k, tuple) else -len(groups[k]),
            display[k].casefold(),
        ),
    ):
        label = f"{preset.prefix} · {display[k]}"
        if len(label) > 80 or label.casefold() in used:
            suffix = hashlib.sha256(str(k).encode()).hexdigest()[:8]
            label = label[:70] + "… " + suffix
        used.add(label.casefold())
        ids = sorted(groups[k])
        collections.append(PlanCollection(label, ids, [entries[i] for i in ids]))
    return Plan(
        preset.title,
        collections,
        created=int(time.time()),
        supplemented=supplemented,
        inferred=inferred,
    )
