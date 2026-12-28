"""Tk motion regressions. Only synthetic widgets and in-memory tasks are used."""

import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from steam_zh import ui_anim, ui_components, ui_sidebar, ui_widgets


class MotionFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(ui_anim.set_motion_mode, ui_anim.MOTION_MODE)
        ui_anim.set_motion_mode("full")
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.clock = ui_anim.MotionClock.shared(self.root)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def tick(self, ms=100):
        self.root.after(ms, self.root.quit)
        self.root.mainloop()

    def test_shared_timer_survives_chaining_and_stops_when_idle(self):
        a = ui_anim.Animator(self.root)
        b = ui_anim.Animator(tk.Frame(self.root))
        self.assertIs(a.clock, b.clock)
        events = []

        def chain():
            b.animate(30, lambda t: events.append(t))
            self.assertIsNone(self.clock._tick_id)

        a.animate(1, lambda t: None, chain)
        job = self.clock._tick_id
        b.animate(250, lambda t: self.fail("replaced tween ran"))
        self.assertEqual(job, self.clock._tick_id)
        self.tick(150)
        self.assertEqual(events[-1], 1.0)
        self.assertFalse(a.active or b.active)
        self.assertIsNone(self.clock._tick_id)

    def test_off_finishes_without_scheduling_even_with_delay(self):
        ui_anim.set_motion_mode("off")
        events = []
        self.clock.animate(200, events.append, lambda: events.append("done"), delay=100)
        self.assertEqual(events, [1.0, "done"])
        self.assertIsNone(self.clock._tick_id)

    def test_reduced_skips_movement_and_shortens_color(self):
        ui_anim.set_motion_mode("reduced")
        self.assertEqual(ui_anim.duration(300), 90)
        var = tk.BooleanVar(self.root, False)
        switch = ui_components.ToggleSwitch(self.root, var)
        switch._toggle()
        self.assertTrue(var.get())
        self.assertEqual(switch._t, 1.0)
        self.assertIsNone(self.clock._tick_id)

    def test_destroy_or_change_mode_during_motion(self):
        child = tk.Frame(self.root)
        dead = ui_anim.Animator(child)
        dead.animate(500, lambda t: self.fail("destroyed widget updated"))
        child.destroy()
        events = []
        self.clock.animate(500, events.append, delay=500)
        ui_anim.set_motion_mode("off")
        self.tick(65)
        self.assertEqual(events, [1.0])
        self.assertFalse(dead.active)
        self.assertIsNone(self.clock._tick_id)

    def test_progress_never_resumes_after_reset(self):
        bar = ui_components.TaskProgress(self.root)
        with patch.object(bar, "start", wraps=bar.start) as start:
            bar.report()
            bar.report()
            start.assert_called_once()
            bar.report(25, 100)
            bar.report(75, 100)
            self.assertTrue(bar._motion.active)
            bar.report(1, 10)
            self.assertEqual(float(bar["value"]), 10)
            bar.report(8, 10)
            bar.reset()
            self.tick()
            self.assertEqual(float(bar["value"]), 0)
            for mode in ("reduced", "off"):
                ui_anim.set_motion_mode(mode)
                bar.report()
                bar.report(3, 4)
                self.assertEqual(float(bar["value"]), 75)
                self.assertFalse(bar._motion.active)
            start.assert_called_once()

    def test_action_retarget_and_disable_preserve_command(self):
        command = Mock()
        parent = tk.Frame(self.root, bg="#101010")
        button = ui_sidebar.Action(parent, "操作", command, icon="pane")
        button.draw()
        with patch.object(button, "winfo_ismapped", return_value=True):
            button._flag("hover", True)
            button.invoke()
            command.assert_called_once()
            button._flag("hover", False)
            button.configure(state="disabled")
            button.invoke()
            self.tick()
            self.assertEqual(button._painted, button._palette())
            command.assert_called_once()

    def test_hover_preserves_canvas_items_and_selection(self):
        table = ui_widgets.TagTable(self.root)
        table.rows = [ui_widgets.TableRow(i, "", f"Example {i}", [], "", "", False) for i in (1, 2)]
        table.checked = {2}
        table.render()
        self.tick(70)  # Let the initial Canvas configure/scroll callback settle.
        old = table.canvas.find_all()
        with patch.object(table, "render") as render:
            for aid in (1, 2, 1, None):
                table._hover_row(aid)
            self.tick(160)
            render.assert_not_called()
        self.assertEqual(table.canvas.find_all(), old)
        self.assertEqual(table.active_ids(), {2})
        for aid, expected in [(1, ui_widgets.PANEL), (2, ui_widgets.HOVER)]:
            self.assertEqual(table.canvas.itemcget(table._backgrounds[aid], "fill"), expected)

    def test_scroll_keeps_hover_under_stationary_pointer(self):
        table = ui_widgets.TagTable(self.root)
        table.set_rows([ui_widgets.TableRow(i, "", f"Game {i}", [], "", "", False) for i in range(20)])
        self.tick(70)
        event = tk.Event()
        event.widget, event.x, event.y, event.delta, event.state = table.canvas, 0, 0, -120, 0
        table._on_motion(event)
        self.assertEqual(table.hover_appid, 0)
        for index, mode in enumerate(("full", "reduced", "off"), 1):
            ui_anim.set_motion_mode(mode)
            table._on_wheel(event)
            self.tick(180)
            self.assertEqual(table.hover_appid, index)
            self.assertEqual(table.canvas.itemcget(table._backgrounds[index], "fill"), ui_widgets.HOVER)
        table._on_leave(event)
        table.render()
        self.assertIsNone(table.hover_appid)

    def test_destroy_cancels_pending_scroll_and_hide_callbacks(self):
        table = ui_widgets.TagTable(self.root)
        table._schedule_render()
        for bar in (table.vsb, table.hsb):
            bar._schedule_hide()
        jobs = {table._scroll_render, table.vsb._hide_after, table.hsb._hide_after}
        self.assertTrue(jobs.issubset(self.root.tk.call("after", "info")))
        table.destroy()
        self.assertTrue(jobs.isdisjoint(self.root.tk.call("after", "info")))

    def test_open_menu_does_not_delay_click_or_double_invoke(self):
        command = Mock()
        anchor = tk.Frame(self.root)
        popup = ui_components.AnimatedPopup(self.root, anchor, [("操作", None, command)])
        popup._schedule_focus_check()
        popup._pick_row(popup.rows[0])
        popup._pick_row(popup.rows[0])
        self.assertFalse(popup.winfo_exists())
        self.tick()
        command.assert_called_once()
        self.assertIsNone(self.clock._tick_id)

