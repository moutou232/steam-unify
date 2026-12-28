"""Exercise the redesigned desktop without connecting to Steam."""

import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from steam_zh import gui, state, service, ui_widgets, collection_plan
from steam_zh.metadata import GameInfo


class LayoutTests(unittest.TestCase):
    def test_dynamic_columns(self):
        for width in (495, 520, 770, 810, 1310):
            for mode in ("names", "categories"):
                cols = ui_widgets.columns_for(mode, width)
                self.assertEqual(sum(c[2] for c in cols), width)
                self.assertIn("zh" if mode == "names" else "categories", [c[0] for c in cols])

    def test_selected_reset_keeps_other_games(self):
        st = state.State()
        for i in (11, 12):
            st.set_app(i, source="original", zh_name="保留", restored=True)
        with patch.object(st, "save"):
            self.assertEqual(service.reset_undo_names(SimpleNamespace(state=st), appids={11}), 1)
        self.assertEqual(st.get_app(11)["zh_name"], "")
        self.assertEqual(st.get_app(12)["zh_name"], "保留")


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        for p in (
            patch.object(gui.SteamZhApp, "reload"),
            patch.object(gui.SteamZhApp, "apply_window_mode"),
            patch.object(gui.SteamZhApp, "_maybe_first_run"),
            patch.object(state, "SETTINGS_PATH", folder / "settings.json"),
            patch.object(state, "STATE_PATH", folder / "state.json"),
            patch.object(
                collection_plan,
                "read_live_collections",
                return_value=[collection_plan.PlanCollection("动作", [11])],
            ),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.close_root)
        app = self.app = gui.SteamZhApp(self.root)
        games = [GameInfo(11, "Sample One", "Game", installed=True), GameInfo(12, "Sample Two", "Game")]
        app.ctx = service.Context(SimpleNamespace(root=folder), state.State(), games)
        app.ctx.state.set_app(11, zh_name="样例游戏", source="dictionary", orig_name="Sample One")
        app.games_by_id = {g.appid: g for g in games}
        app.refresh_table()
        app.refresh_sidebar()
        self.root.update_idletasks()

    def close_root(self):
        # Tk timers otherwise outlive the test root and fire in the next test.
        for job in self.root.tk.call("after", "info"):
            self.root.tk.call("after", "cancel", job)
        self.root.destroy()

    def tearDown(self):
        self.assertFalse(self.errors)

    def test_overview_and_filters(self):
        app = self.app
        self.assertEqual(app.details.appid, 11)
        self.assertFalse(app.selected_appids())
        app._set_workspace("categories")
        self.assertEqual(
            [row[0] for row in app.overview.values],
            ["all", "categorized", "uncategorized", "installed"],
        )
        for key, expected in (
            ("installed", [11]),
            ("missing", [12]),
            ("collection:动作", [11]),
            ("uncategorized", [12]),
            ("all", [11, 12]),
        ):
            app.sidebar.choose(key)
            self.assertEqual([r.appid for r in app.table.rows], expected)
        app._toggle_inspector()
        app._toggle_inspector()
        app._set_workspace("names")
        self.assertEqual(len(app.overview.values), 4)
        app.search_var.set("样例")
        app.refresh_table()
        self.assertEqual(len(app.table.rows), 1)
        app._set_busy(True)
        self.assertTrue(app.buttons["auto_translate"].disabled)
        app._set_busy(False)
        self.assertFalse(app.buttons["auto_translate"].disabled)

    def test_context_translation_is_scoped(self):
        app = self.app
        app.table.set_checked({12})
        self.assertEqual(app.details.appid, 12)
        with (
            patch.object(gui.messagebox, "askyesno", return_value=True),
            patch.object(app, "run_task", side_effect=lambda name, work: work()),
            patch.object(service, "auto_translate") as translate,
        ):
            app.on_translate(selected=True)
            self.assertEqual([g.appid for g in translate.call_args.kwargs["games"]], [12])

    def test_settings_sections_and_local_name_edit(self):
        app = self.app
        dialog = gui.SettingsDialog(app)
        for i in range(3):
            dialog.show_page(i)
            self.assertTrue(dialog.tabs[i].active)
        self.assertIn("source_priority", app.settings)
        self.assertIn("lock_appinfo", dialog.vars)
        dialog.destroy()
        record = app.ctx.state.get_app(11)
        editor = gui.NameEditDialog(app, app.games_by_id[11], record)
        editor.name_var.set("编辑后")
        editor.save()
        self.assertEqual(record["zh_name"], "编辑后")
        self.assertFalse(record["applied"])
        self.assertEqual(app.table.rows[0].zh, "编辑后")

    def test_checkboxes_override_preview_and_counts_are_scoped(self):
        app = self.app
        app.table._key_move(1)
        self.assertEqual(app.details.appid, 11)
        app.table.set_checked({12})
        self.assertEqual(app.selected_appids(), {12})
        self.assertEqual(app.details.appid, 11)
        self.assertEqual(service.counts(app.ctx, games=[app.games_by_id[12]])["dictionary"], 0)
        self.assertIn("已勾选", app.sel_var.get())
        app.table.clear_checked()
        self.assertEqual(app.selected_appids(), {11})

    def test_library_label_sort_and_sidebar_reset_search(self):
        app = self.app
        self.assertTrue(app.table.rows[1].local_name)
        self.assertFalse(app.table.rows[0].local_name)
        app.on_sort("game")
        self.assertEqual(app.table.rows[0].appid, 11)
        app.search_var.set("none")
        app.sidebar.choose("installed")
        self.assertFalse(app.search_var.get())
        self.assertEqual(len(app.table.rows), 1)
        self.assertIsNone(app._refresh_after)

    def test_bulk_skip_requires_confirmation_and_refreshes_navigation(self):
        app = self.app
        app.ctx.state.set_app(99, zh_name="库外记录")
        with patch.object(gui.messagebox, "askyesno", return_value=False):
            self.assertEqual(app._skip_unknown_originals(), 0)
        with patch.object(gui.messagebox, "askyesno", return_value=True):
            self.assertEqual(app._skip_unknown_originals(), 1)
        self.assertFalse(app.ctx.state.is_skipped(99))
        self.assertIn(("skipped", "已跳过", 1), app.sidebar.rows)

    def test_cancel_collection_does_not_schedule_write_or_change_selection(self):
        app = self.app
        app.sidebar.choose("collection:动作")
        app.table.set_checked({11})
        with (
            patch.object(gui.simpledialog, "askstring", return_value="新集合"),
            patch.object(gui.messagebox, "askyesno", return_value=False) as ask,
            patch.object(app, "run_task") as run,
        ):
            app.on_new_collection()
            app.on_add_to_collection()
            app.on_remove_from_collection()
            app.on_rename_collection()
            app.on_delete_collection()
            self.assertEqual(ask.call_count, 5)
            run.assert_not_called()
            self.assertEqual(app._collection_name, "动作")

    def test_priority_modal_returns_to_settings(self):
        dialog = gui.SettingsDialog(self.app)
        dialog.open_source_priority()
        child = self.root.grab_current()
        self.assertIs(child.master, dialog)
        child._save()
        self.assertIs(self.root.grab_current(), dialog)
        dialog.destroy()

    def test_log_and_task_cancellation(self):
        app = self.app
        app._append_log("失败 0")
        self.assertFalse(app.log_visible)
        app._active_task = "apply"
        app._set_busy(True)
        self.assertFalse(app.cancel_btn.winfo_manager())
        app._active_task = "translate"
        app._set_busy(True)
        self.assertEqual(app.cancel_btn.winfo_manager(), "pack")
        app.on_cancel()
        self.assertTrue(app.cancel_btn.disabled)
        app._set_busy(False)

    def test_batch_undo_keeps_unrelated_records_and_restores_locks(self):
        app = self.app
        rec = app.ctx.state.get_app(11)
        rec.update(categories=["策略"], category_locked=False, category_scores={"策略": 3})
        old = dict(rec)
        app.ctx.state.set_app(12, categories=["动作"])
        other = dict(app.ctx.state.get_app(12))
        preview = service.batch_preview(app.ctx, {11, 12}, ["动作"], "replace")
        snapshot = service.batch_apply(app.ctx, preview)
        self.assertEqual(app.ctx.state.get_app(12), other)
        rec["zh_name"] = "刚编辑"
        service.batch_undo(app.ctx, snapshot)
        self.assertEqual(rec, dict(old, zh_name="刚编辑"))

    def test_description_cancel_preserves_completed_entries(self):
        from steam_zh import descriptions

        with (
            patch.object(descriptions, "load_cache", return_value={}),
            patch.object(descriptions, "save_cache") as save,
            patch.object(descriptions, "fetch_one", return_value="简介") as fetch,
        ):
            result = descriptions.fetch_many([11, 12], delay=0, should_stop=lambda: fetch.called)
            self.assertEqual(result, {"11": "简介"})
            save.assert_called_once_with(result)

    def test_plan_skip_unmatched_and_warn_before_replace(self):
        app = self.app
        app.settings["restart_steam"] = False
        rows = [
            collection_plan.MatchedCollection(collection_plan.PlanCollection("动作", [11]), [11], [12]),
            collection_plan.MatchedCollection(collection_plan.PlanCollection("无匹配", []), [], [13]),
        ]
        preview = collection_plan.Preview(collection_plan.Plan("测试", []), rows)
        dialog = gui.PlanImportDialog(app, preview, self.fail)
        self.assertFalse(dialog.restart_var.get())
        dialog._all("replace")
        self.assertEqual(rows[1].action, "skip")
        with patch.object(gui.messagebox, "askyesno", return_value=False) as ask:
            dialog._confirm()
            self.assertIn("1 条未匹配", ask.call_args.args[1])
            self.assertTrue(dialog.winfo_exists())
        dialog.destroy()

    def test_undo_uses_snapshot_without_store_preparation(self):
        app = self.app
        app.settings["use_network"] = True
        app.ctx.state.set_app(11, applied=True, orig_verified=True, orig_name="商店名")
        with (
            patch.object(app, "run_task") as run,
            patch.object(gui.messagebox, "showwarning") as warn,
            patch.object(gui.messagebox, "askyesno", return_value=True) as confirm,
            patch.object(gui.simpledialog, "askstring", return_value="复原"),
        ):
            app.on_undo_all("names")
            warn.assert_called_once()
            run.assert_not_called()
            app.ctx.state.set_app(12, pre_apply_name="自定义名", applied=True)
            app.on_undo_all("names")
            self.assertIn("缺少改名前快照、将跳过：1", confirm.call_args.args[1])
            self.assertEqual(run.call_args.args[0], "undo_all")

    def test_presets_scope_and_review_without_applying(self):
        app = self.app
        app.table.set_checked({11})
        app._set_workspace("categories")
        app.buttons["presets"].invoke()
        dialog = self.root.grab_current()
        self.assertTrue(dialog.scoped.get())
        dialog.include_missing.set(True)
        for key in dialog.buttons:
            dialog.select(key)
            self.assertEqual([c.appids for c in dialog.plan.collections], [[11]])
        dialog.scoped.set(False)
        dialog.refresh()
        self.assertEqual(dialog.plan.collections[0].appids, [11, 12])
        dialog.destroy()
