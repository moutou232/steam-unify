"""Offline examples of the live responses observed during provider checks."""

import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from steam_zh import providers as p, state, translate
from steam_zh.metadata import GameInfo


class OnlineSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for module, attr, value in [
            (p, "_MEMORY_CACHE", {}), (p, "_CACHE_DIRTY", 0),
            (p, "CACHE_PATH", Path(temp.name) / "cache.json"),
            (state, "STATE_PATH", Path(temp.name) / "state.json"),
            (translate, "load_dictionary", lambda: {}),
            (p, "_text", mock.Mock(side_effect=AssertionError("unexpected network"))),
            (translate, "http_json", mock.Mock(side_effect=AssertionError("unexpected network"))),
        ]:
            patch = mock.patch.object(module, attr, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.game = GameInfo(1145360, "Hades", "Game")
        self.st = state.State()

    def test_search_disambiguates_sequels(self):
        body = ('<a href="https://www.3dmgame.com/games/hades2/">黑帝斯2</a>'
                '<a href="/games/hades/"><em>哈迪斯</em>：地狱之战</a>')
        self.assertEqual(p._parse_3dm(self.game, body, "").name, "哈迪斯：地狱之战")
        sequel = GameInfo(1145350, "Hades II", "Game")
        self.assertEqual(p._parse_3dm(sequel, body, "").name, "黑帝斯2")

    def test_search_no_match_and_foreign_host(self):
        body = ('<a href="https://example.org/games/hades/">哈迪斯</a>'
                '<a href="/games/unrelated/">不相关游戏</a>')
        self.assertIsNone(p._parse_3dm(self.game, body, ""))
        with mock.patch.object(p, "_text", side_effect=[(200, body), (200, "<span>（Other）</span>")]):
            self.assertIsNone(p._fetch_3dm(self.game, None, 5)["candidate"])

    def test_short_slug_requires_title_match(self):
        g = GameInfo(2358720, "Black Myth: Wukong", "Game")
        body = '<a href="/games/hshwk/">黑神话：悟空</a>'
        with mock.patch.object(p, "_text", side_effect=[
            (200, body), (200, "<span>（Black Myth: Wukong）</span>")
        ]):
            self.assertEqual(p._fetch_3dm(g, None, 5)["candidate"]["name"], "黑神话：悟空")

    def test_invalid_titles(self):
        for title in ["请先登录", "安全验证", "访问受限", "ゼルダの伝説", "游戏\ufffd", "中文\x00名"]:
            self.assertIsNone(p._make_candidate("xiaoheihe", self.game, title))

    def test_machine_rejects_censored_wrong_numbers_and_quota(self):
        g = GameInfo(1091500, "Cyberpunk 2077", "Game")
        for title in ["赛博X克2077", "赛博朋克2078", "赛博朋克", "MYMEMORY WARNING 超额"]:
            with mock.patch.object(translate, "http_json", return_value={
                "responseStatus": 200, "responseData": {"translatedText": title}
            }):
                self.assertIsNone(p._fetch_mymemory(g, None, 5)["candidate"])
        with mock.patch.object(translate, "http_json", return_value={"responseStatus": 429}):
            self.assertEqual(p._fetch_mymemory(g, None, 5)["status"], "http 429")

    def test_store_does_not_mix_up_sources(self):
        with mock.patch.object(translate, "http_json", return_value={
            "1145360": {"success": True, "data": {"steam_appid": 1145360, "name": "Hades"}}
        }) as call:
            res = p._fetch_steam_store(self.game, None, 2.5)
            self.assertEqual(res["status"], "no-cjk")
            call.assert_called_once()
            self.assertIn("store.steampowered.com", call.call_args.args[0])
            self.assertEqual(call.call_args.kwargs["timeout"], 2.5)

    def test_china_and_store_appid(self):
        with mock.patch.object(translate, "http_json", return_value={
            "1145360": {"success": True, "data": {"steam_appid": 1145350, "name": "哈迪斯2"}}
        }):
            self.assertEqual(p._fetch_steam_china(self.game, None, 2)["status"], "wrong-appid")
            self.assertEqual(p._fetch_steam_store(self.game, None, 2)["status"], "wrong-appid")

    def test_browse_response_by_id_not_position(self):
        response = {"response": {"store_items": [
            {"appid": 3, "name": "不应采纳", "success": 15},
            {"appid": 2, "name": "游戏二", "success": 1},
            {"appid": 99, "name": "多余游戏", "success": 1},
        ]}}
        with mock.patch.object(translate, "http_json", return_value=response):
            items = p._browse_items([1, 2, 3], None, 5)
        self.assertEqual(set(items), {1, 2, 3})
        self.assertIsNone(items[1]["candidate"])
        self.assertIsNone(items[3]["candidate"])
        self.assertEqual(items[2]["candidate"]["name"], "游戏二")

    def test_batch_and_cache_writes(self):
        games = [GameInfo(i, f"Game {i}", "game") for i in range(1, 82)]
        def browse(ids, proxy, timeout):
            return {i: p._result(f"游戏 {i}") for i in ids}
        with mock.patch.object(p, "_browse_items", side_effect=browse) as api, \
             mock.patch.object(p, "_save_cache", wraps=p._save_cache) as save:
            for st in [self.st, state.State()]:
                res = p.translate_games_v2(games, st, priority_order=["steam_browse"])
                self.assertEqual(set(res.values()), {"steam_browse"})
                self.assertEqual(st.get_app(81)["zh_name"], "游戏 81")
                self.assertEqual(api.call_count, 3)
                self.assertEqual(save.call_count, 3)

    def test_rate_limit_switches_to_official_without_retrying_whole_library(self):
        games = [GameInfo(i, "Game", "Game", localized={"schinese": "本地名"}) for i in range(60)]
        fail = mock.Mock(side_effect=urllib.error.HTTPError("url", 429, "", None, None))
        with mock.patch.dict(p.PROVIDER_FUNCS, {"xiaoheihe": fail}):
            res = p.translate_games_v2(games, self.st, priority_order=["xiaoheihe"])
        self.assertGreater(fail.call_count, 0)
        self.assertLessEqual(fail.call_count, 4)
        self.assertEqual(set(res.values()), {"steam_official"})
        self.assertFalse(p.CACHE_PATH.exists())

    def test_local_priority_avoids_network(self):
        self.game.localized = {"schinese": "哈迪斯"}
        with mock.patch.dict(p.PROVIDER_FUNCS, {"xiaoheihe": mock.Mock()}) as funcs:
            res = p.translate_games_v2([self.game], self.st, priority_order=["steam_official"])
            funcs["xiaoheihe"].assert_not_called()
        self.assertEqual(res[1145360], "steam_official")

    def test_old_steamdb_priority_maps_to_valve(self):
        order = p.normalize_priority_order(["3dm", "steamdb", "steam_browse"])
        self.assertEqual(order[:2], ["3dm", "steam_browse"])
        self.assertNotIn("steamdb", order)
        self.assertEqual(order.count("steam_browse"), 1)

    def test_probe_uses_six_live_calls_without_writing_state(self):
        funcs = {s: mock.Mock(return_value=p._result(
            "哈迪斯" if s == "3dm" else "刀塔 2" if s == "steam_china" else "黑神话：悟空"
        )) for s in p.PROVIDER_FUNCS}
        with mock.patch.dict(p.PROVIDER_FUNCS, funcs):
            res = p.probe_sources()
        self.assertEqual(len(res), 6)
        self.assertTrue(all(r["status"] == "ok" for r in res.values()))
        self.assertTrue(all(f.call_count == 1 for f in funcs.values()))
        self.assertFalse(p.CACHE_PATH.exists())
        self.assertFalse(state.STATE_PATH.exists())

    def test_edit_during_request_takes_precedence(self):
        def edit(*args):
            self.st.set_app(1145360, zh_name="手动", name_selected_by="manual")
            return p._result("自动")
        with mock.patch.dict(p.PROVIDER_FUNCS, {"xiaoheihe": edit}):
            status = p.translate_games_v2([self.game], self.st, priority_order=["xiaoheihe"])
        self.assertEqual(status[1145360], "locked")
        self.assertEqual(self.st.get_app(1145360)["zh_name"], "手动")

    def test_force_keeps_hand_selected_title(self):
        self.st.set_app(1145360, zh_name="手动", source="manual")
        p.translate_games_v2([self.game], self.st, force=True)
        self.assertEqual(self.st.get_app(1145360)["zh_name"], "手动")
