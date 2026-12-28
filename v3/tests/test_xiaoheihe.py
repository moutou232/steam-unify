from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from steam_zh import providers


def game(appid=1145360, name="Hades"):
    return SimpleNamespace(appid=appid, name=name, official_zh="")


class XiaoheiheFetchTests(unittest.TestCase):
    def test_direct_share_no_failed_detail_request(self):
        page = "<title>\n 哈迪斯\n </title>heybox://opengame?appid=1145360&game_type=pc"
        with mock.patch.object(providers, "_text", return_value=(200, page)) as text:
            result = providers._fetch_xiaoheihe(game(), None, 5.0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["candidate"]["name"], "哈迪斯")
        text.assert_called_once_with(
            "https://api.xiaoheihe.cn/game/get_game_detail_share/?steam_appid=1145360", None, 5.0)

    def test_wrong_game_never_accepted(self):
        page = "<title>哈迪斯2</title>heybox://opengame?appid=1145350&game_type=pc"
        with mock.patch.object(providers, "_text", return_value=(200, page)):
            result = providers._fetch_xiaoheihe(game(), None, 5.0)
        self.assertEqual(result["status"], "wrong-appid")
        self.assertIsNone(result["candidate"])

    def test_share_page_og_fallback(self):
        page = ('<meta content="哈迪斯 - 小黑盒" property="og:title">'
                'heybox://opengame?appid=1145360&game_type=pc')
        with mock.patch.object(providers, "_text", return_value=(200, page)):
            result = providers._fetch_xiaoheihe(game(), None, 5.0)
        self.assertEqual(result["candidate"]["name"], "哈迪斯")

    def test_english_only_is_not_a_candidate(self):
        page = "<title>Hades</title>heybox://opengame?appid=1145360&game_type=pc"
        with mock.patch.object(providers, "_text", return_value=(200, page)):
            result = providers._fetch_xiaoheihe(game(), None, 5.0)
        self.assertIsNone(result["candidate"])
        self.assertEqual(result["status"], "no-cjk")

    def test_old_failed_cache_is_ignored(self):
        old = providers._MEMORY_CACHE
        try:
            providers._MEMORY_CACHE = {
                "1145360:name:xiaoheihe": {
                    "status": "failed",
                    "at": providers.time.time(),
                }
            }
            self.assertIsNone(providers._cache_get(1145360, "name", "xiaoheihe"))
        finally:
            providers._MEMORY_CACHE = old

    def test_community_before_single_game_store(self):
        self.assertLess(providers.DEFAULT_SOURCE_ORDER.index("xiaoheihe"), providers.DEFAULT_SOURCE_ORDER.index("steam_store"))
        items = [
            providers.NameCandidate("steam_store", "商店名", 0.92),
            providers.NameCandidate("xiaoheihe", "黑盒名", 0.90),
        ]
        ordered = providers.order_name_candidates(items)
        self.assertEqual(ordered[0].source, "xiaoheihe")


if __name__ == "__main__":
    unittest.main()
