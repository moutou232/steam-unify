"""Preset regression tests without a Steam installation."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from steam_zh import appinfo, collection_plan, metadata, presets, state
from steam_zh.metadata import GameInfo


def context(*games):
    return SimpleNamespace(games=games, state=state.State())


def groups(ctx, key, **kw):
    return {c.name: set(c.appids) for c in presets.build(ctx, key, **kw).collections}


class PresetTests(unittest.TestCase):
    def test_raw_fields(self):
        def obj(k, *items):
            return appinfo.Node(appinfo.T_OBJECT, k, list(items))

        def text(k, v):
            return appinfo.Node(appinfo.T_STRING, k, v.encode())

        common = obj(
            "common",
            obj(
                "associations",
                obj("0", text("type", "developer"), text("name", "A")),
                obj("1", text("type", "publisher"), text("name", "B")),
                obj("2", text("type", "franchise"), text("name", "C")),
                text("3", "bad data"),
            ),
            obj("category", appinfo.Node(appinfo.T_INT32, "category_2", 1), text("category_1", "0")),
            obj(
                "supported_languages",
                obj("schinese", text("supported", "true"), text("full_audio", "false")),
            ),
            text("steam_release_date", "1577836800"),
            text("primary_genre", "3"),
        )
        g = GameInfo(22, "Game", "Game", **metadata._plan_fields(common, lambda n: n.key))
        self.assertEqual(g.developers, ["A"])
        self.assertEqual(g.publishers, ["B"])
        self.assertEqual(g.franchises, ["C"])
        self.assertEqual(g.features, {2})
        self.assertEqual(g.languages, {"schinese": {"supported"}})
        self.assertEqual(g.primary_genre, 3)
        self.assertEqual(g.release_time, 1577836800)

    def test_tag_ranking_and_store_fallback(self):
        ctx = context(
            GameInfo(1, "One", "game", tags=[29482, 1695, 4604, 122, 1667, 1775]),
            GameInfo(2, "Two", "Game", genres=[23, 3]),
        )
        self.assertEqual(groups(ctx, "genre"), {"类型 · 类魂": {1}, "类型 · 角色扮演": {1, 2}})
        self.assertEqual(groups(ctx, "theme"), {"题材 · 奇幻魔法": {1}, "题材 · 恐怖惊悚": {1}})

    def test_compact_and_full_credits(self):
        ctx = context(
            GameInfo(1, "One", "game", developers=["Capcom", "Porting partner"], publishers=["发行甲"]),
            GameInfo(2, "Two", "game", developers=["CAPCOM Co., Ltd."]),
            GameInfo(3, "Three", "game", developers=["小厂"]),
        )
        self.assertEqual(
            groups(ctx, "developer"), {"开发 · CAPCOM": {1, 2}, "开发 · 单作 数字与其他": {3}}
        )
        self.assertEqual(groups(ctx, "developer", compact=False)["开发 · Porting partner"], {1})
        self.assertEqual(groups(ctx, "publisher", compact=False), {"发行 · 发行甲": {1}})
        self.assertEqual(groups(ctx, "franchise"), {})

    def test_scope_and_fallback_do_not_mutate_state(self):
        ctx = context(
            GameInfo(1, "One", "Game"),
            GameInfo(2, "Two", "Game"),
            GameInfo(3, "Three", "Tool"),
            GameInfo(4, "Four", "Game"),
        )
        ctx.state.set_app(4, skipped=True)
        for k in presets.PRESETS:
            self.assertFalse(groups(ctx, k))
            result = groups(ctx, k, include_missing=True, selection={1, 3, 4})
            self.assertEqual(list(result.values()), [{1}])
            self.assertFalse(groups(ctx, k, include_missing=True, selection=set()))
        self.assertEqual(set(ctx.state.apps), {"4"})

    def test_modes_language_and_year(self):
        ctx = context(
            GameInfo(
                1,
                "One",
                "Game",
                features={2, 9, 38},
                release_time=1577836800,
                languages={"schinese": {"full_audio", "supported"}},
            ),
            GameInfo(2, "Two", "Game", features={39, 24}, languages={"english": {"supported"}}),
        )
        self.assertEqual(
            groups(ctx, "mode"),
            {
                "玩法 · 单人": {1},
                "玩法 · 在线合作": {1},
                "玩法 · 本地合作": {2},
                "玩法 · 本地多人": {2},
            },
        )
        self.assertEqual(
            groups(ctx, "language"),
            {"中文 · 简体中文": {1}, "中文 · 简体中文配音": {1}, "中文 · 未标注中文": {2}},
        )
        self.assertEqual(groups(ctx, "year"), {"年代 · 2020–2024": {1}})

    def test_many_games_roundtrip(self):
        ctx = context(
            *(GameInfo(i, f"Game {i}", "game", developers=[f"Team {i % 100}"]) for i in range(1, 5001))
        )
        plan = presets.build(ctx, "developer")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "分类.zip"
            collection_plan.export_plan(plan, path)
            reread = collection_plan.read_plan(path)
        self.assertEqual(len(reread.collections), 100)
        self.assertEqual({i for c in reread.collections for i in c.appids}, set(range(1, 5001)))
        self.assertEqual(sum(len(c.games) for c in reread.collections), 5000)
