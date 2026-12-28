"""Portable rule sharing must not copy a sender's inventory."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from steam_zh import catalog, collection_plan, presets, state
from steam_zh.metadata import GameInfo
from tests.test_collection_plan import make_ctx


class PublicPlanTests(unittest.TestCase):
    def test_dynamic_import_uses_recipient_only(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            ctx = make_ctx(folder)
            ctx.games = [
                GameInfo(1086940, "Recipient only", "game"),
                GameInfo(10, "Skip", "game"),
                GameInfo(300, "Tool", "Tool"),
                GameInfo(999999999, "New release", "game", developers=["New team"]),
            ]
            ctx.state.set_app(10, skipped=True)
            path = folder / "template.zip"
            sender = presets.universal("developer", compact=False)
            collection_plan.export_plan(sender, path)
            read = collection_plan.read_plan(path)
            preview = collection_plan.match_plan(ctx, read)
            self.assertEqual(
                {c.plan.name for c in preview.collections}, {"开发 · Larian Studios", "开发 · New team"}
            )
            self.assertEqual({a for c in preview.collections for a in c.appids}, {1086940, 999999999})
            self.assertEqual(preview.plan.supplemented, {1086940})
            self.assertEqual(ctx.games[0].developers, [])

    def test_export_all_presets_contains_options_only(self):
        with tempfile.TemporaryDirectory() as td:
            for key in presets.PRESETS:
                plan = presets.universal(key, include_missing=True)
                path = Path(td) / "universal.zip"
                collection_plan.export_plan(plan, path)
                with zipfile.ZipFile(path) as z:
                    payload = json.loads(z.read("plan/collections.json"))
                    self.assertEqual(
                        payload,
                        dict(schema=2, preset={"key": key, "compact": True, "include_missing": True}),
                    )
                    self.assertEqual(json.loads(z.read("plan/manifest.json"))["games_count"], 0)
                self.assertEqual(collection_plan.read_plan(path).preset, plan.preset)

    def test_unrecognized_rules_not_accepted(self):
        for key in ("nonexistent", None, [], {}):
            with self.assertRaises(collection_plan.PlanError):
                presets.universal(key)
        with self.assertRaises(collection_plan.PlanError):
            presets.universal("genre", compact="yes")

    def test_catalog_offline_and_local_precedence(self):
        self.assertGreater(catalog.bundled().count, 140000)
        g = GameInfo(620, "Portal 2", "game", developers=["Local"], tags=[699])
        self.assertEqual(presets.labels_for(g, "developer"), (["Local"], ""))
        self.assertEqual(presets.labels_for(g, "genre"), (["竞速驾驶"], ""))
        self.assertEqual(presets.labels_for(g, "franchise")[1], "inferred")
        g.franchises = ["Official"]
        self.assertEqual(presets.labels_for(g, "franchise"), (["Official"], ""))

    def test_missing_archive_falls_back_to_local_only(self):
        with tempfile.TemporaryDirectory() as td:
            empty = catalog.Catalog(Path(td) / "missing.zip")
            self.assertEqual(empty.count, 0)
            self.assertEqual(empty.lookup(100), ({}, "", ""))
