"""Regression cases for local aliases, machine translation and upgrades."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steam_zh import providers as p, state, translate
from steam_zh.metadata import GameInfo


class LibraryNamesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for patch in [
            mock.patch.object(state, "SETTINGS_PATH", self.base / "settings.json"),
            mock.patch.object(state, "STATE_PATH", self.base / "state.json"),
            mock.patch.object(translate.paths, "data_dir", return_value=self.base),
            mock.patch.object(p, "_MEMORY_CACHE", {}),
            mock.patch.object(p, "_CACHE_DIRTY", 0),
            mock.patch.object(p, "CACHE_PATH", self.base / "providers.json"),
        ]:
            patch.start()
            self.addCleanup(patch.stop)

    def test_keep_custom_dictionary_and_upgrade_unchanged_names(self):
        custom = self.base / "official_names.json"
        custom.write_text(json.dumps({"397720": "三国志建造", "730": "自定义",
                                      "999999999": "个人词条"}), encoding="utf8")
        before = custom.read_bytes()
        names = translate.load_dictionary()
        self.assertEqual(names["397720"], "三国志：建造")
        self.assertEqual(names["730"], "自定义")
        self.assertEqual(names["999999999"], "个人词条")
        self.assertIn("1901370", names)
        self.assertEqual(custom.read_bytes(), before)

    def test_316_default_only_migrated_once_and_lock_unchanged(self):
        previous = ["xiaoheihe", "steam_official", "dictionary", "steam_browse",
                    "steam_store", "steam_china", "3dm", "mymemory"]
        for rev in [4, 5]:
            state.SETTINGS_PATH.write_text(json.dumps(dict(
                source_priority=previous, settings_rev=rev, lock_appinfo=False)))
            loaded = state.State.load_settings()
            self.assertEqual(loaded["source_priority"][0], "dictionary" if rev == 4 else "xiaoheihe")
            self.assertFalse(loaded["lock_appinfo"])

    def test_false_positive_aliases_and_stale_names(self):
        games = [GameInfo(730, "Counter-Strike 2", "game",
                          localized={"sc_schinese": "反恐精英：全球攻势"}),
                 GameInfo(310360, "寒蝉鸣泣之时：鬼影", "game"),
                 GameInfo(1449560, "地铁：离乡 完全版", "game")]
        st = state.State()
        with mock.patch.object(p, "_browse_items") as network:
            p.translate_games_v2(games, st)
            network.assert_not_called()
        self.assertEqual([st.get_app(g.appid)["zh_name"] for g in games],
                         ["反恐精英2", "寒蝉鸣泣之时 第一章 鬼隐篇", "地铁：离乡 增强版"])
        self.assertIsNone(p.fetch_source_candidate(games[0], "steam_official")[1])
        self.assertEqual(p.fetch_name_candidates(games[0], network=False).selected.name, "反恐精英2")

    def test_short_titles_do_not_use_machine_cache_or_request(self):
        with mock.patch.object(translate, "http_json") as network:
            for i, name in enumerate(["AIR", "UNI", "Ib", "PEAK", "TTV2", "CLANNAD"]):
                g = GameInfo(i, name, "game")
                p._cache_put(i, "name", "mymemory", dict(p._result("错误译名"), query=name))
                self.assertIsNone(p.fetch_source_candidate(g, "mymemory")[1])
                self.assertIsNone(p._fetch_mymemory(g, None, 5)["candidate"])
                self.assertIsNone(p._make_candidate("mymemory", g, "错误译名"))
                self.assertEqual(list(p._phase_results([g], "mymemory", None, 5, {}, None)),
                                 [(i, "unsupported-title", None)])
            network.assert_not_called()
        self.assertTrue(p._machine_eligible("The Lost World"))

    def test_reselect_does_not_reintroduce_bad_legacy_candidates(self):
        st = state.State()
        st.set_app(2983250, orig_name="AIR", name_candidates=[dict(source="mymemory", name="空气")])
        st.set_app(730, name_candidates=[dict(source="steam_official", name="反恐精英：全球攻势")])
        self.assertEqual(p.reselect_cached_candidates(st, []), 0)

    def test_manual_title_never_overwritten_by_dictionary(self):
        st = state.State()
        st.set_app(730, source="manual", zh_name="我喜欢的名字")
        g = GameInfo(730, "Counter-Strike 2", "game")
        self.assertEqual(p.translate_games_v2([g], st, force=True)[730], "locked")
        self.assertEqual(st.get_app(730)["zh_name"], "我喜欢的名字")
