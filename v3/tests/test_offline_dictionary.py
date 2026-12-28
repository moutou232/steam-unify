"""Release dictionary validation and offline user workflows."""

import gzip
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from steam_zh import paths, providers, state, translate
from steam_zh.metadata import GameInfo
from tools import build_dictionary as builder


class DictionaryTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.temp = Path(work.name)
        for change in (
            patch.object(paths, "data_dir", return_value=self.temp),
            patch.object(state, "STATE_PATH", self.temp / "state.json"),
            patch.object(providers, "CACHE_PATH", self.temp / "cache.json"),
            patch.object(providers, "_CACHE_DIRTY", 0),
            patch.object(providers, "_MEMORY_CACHE", {}),
        ):
            change.start()
            self.addCleanup(change.stop)

    def test_full_dictionary_integrity(self):
        base = paths.resource_data_dir()
        with zipfile.ZipFile(base / "catalog.zip") as zf:
            keys = {k for f in zf.namelist() if f.isdigit() for k in json.loads(zf.read(f))}
        groups = json.loads(gzip.decompress((base / "offline_names.json.gz").read_bytes()))
        seen = set(translate._read_names(base / "official_names.json"))
        for source, group in groups.items():
            self.assertIn(source, translate.SOURCES)
            self.assertFalse(seen.intersection(group))
            self.assertTrue(group.keys() <= keys)
            for key, title in group.items():
                self.assertEqual(providers._clean_name(title), title, (key, title))
                self.assertFalse(providers._rejected_title(int(key), "steam_official", title))
            seen.update(group)
        self.assertGreater(len(seen), 10000)
        self.assertEqual(translate.bundled_count(), len(seen))
        self.assertEqual(set(translate.load_dictionary()), seen)

    def test_offline_fresh_user_and_references(self):
        games = [
            GameInfo(620, "Portal 2", "Game"),
            GameInfo(291550, "Brawlhalla", "Game"),
            GameInfo(367520, "Hollow Knight", "Game"),
            GameInfo(987654321, "Hollow Knight", "Game"),
        ]
        st = state.State()
        with patch("socket.getaddrinfo", side_effect=AssertionError("network")) as network:
            result = providers.translate_games_v2(games, st, use_network=False)
            self.assertEqual(result[987654321], "missing")
            for game, name in zip(games, ["传送门2", "英灵乱战", "空洞骑士"]):
                entry = st.get_app(game.appid)
                self.assertEqual(entry["zh_name"], name)
                self.assertEqual(result[game.appid], "dictionary")
                ref = providers.fetch_name_candidates(game, network=False).selected
                self.assertEqual(ref.name, name)
                self.assertIn("内置词典 · ", ref.as_dict()["label"])
            network.assert_not_called()
        self.assertFalse((self.temp / "offline_names.json.gz").exists())

    def test_custom_and_live_localizations(self):
        (self.temp / "official_names.json").write_text('{"620":"自己的名字"}', encoding="utf8")
        games = [
            GameInfo(620, "Portal 2", "Game", localized={"schinese": "官方名"}),
            GameInfo(291550, "Brawlhalla", "Game", localized={"schinese": "发行方新名称"}),
        ]
        st = state.State()
        providers.translate_games_v2(games, st, use_network=False)
        self.assertEqual(st.get_app(620)["zh_name"], "自己的名字")
        self.assertEqual(st.get_app(291550)["zh_name"], "发行方新名称")
        first = translate.load_dictionary()
        first.pop("291550")
        self.assertEqual(translate.load_dictionary()["291550"], "英灵乱战")

    def test_corrupt_expansion_keeps_core_and_custom(self):
        (self.temp / "offline_names.json.gz").write_bytes(b"bad")
        (self.temp / "official_names.json").write_text('{"123":"基础名"}', encoding="utf8")
        with patch.object(paths, "resource_data_dir", return_value=self.temp):
            self.assertEqual(translate.load_dictionary(), {"123": "基础名"})

    def test_gloss_requires_matching_title_and_explicit_selection(self):
        hints = translate._hints(paths.resource_data_dir())
        self.assertTrue(hints)
        self.assertFalse(hints.keys() & translate.load_dictionary().keys())
        key, (original, name) = next(iter(hints.items()))
        game = GameInfo(int(key), original, "Game")
        self.assertFalse(translate.title_hint(GameInfo(game.appid, "New Name", "Game")))
        result = providers.fetch_name_candidates(game, network=False)
        self.assertIsNone(result.selected)
        self.assertEqual(result.candidates[0].source, "offline_hint")
        self.assertEqual(result.candidates[0].name, name)
        st = state.State()
        self.assertEqual(
            providers.translate_games_v2([game], st, use_network=False)[game.appid], "missing"
        )
        self.assertEqual(providers.reselect_cached_candidates(st, []), 0)
        self.assertFalse(st.get_app(game.appid).get("zh_name"))

    def test_japanese_original_is_not_a_translation(self):
        game = GameInfo(9999999, "東方風神録", "Game")
        self.assertIsNone(providers.fetch_name_candidates(game, network=False).selected)
        self.assertIsNone(providers.fetch_source_candidate(game, "steam_official")[1])

    def test_cross_checks(self):
        self.assertFalse(builder.wiki_title("Portal 2", "Portal", "传送门"))
        self.assertFalse(builder.wiki_title("Portal 2", "Portal 2", "传送门"))
        self.assertEqual(builder.wiki_title("Portal 2", "Portal 2", "传送门2 (游戏)"), "传送门2")
        self.assertFalse(builder.desc_title("X", "来自《传送门》的制作团队。"))
        self.assertFalse(builder.desc_title("X 2", "《前作》是一款游戏。"))
        self.assertFalse(builder.desc_title("X", "《前作》是一款游戏，《续作》现已推出。"))
        self.assertEqual(builder.desc_title("Cuphead", "《茶杯头》是一款横版游戏。"), "茶杯头")
        self.assertEqual(builder.remove_english("MiSide 米塔", "MiSide"), "米塔")
        self.assertEqual(builder.remove_english("Game 2 中文版", "Game 2"), "Game 2 中文版")
        self.assertFalse(builder.clean("日本語の名前"))
        self.assertFalse(builder.clean("错误\u202e显示"))
