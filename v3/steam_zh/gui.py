from __future__ import annotations

import os
import queue
import re
import threading
import time
import traceback
import webbrowser
import ctypes
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import (
    apply,
    backup_bundle,
    collection_actions,
    category_state,
    descriptions,
    guard,
    paths,
    providers,
    scoring,
    service,
    steamenv,
    undo,
    ui_widgets,
)
from .gui_dialogs import (
    APP_TITLE,
    BG,
    FG,
    MUTED,
    PANEL,
    PANEL2,
    SOURCE_LABEL,
    STATUS_FILTERS,
    ACCENT,
    AboutDialog,
    BatchCategoryDialog,
    CategoryPickerDialog,
    NameDriftDialog,
    NameEditDialog,
    SettingsDialog,
)
from .state import APP_VERSION, State, stage_name
from .gui_plan_dialogs import PlanImportDialog
from .gui_presets import PresetDialog
from .ui_anim import Animator, set_motion_mode
from .ui_components import toast, RoundedSurface, RoundedField, AnimatedSelect, TaskProgress
from .ui_sidebar import SidebarList, Action, Summary, ICONS
from .ui_details import GameDetails
from . import ui_theme as T, ui_art
from . import collection_plan

# The two workspaces shown in the tab bar and the 视图 menu.  "全部" was
# removed in v3.1.4: applying names lives on the 翻译名称 workspace.
WORKSPACES: list[tuple[str, str]] = [
    ("names", "名称翻译"),
    ("categories", "分类整理"),
]
DEFAULT_WORKSPACE = "names"


class SteamZhApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.settings = State.load_settings()
        set_motion_mode(str(self.settings.get("ui_motion") or "full"))
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        w = min(sw, 1380)
        h = min(sh, 880)
        self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")
        self.root.minsize(min(sw, 1060), min(sh - 50, 660))
        self.root.configure(bg=BG)
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#2a475e")
        self.root.option_add("*TCombobox*Listbox.selectForeground", FG)
        self.ctx: service.Context | None = None
        self.busy = False
        self._active_task = ""
        self.cancel_flag = False
        self.games_by_id: dict[int, object] = {}
        self.bus: queue.Queue = queue.Queue()
        self.sort_key = ""
        self.sort_desc = True
        self.log_visible = False
        self.last_batch_snapshot: dict[int, list[str]] | None = None
        self.drift_report = None
        self.workspace = DEFAULT_WORKSPACE
        self._collection_name = ""
        self.inspector_visible = True
        self._source_loading: set[int] = set()
        self._refresh_after = None
        self._originals_running = False
        self._originals_attempted = False
        self.buttons: dict[str, Action] = {}
        self._build_style()
        self._build_ui()
        self.root.after_idle(self.apply_window_mode)
        self.root.after(150, self.apply_window_mode)
        self.root.after(500, self.apply_window_mode)
        self.root.bind("<F11>", lambda _e: self._toggle_fullscreen())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._update_undo_button()
        self.root.after(100, self._poll_bus)
        self.root.after(900, self._maybe_first_run)
        self.reload()

    def _maybe_first_run(self) -> None:
        """Show the author / repo / feedback-group card once per install."""
        if bool(self.settings.get("first_run_done", False)):
            return
        try:
            self._welcome = AboutDialog(self, first_run=True)
        except Exception as exc:
            self._append_log(f"欢迎窗口打开失败：{exc}")
        self.settings["first_run_done"] = True
        try:
            if self.ctx is not None:
                self.ctx.state.save_settings(self.settings)
            else:
                State.load().save_settings(self.settings)
        except Exception as exc:
            self._append_log(f"保存首次启动标记失败：{exc}")

    def apply_window_mode(self) -> None:
        mode = str(self.settings.get("window_mode") or "maximized")
        if mode not in ("maximized", "fullscreen", "windowed"):
            mode = "maximized"
        try:
            self.root.attributes("-fullscreen", False)
        except Exception:
            pass
        if mode == "fullscreen":
            try:
                self.root.attributes("-fullscreen", True)
                return
            except Exception:
                mode = "maximized"
        if mode == "maximized":
            # Fill the Windows work area (excludes taskbar) and keep the native
            # title bar.  This is more reliable than tk's zoomed state here.
            try:

                class _Rect(ctypes.Structure):
                    _fields_ = [
                        ("left", ctypes.c_long),
                        ("top", ctypes.c_long),
                        ("right", ctypes.c_long),
                        ("bottom", ctypes.c_long),
                    ]

                rect = _Rect()
                ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
                w = max(960, rect.right - rect.left - 16)
                h = max(600, rect.bottom - rect.top - 48)
                self.root.geometry(f"{w}x{h}+{rect.left}+{rect.top}")
            except Exception:
                try:
                    self.root.state("zoomed")
                except Exception:
                    pass
            return
        geometry = str(self.settings.get("window_geometry") or "").strip()
        if geometry:
            try:
                self.root.geometry(geometry)
                return
            except Exception:
                pass
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w, h = min(sw, 1380), min(sh, 880)
        self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2)}")

    def _toggle_fullscreen(self) -> None:
        try:
            current = bool(self.root.attributes("-fullscreen"))
        except Exception:
            current = False
        try:
            self.root.attributes("-fullscreen", not current)
        except Exception:
            pass

    def _on_close(self) -> None:
        if self.busy and getattr(self, "_active_task", "") in {
            "apply",
            "undo_all",
            "autofix",
            "guard_repair",
            "guard_apply",
            "restore",
            "import_backup",
            "export_backup",
            "collection_action",
            "plan_apply",
        }:
            self.cancel_flag = True
            self._append_log("正在等待任务安全结束，请稍后再关闭窗口。")
            return
        try:
            mode = str(self.settings.get("window_mode") or "maximized")
            if mode == "windowed" and not self.root.attributes("-fullscreen"):
                self.settings["window_geometry"] = self.root.geometry()
                if self.ctx:
                    self.ctx.state.save_settings(self.settings)
                else:
                    State.load().save_settings(self.settings)
        except Exception:
            pass
        self.root.destroy()

    # ------------------------------------------------------------------ style
    def _build_style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        from . import ui_theme as T

        style.configure(
            ".",
            background=BG,
            foreground=FG,
            fieldbackground=PANEL2,
            bordercolor=T.BORDER,
            lightcolor=T.BORDER,
            darkcolor=T.BORDER,
            font=(T.FONT, 9),
        )
        style.configure(
            "TButton",
            background=T.SURFACE_2,
            foreground=T.TEXT,
            padding=(10, 5),
            borderwidth=0,
            focusthickness=0,
            font=(T.FONT, 9),
        )
        style.map(
            "TButton",
            background=[("active", T.SURFACE_3), ("disabled", "#151d27")],
            foreground=[("disabled", T.DIM)],
            relief=[("pressed", "flat")],
        )
        style.configure(
            "Primary.TButton",
            background=T.PRIMARY,
            foreground="white",
            padding=(14, 6),
            borderwidth=0,
            font=(T.FONT, 9, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[
                ("active", T.PRIMARY_HOVER),
                ("pressed", T.PRIMARY_PRESSED),
                ("disabled", "#26333f"),
            ],
            foreground=[("disabled", T.DIM)],
        )
        style.configure(
            "Accent.TButton",
            background=T.PRIMARY,
            foreground="white",
            padding=(12, 5),
            borderwidth=0,
            font=(T.FONT, 9, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("active", T.PRIMARY_HOVER), ("disabled", "#26333f")],
            foreground=[("disabled", T.DIM)],
        )
        style.configure(
            "Secondary.TButton",
            background=T.SURFACE_2,
            foreground=T.TEXT,
            padding=(10, 5),
            borderwidth=0,
        )
        style.map(
            "Secondary.TButton",
            background=[("active", T.SURFACE_3), ("disabled", "#151d27")],
            foreground=[("disabled", T.DIM)],
        )
        style.configure(
            "Ghost.TButton", background=BG, foreground=T.MUTED, padding=(8, 4), borderwidth=0
        )
        style.map(
            "Ghost.TButton", background=[("active", T.SURFACE_2)], foreground=[("active", T.TEXT)]
        )
        style.configure(
            "Tool.TMenubutton",
            background=T.SURFACE_2,
            foreground=T.TEXT,
            padding=(10, 5),
            borderwidth=0,
        )
        style.map("Tool.TMenubutton", background=[("active", T.SURFACE_3)])
        style.configure("Danger.TButton", background="#40232a", foreground=T.DANGER, padding=(10, 5))
        style.map("Danger.TButton", background=[("active", "#5a2b34")])
        style.configure("Small.TButton", padding=(5, 2), font=(T.FONT, 8), background=T.SURFACE_2)
        style.map("Small.TButton", background=[("active", T.SURFACE_3)])
        style.configure("Group.TLabel", background=BG, foreground=T.MUTED, font=(T.FONT, 8))
        style.configure(
            "Sidebar.Treeview",
            background=T.SURFACE,
            fieldbackground=T.SURFACE,
            foreground=T.TEXT,
            rowheight=30,
            borderwidth=0,
            font=(T.FONT, 9),
        )
        style.map(
            "Sidebar.Treeview",
            background=[("selected", T.SELECTION)],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "TEntry",
            fieldbackground=T.SURFACE_2,
            foreground=T.TEXT,
            bordercolor=T.BORDER,
            insertcolor=T.ACCENT,
            padding=(8, 5),
        )
        style.configure(
            "TCombobox",
            fieldbackground=T.SURFACE_2,
            background=T.SURFACE_2,
            foreground=T.TEXT,
            arrowcolor=T.MUTED,
            selectbackground=T.SURFACE_2,
            selectforeground=T.TEXT,
            bordercolor=T.BORDER,
            padding=(6, 4),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", T.SURFACE_2)],
            foreground=[("readonly", T.TEXT)],
            selectbackground=[("readonly", T.SURFACE_2)],
            selectforeground=[("readonly", T.TEXT)],
        )
        style.configure("TCheckbutton", background=BG, foreground=T.MUTED)
        style.configure("TNotebook", background=T.SURFACE, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background=T.SURFACE_2,
            foreground=T.MUTED,
            padding=(12, 5),
            font=(T.FONT, 9),
        )
        style.map(
            "TNotebook.Tab", background=[("selected", T.SURFACE_3)], foreground=[("selected", T.TEXT)]
        )
        style.configure(
            "TProgressbar", background=T.ACCENT, troughcolor=T.SURFACE_2, borderwidth=0, thickness=4
        )
        style.configure(
            "Vertical.TScrollbar",
            background=T.SURFACE_3,
            troughcolor=T.BG,
            borderwidth=0,
            arrowsize=0,
            width=8,
        )
        style.configure(
            "Horizontal.TScrollbar",
            background=T.SURFACE_3,
            troughcolor=T.BG,
            borderwidth=0,
            arrowsize=0,
        )

    # ------------------------------------------------------------------- UI
    def _on_table_selection(self, _ids: set[int]) -> None:
        self._update_selection_label()
        self._update_action_state()
        self.refresh_inspector()

    def _selected_appid(self) -> int | None:
        if not hasattr(self, "table"):
            return None
        ids = self.table.selected_ids() or self.table.checked_ids()
        return next(iter(ids)) if len(ids) == 1 else None

    def refresh_inspector(self):
        if not hasattr(self, "details") or not self.ctx:
            return
        appid = self._selected_appid()
        rows = self.table.rows
        row = next((r for r in rows if r.appid == appid), None)
        if row is None and not self.table.active_ids() and rows:
            row = rows[0]
        rec = self.ctx.state.get_app(row.appid) if row else {}
        candidates = [item for item in rec.get("name_candidates") or [] if isinstance(item, dict)]
        if candidates != self._inspector_candidates:
            self.details.choice = 0
        self._inspector_candidates = candidates
        self.details.show(row)

    def _fetch_selected_sources(self) -> None:
        appid = self.details.appid
        if self.busy or appid is None or not self.ctx or appid in self._source_loading:
            return
        game = self.games_by_id.get(appid)
        if not game:
            return
        ctx = self.ctx
        self._source_loading.add(appid)
        self.details.draw()
        proxy = str(self.settings.get("proxy") or "").strip() or None

        def work():
            try:
                res = providers.fetch_name_candidates(
                    game,
                    network=bool(self.settings.get("use_network", True)),
                    proxy=proxy,
                    priority_order=self.settings.get("source_priority"),
                )
                if ctx is self.ctx:
                    ctx.state.get_app(appid)["name_candidates"] = providers.candidate_dicts(res)
                    ctx.state.get_app(appid)["name_provider_errors"] = list(res.errors)
                    ctx.state.save()

            except Exception as exc:
                self.bus.put(("log", f"获取译名失败：{exc}"))
            finally:
                self._source_loading.discard(appid)
                self.bus.put(("name_candidates", (appid, None)))

        threading.Thread(target=work, daemon=True).start()

    def _use_selected_candidate(self) -> None:
        if self.busy:
            return
        appid = self.details.appid
        if appid is None or not self.ctx:
            return
        idx = self.details.choice
        if idx < 0 or idx >= len(self._inspector_candidates):
            return
        c = self._inspector_candidates[idx]
        rec = self.ctx.state.get_app(appid)
        stage_name(rec, str(c.get("name") or ""))
        rec["source"] = str(c.get("source") or "manual")
        rec["source_url"] = str(c.get("url") or "")
        rec["name_selected_source"] = rec["source"]
        rec["name_confidence"] = float(c.get("confidence") or 0)
        rec["name_selected_by"] = "manual"
        rec["locked"] = True
        rec["detail"] = f"手动选择：{c.get('label') or rec['source']}"
        self.ctx.state.save()
        self.refresh_table()
        self.refresh_sidebar()
        self._append_log(f"已选择译名：{rec['zh_name']}（{rec['source']}）")

    def _open_selected_source(self) -> None:
        idx = self.details.choice
        if idx < 0 or idx >= len(self._inspector_candidates):
            return
        url = str(self._inspector_candidates[idx].get("url") or "")
        if url.lower().startswith(("https://", "http://")):
            webbrowser.open(url)

    def _fetch_selected_categories(self) -> None:
        appid = self._selected_appid()
        if appid is None or not self.ctx:
            return
        game = self.games_by_id.get(appid)
        if not game:
            return
        proxy = str(self.settings.get("proxy") or "").strip() or None

        def work():
            try:
                evidence = providers.load_category_evidence(
                    game, network=bool(self.settings.get("use_network", True)), proxy=proxy
                )
                game.category_evidence = evidence
                self.bus.put(("category_evidence", (appid, evidence)))
            except Exception as exc:
                self.bus.put(("log", f"获取分类证据失败：{exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _categorize_selected_with_evidence(self) -> None:
        appid = self._selected_appid()
        if appid is None or not self.ctx:
            return
        game = self.games_by_id.get(appid)
        if not game:
            return
        rec = self.ctx.state.get_app(appid)
        res = scoring.classify(
            game,
            description=getattr(game, "description", "") or "",
            extra_names=[str(rec.get("orig_name") or "")],
        )
        category_state.set_categories(
            rec,
            res.categories,
            source="auto",
            scores=res.scores,
            reasons=res.reasons,
            locked=False,
        )
        rec["category_confidence"] = {k: round(v, 3) for k, v in res.scores.items()}
        self.ctx.state.save()
        self.refresh_table()
        self.refresh_sidebar()
        self.refresh_inspector()
        self._append_log(f"宸叉寜鍙傝€冩簮閲嶆柊分类 {game.name}")

    def _build_filters(self, parent):
        self.filter_var = tk.StringVar(value="全部")
        self.category_var = tk.StringVar(value="全部分类")
        self.pane_button = Action(
            parent, "", self._toggle_inspector, icon="pane", nav=True, width=36, height=34
        )
        self.pane_button.active = True
        self.pane_button.pack(side="right", padx=(6, 0))
        self.cat_combo = AnimatedSelect(
            parent, self.category_var, ["全部分类"], command=self._filter_changed, width=117
        )
        self.cat_combo.pack(side="right", padx=(8, 0))
        combo = AnimatedSelect(
            parent, self.filter_var, STATUS_FILTERS, command=self._filter_changed, width=105
        )
        combo.pack(side="right", padx=(8, 0))
        self.search_var = tk.StringVar()
        field = RoundedField(parent, height=34, width=170)
        field.pack(side="left", fill="x", expand=True)
        tk.Label(field.inner, bg=PANEL2, fg=MUTED, text=ICONS["search"], font=(T.ICON, -14)).pack(
            side="left", padx=(9, 5)
        )
        entry = tk.Entry(
            field.inner,
            textvariable=self.search_var,
            bg=PANEL2,
            fg=FG,
            font=(T.FONT, -13),
            insertbackground=FG,
            relief="flat",
            bd=0,
        )
        self.search_entry = entry
        clear = tk.Label(field.inner, bg=PANEL2, fg=MUTED, text="×", cursor="hand2", font=(T.FONT, -17))
        clear.bind("<Button-1>", lambda e: self.search_var.set(""))
        hint = tk.Label(entry, bg=PANEL2, fg=T.DIM, text="搜索游戏或 AppID", font=(T.FONT, -13))
        hint.bind("<Button-1>", self._focus_search)

        def update(*args):
            if self.search_var.get() or entry.focus_get() == entry:
                hint.place_forget()
            else:
                hint.place(x=0, rely=0.5, anchor="w")
            if self.search_var.get():
                clear.pack(side="right", padx=5, before=entry)
            else:
                clear.pack_forget()

        entry.pack(side="left", fill="both", expand=True, padx=3)
        entry.bind("<FocusIn>", update)
        entry.bind("<FocusOut>", update)
        entry.bind("<Escape>", lambda e: self.search_var.set(""))
        self.search_var.trace_add("write", update)
        self.search_var.trace_add("write", lambda *_: self._schedule_table_refresh())
        update()

    def _filter_changed(self):
        category = self.category_var.get()
        self._collection_name = "" if category == "全部分类" else category
        self.sidebar.selected = (
            "collection:" + category
            if self._collection_name
            else next(
                (k for k, title, count in self.sidebar.rows if title == self.filter_var.get()),
                "all" if self.filter_var.get() == "全部" else None,
            )
        )
        self.sidebar.draw()
        self.table.scroll_to_top()
        self.refresh_table()

    # ------------------------------------------------------------- logging
    def log(self, message: str) -> None:
        self.bus.put(("log", str(message)))

    def _append_log(self, message: str) -> None:
        if not hasattr(self, "log_last_var"):
            return
        stamp = time.strftime("%H:%M:%S")
        self.log_last_var.set(f"[{stamp}] {message}")
        if hasattr(self, "log_text"):
            self.log_text.insert("end", f"[{stamp}] {message}\n")
            self.log_text.see("end")
        if not self.log_visible and re.search(r"(?:失败|错误|异常)(?![：: ]*0\b)", message):
            self._toggle_log(force=True)

    def _toggle_log(self, force: bool = False) -> None:
        self.log_visible = force or not self.log_visible
        self.log_toggle_btn.configure(text="收起日志" if self.log_visible else "操作日志")
        start = self._log_height
        target = 178 if self.log_visible else 0
        if self.log_visible:
            self.log_frame.lift()

        def update(t):
            self._log_height = round(start + (target - start) * t)
            if self._log_height:
                self.log_frame.place(
                    relx=0, rely=1.0, anchor="sw", relwidth=1.0, height=self._log_height
                )
            else:
                self.log_frame.place_forget()

        self._log_animator.animate(170, update, spatial=True)

    # --------------------------------------------------------------- tasks
    def _poll_bus(self) -> None:
        progress = None
        try:
            while True:
                kind, payload = self.bus.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "progress":
                    cur, total, msg = payload
                    progress = cur, total
                    if msg:
                        self.header_status.set(msg)
                        self.status_var.set(msg)
                elif kind == "task_done":
                    progress = None
                    name, result = payload
                    self._task_finished(name, result, None)
                elif kind == "task_error":
                    progress = None
                    name, exc, tb = payload
                    self._task_finished(name, None, (exc, tb))
                elif kind == "status":
                    self.header_status.set(payload)
                elif kind == "source_probe":
                    dialog, msg = payload
                    dialog.finish_probe(msg)
                elif kind == "name_candidates":
                    _appid, _res = payload
                    self.refresh_inspector()
                elif kind == "category_evidence":
                    _appid, _evidence = payload
                    self.refresh_inspector()
                elif kind == "originals_done":
                    self._on_originals_done()
                elif kind == "originals_error":
                    self._on_originals_error(str(payload))
        except queue.Empty:
            pass
        if progress and self.busy:
            self.progress.report(*progress)
        self.root.after(120, self._poll_bus)

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        if hasattr(self, "cancel_btn2"):
            self.cancel_btn2.configure(state="normal" if busy else "disabled")
        self._update_undo_button()
        self._update_action_state()

    def _update_undo_button(self) -> None:
        if "undo_batch" not in self.buttons:
            return
        enabled = bool(self.last_batch_snapshot) and not self.busy
        self.buttons["undo_batch"].configure(state="normal" if enabled else "disabled")

    def run_task(self, name: str, func) -> None:
        if self.busy:
            return
        self._active_task = name
        self.cancel_flag = False
        self._set_busy(True)
        self.progress.report()

        def worker():
            try:
                result = func()
            except Exception as exc:
                self.bus.put(("task_error", (name, exc, traceback.format_exc())))
            else:
                self.bus.put(("task_done", (name, result)))

        threading.Thread(target=worker, daemon=True).start()

    def _task_finished(self, name: str, result, error) -> None:
        self.progress.reset()
        self._active_task = ""
        self._set_busy(False)
        if error:
            exc, tb = error
            if name == "originals":
                self._originals_running = False
                self.refresh_table()
            self._append_log(f"操作失败：{exc}")
            self._append_log(tb.strip().splitlines()[-1] if tb else "")
            messagebox.showerror("操作失败", str(exc), parent=self.root)
            self.update_status()
            return
        if name in {"load", "restore", "import_backup", "collection_action", "plan_apply"}:
            self.last_batch_snapshot = None
        if name == "load":
            drift = None
            if isinstance(result, tuple) and len(result) == 2:
                result, drift = result
            self.ctx = result
            self.games_by_id = {g.appid: g for g in self.ctx.games}
            self.refresh_table()
            self.refresh_sidebar()
            self._append_log(
                f"扫描完成：{len(self.ctx.games)} 个条目，"
                f"已安装 {sum(1 for g in self.ctx.games if g.installed)}"
            )
            for warning in getattr(self.ctx, "warnings", [])[:5]:
                self._append_log(f"缓存警告：{warning}")
            self.update_status()
            self._append_log("已跳过启动时自动获取原名；需要时请点“工具 → 补全原名”。")
            if not self.settings.get("auto_translate_new"):
                self._append_log("扫描完成，需要时请点击“自动翻译”。")
            self._on_drift_scan(drift)
            if not self.busy:
                self._maybe_auto_translate_new()
        elif name == "guard_repair":
            res = result
            self._append_log(res.summary())
            if res.repaired:
                self._append_log("名称已回写，Steam 下次启动时会显示中文名。")
            if res.need_close:
                self._append_log(
                    "Steam 正在占用 appinfo 缓存；打开“工具 → 检查名称覆盖”可选择关闭 Steam 后修复。"
                )
            for warning in res.warnings[:5]:
                self._append_log(f"名称回写提示：{warning}")
            self._refresh_drift()
            self._maybe_auto_translate_new()
        elif name == "guard_apply":
            res = result
            self._append_log(res.summary())
            for warning in res.warnings[:5]:
                self._append_log(f"名称修复提示：{warning}")
            self._refresh_drift()
        elif name == "auto_new_translate":
            service.auto_categorize(self.ctx)
            self.refresh_table()
            self.refresh_sidebar()
            self._append_log("启动自动翻译已取消" if self.cancel_flag else "启动自动翻译完成")
            self.update_status()
        elif name == "translate":
            self.refresh_table()
            self.refresh_sidebar()
            self.update_status()
            scope = self._translate_scope
            c = service.counts(self.ctx, games=scope)
            title = "翻译已取消" if self.cancel_flag else "翻译完成"
            summary = (
                f"本次范围 {len(scope)} 款 · 当前结果\n"
                f"官方 {c['official']} · 词典 {c['dictionary']} · 手动 {c['manual']} · "
                f"商店 {c['steam']} · 社区 {c['community']} · 机翻 {c['machine']} · 待翻译 {c['missing']}"
            )
            self._append_log(f"{title} · {summary}")
            messagebox.showinfo(title, summary, parent=self.root)
        elif name == "categorize":
            self.refresh_table()
            self.refresh_sidebar()
            self.update_status()
            self._append_log("自动分类完成（最多 3 个标签）")
        elif name == "apply":
            res, ver = result
            mode = getattr(self, "_last_apply_mode", "both")
            self.refresh_table()
            self.refresh_sidebar()
            self.update_status()
            if ver and (ver.cache_missing_after_restart or ver.verify_failed):
                res.cache_ready = False
                res.cache_missing_after_restart |= ver.cache_missing_after_restart
                res.drifted = ver.drifted
                res.verify_failed = sorted(set(res.verify_failed) | set(ver.verify_failed))
            msg = apply.describe_result(res, mode)
            if ver:
                if getattr(ver, "cache_missing_after_restart", False):
                    msg += "\n\n重启后仍未读到 appinfo 缓存；稍后可用“检查名称覆盖”补写。"
                else:
                    msg += f"\n\n重启后校验：名称 {ver.verified_names} 个，ACF {ver.verified_acfs} 个。"
                    if len(ver.verify_failed) > len(ver.drifted):
                        msg += f"\n另有 {len(ver.verify_failed) - len(ver.drifted)} 个已应用的游戏不在缓存中。"
                    if getattr(ver, "drifted", []):
                        msg += (
                            f"\n有 {len(ver.drifted)} 个名称被 Steam 覆盖，"
                            "可在“工具 → 检查名称覆盖”中回写。"
                        )
                if getattr(ver, "warnings", []):
                    msg += "\n" + "\n".join(ver.warnings[:5])
            if (
                res.cache_missing_after_restart
                or res.verify_failed
                or res.warnings
                or (ver and (ver.verify_failed or ver.warnings or ver.cache_missing_after_restart))
            ):
                messagebox.showwarning("应用结果需检查", msg, parent=self.root)
            else:
                messagebox.showinfo("应用完成", msg, parent=self.root)
            self._append_log(msg.replace("\n", " "))
            if getattr(res, "drifted", []):
                self._append_log(
                    f"有 {len(res.drifted)} 个名称已被 Steam 覆盖，"
                    "已记录；打开“工具 → 检查名称覆盖”可回写。"
                )
        elif name == "undo_all":
            res = result
            self.last_batch_snapshot = None
            self._update_undo_button()
            self.refresh_table()
            self.refresh_sidebar()
            self.update_status()
            msg = (
                f"恢复名称 {res.names_restored} 个，"
                f"清空分类 {res.categories_cleared} 个，"
                f"删除分类收藏集 {res.collections_deleted} 个。"
            )
            if getattr(res, "names_skipped", 0):
                msg += f"\n另有 {res.names_skipped} 个改名前快照或缓存缺失，名称未恢复。"
            if res.warning or res.names_skipped:
                msg += "\n" + "\n".join(res.warning[:5])
                messagebox.showwarning("复原结果需检查", msg, parent=self.root)
            else:
                messagebox.showinfo("复原完成", msg, parent=self.root)
            self._append_log(msg.replace("\n", " "))
        elif name == "autofix":
            res, ver = result
            self.refresh_table()
            self.refresh_sidebar()
            self.update_status()
            msg = (
                apply.describe_result(res, "names")
                if res.names_expected or res.warnings
                else "没有需要回写的已应用名称。"
            )
            self._append_log(msg)
            show = messagebox.showwarning if res.verify_failed or res.warnings else messagebox.showinfo
            show("修复结果", msg, parent=self.root)
        elif name == "restore":
            self.refresh_table()
            self.refresh_sidebar()
            self.update_status()
            self._append_log("还原完成")
            messagebox.showinfo("还原完成", "已从备份恢复原始数据。", parent=self.root)
        elif name == "export_backup":
            self._append_log(f"备份已导出：{result.path}")
            messagebox.showinfo("备份完成", f"已导出到：\n{result.path}", parent=self.root)
        elif name == "import_backup":
            res = result
            self.refresh_table()
            self.refresh_sidebar()
            self.refresh_inspector()
            self.update_status()
            messagebox.showinfo("导入完成", f"已导入 {res.files} 个文件。", parent=self.root)
        elif name == "export":
            self._append_log(f"已导出：{result}")
            messagebox.showinfo("导出完成", f"已导出到：\n{result}", parent=self.root)
        elif name == "collection_action":
            if self._collection_target is not None:
                self._collection_name = self._collection_target
                self.filter_var.set("全部")
                self.search_var.set("")
            self.category_var.set(self._collection_name or "全部分类")
            self.refresh_sidebar()
            self._filter_changed()
            self.update_status()
            self._append_log(f"收藏集操作完成：{result}")
            messagebox.showinfo("收藏集已更新", str(result), parent=self.root)
            toast(self, "收藏集已更新", "success")
        elif name == "plan_apply":
            self.refresh_table()
            self.refresh_sidebar()
            self.refresh_inspector()
            self.update_status()
            summary = f"更新 {result['changed']} 个收藏集，新建 {result['created']} 个。\n备份位置：{result['backup']}"
            self._append_log(f"分类方案已应用：{summary}")
            messagebox.showinfo("方案已应用", summary, parent=self.root)
            toast(self, "分类方案已应用", "success")
        elif name == "fetch_desc":
            self.refresh_table()
            status = "已取消" if self.cancel_flag else "完成"
            self._append_log(f"简介补全{status}，本次补全 {result} 款")
            self.update_status()
        elif name == "originals":
            self._originals_running = False
            self.refresh_table()
            self.refresh_sidebar()
            self.refresh_inspector()
            self.update_status()
            if result is not None:
                self._append_log(
                    f"本次查询 {result.fetched} 个原名，核实 {result.repaired} 个，"
                    f"仍未核实 {len(result.pending)} 个"
                )
        self.update_status()

    def refresh_sidebar(self) -> None:
        if not hasattr(self, "sidebar"):
            return
        if not self.ctx:
            return
        games = self.ctx.games
        recs = self.ctx.state
        total = len(games)
        translated = sum(
            1
            for g in games
            if str(recs.get_app(g.appid).get("zh_name") or "").strip()
            and str(recs.get_app(g.appid).get("source") or "") != "original"
            and not recs.get_app(g.appid).get("skipped")
        )
        originals = [
            recs.get_app(g.appid)
            for g in games
            if recs.get_app(g.appid).get("source") == "original" and not recs.is_skipped(g.appid)
        ]
        restored = sum(1 for rec in originals if undo.is_restored(rec))
        pending_restore = len(originals) - restored
        skipped = sum(1 for g in games if recs.get_app(g.appid).get("skipped"))
        missing = total - translated - restored - pending_restore - skipped
        applied = sum(1 for g in games if recs.get_app(g.appid).get("applied"))
        installed = sum(1 for g in games if g.installed)
        local_ids = {g.appid for g in games}
        try:
            live_collections = collection_plan.read_live_collections(self.ctx)
        except Exception:
            live_collections = []
        collection_counts = {item.name: len(set(item.appids) & local_ids) for item in live_collections}
        if hasattr(self, "cat_combo"):
            values = ["全部分类"] + [item.name for item in live_collections]
            self.cat_combo.configure(values=values)
            if self.category_var.get() not in values:
                self.category_var.set("全部分类")
        covered = set()
        for item in live_collections:
            covered |= set(item.appids)
        uncategorized = sum(1 for g in games if g.appid not in covered)
        self.sidebar.set_rows(
            [
                (None, "游戏库", ""),
                ("all", "全部游戏", total),
                ("installed", "已安装", installed),
                ("translated", "已翻译", translated),
                ("missing", "待翻译", missing),
                ("applied", "已应用", applied),
                *(
                    row
                    for row in (
                        ("skipped", "已跳过", skipped),
                        ("pending_restore", "待复原", pending_restore),
                        ("original", "已复原", restored),
                    )
                    if row[2] or row[1] == self.filter_var.get()
                ),
                (None, "Steam 收藏集", ""),
                ("categorized", "已分类", total - uncategorized),
                ("uncategorized", "未分类", uncategorized),
                *(("collection:" + name, name, n) for name, n in collection_counts.items()),
            ]
        )
        if self._collection_name and self._collection_name not in collection_counts:
            self._collection_name = ""
            self.category_var.set("全部分类")
            self.refresh_table()
        self.overview.values = (
            [
                ("all", "全部游戏", total),
                ("categorized", "已分类", total - uncategorized),
                ("uncategorized", "未分类", uncategorized),
                ("installed", "已安装", installed),
            ]
            if self.workspace == "categories"
            else [
                ("all", "全部游戏", total),
                ("translated", "已翻译", translated),
                ("missing", "待翻译", missing),
                ("applied", "已应用", applied),
            ]
        )
        self.overview.draw()

    def _on_sidebar(self, iid):
        self._collection_name = iid.removeprefix("collection:") if iid.startswith("collection:") else ""
        self.category_var.set(self._collection_name or "全部分类")
        label = next((title for key, title, count in self.sidebar.rows if key == iid), "全部")
        self.filter_var.set("全部" if self._collection_name or iid == "all" else label)
        if self.search_var.get():
            self.search_var.set("")
        self.table.scroll_to_top()
        self.refresh_table()

    # --------------------------------------------------------------- table
    def _update_selection_label(self) -> None:
        if not hasattr(self, "table"):
            return
        active = self.table.active_ids()
        verb = "已勾选" if self.table.checked else "已选"
        self.sel_var.set(f"{verb} {len(active)} 项" if active else "")

    def _schedule_table_refresh(self) -> None:
        if self._refresh_after is not None:
            try:
                self.root.after_cancel(self._refresh_after)
            except Exception:
                pass
        self._refresh_after = self.root.after(180, self._do_table_refresh)

    def _do_table_refresh(self) -> None:
        self._refresh_after = None
        self.table.scroll_to_top()
        self.refresh_table()

    def refresh_table(self) -> None:
        if not self.ctx or not hasattr(self, "table"):
            return
        if self._refresh_after is not None:
            self.root.after_cancel(self._refresh_after)
            self._refresh_after = None
            self.table.scroll_to_top()
        self.table.covers.set_root(self.ctx.env.root)
        self.table.set_profile(self.workspace)
        q = self.search_var.get().strip().lower()
        flt = self.filter_var.get()
        cat_filter = self.category_var.get()
        collection_map: dict[int, list[str]] = {}
        try:
            for item in collection_plan.read_live_collections(self.ctx):
                for appid in item.appids:
                    collection_map.setdefault(appid, []).append(item.name)
        except Exception:
            collection_map = {}
        rows: list[ui_widgets.TableRow] = []
        for g in self.ctx.games:
            rec = self.ctx.state.get_app(g.appid)
            zh = str(rec.get("zh_name") or "")
            src = str(rec.get("source") or "")
            cats = collection_map.get(g.appid, [])
            skipped = bool(rec.get("skipped"))
            if skipped:
                status = "已跳过"
            elif src == "original":
                status = "已复原" if undo.is_restored(rec) else "待复原"
            elif not zh:
                status = "待翻译"
            elif rec.get("applied"):
                status = "已应用"
            else:
                status = "可应用"
            hay = " ".join(
                [g.name, str(rec.get("orig_name") or ""), zh, str(g.appid), " ".join(cats)]
            ).lower()
            if q and q not in hay:
                continue
            if flt == "已翻译" and (not zh or src == "original" or skipped):
                continue
            if flt == "待翻译" and (zh or src == "original" or skipped):
                continue
            if flt == "已复原" and status != "已复原":
                continue
            if flt == "待复原" and status != "待复原":
                continue
            if flt == "已跳过" and not skipped:
                continue
            if (
                flt not in ("全部", "已跳过", "已安装", "已拥有", "已分类", "未分类", "已应用")
                and skipped
            ):
                continue
            if flt == "已分类" and not cats:
                continue
            if flt == "未分类" and cats:
                continue
            if flt == "机翻" and src not in ("machine", "mymemory"):
                continue
            if flt == "官方/词典" and src not in (
                "official",
                "dictionary",
                "steam",
                "already",
                "steam_official",
                "steam_store",
                "steam_china",
                "steam_browse",
            ):
                continue
            if flt == "手动" and src != "manual" and rec.get("name_selected_by") != "manual":
                continue
            if flt == "已应用" and not rec.get("applied"):
                continue
            if flt == "已安装" and not g.installed:
                continue
            if flt == "已拥有" and not g.owned:
                continue
            if cat_filter not in ("全部分类", "全部收藏集") and cat_filter not in cats:
                continue
            rows.append(
                ui_widgets.TableRow(
                    appid=g.appid,
                    zh=zh,
                    orig=(
                        str(rec.get("orig_name") or "")
                        or (
                            "（正在获取原名…）"
                            if self._originals_running and g.appid in self.ctx.originals_pending
                            else g.name
                        )
                    ),
                    categories=cats,
                    source=SOURCE_LABEL.get(src, src or "待翻译"),
                    status=status,
                    installed=g.installed,
                    raw=g,
                    local_name=not rec.get("orig_name")
                    and not (self._originals_running and g.appid in self.ctx.originals_pending),
                )
            )
        if self.sort_key:

            def key(row: ui_widgets.TableRow):
                if self.sort_key == "categories":
                    return " / ".join(row.categories).lower()
                if self.sort_key == "game":
                    return ((row.zh if self.workspace == "categories" else "") or row.orig).casefold()
                return str(getattr(row, self.sort_key, "")).lower()

            rows.sort(key=key, reverse=self.sort_desc)
        self.table.sort_key = self.sort_key
        self.table.sort_desc = self.sort_desc
        self.table.set_rows(rows)
        self.count_var.set(
            f"显示 {len(rows)} / {len(self.ctx.games)} · 已应用 "
            f"{sum(1 for g in self.ctx.games if self.ctx.state.get_app(g.appid).get('applied'))}"
        )
        self._update_selection_label()

    def on_sort(self, column: str) -> None:
        if column == self.sort_key:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_key = column
            self.sort_desc = False
        self.table.scroll_to_top()
        self.refresh_table()

    def selected_appids(self) -> set[int]:
        if not hasattr(self, "table"):
            return set()
        return self.table.active_ids()

    def on_table_double(self, appid: int, column: str) -> None:
        if self.busy:
            return
        if not self.ctx:
            return
        game = self.games_by_id.get(appid)
        if not game:
            return
        rec = self.ctx.state.get_app(appid)
        if column == "categories":
            self.on_add_to_collection({appid})
        else:
            NameEditDialog(self, game, rec)

    def on_table_context(self, event: tk.Event, appid: int) -> None:
        if self.busy:
            return
        menu = tk.Menu(
            self.root, tearoff=0, bg=PANEL2, fg=FG, activebackground="#2a475e", activeforeground=FG
        )
        menu.add_command(label="编辑名称", command=lambda: self._open_name(appid))
        rec = self.ctx.state.get_app(appid) if self.ctx else {}
        menu.add_command(
            label="取消跳过" if rec.get("skipped") else "跳过此游戏（不再补全原名）",
            command=lambda: self._toggle_skipped(appid),
        )
        menu.add_separator()
        scope = (
            f"已勾选的 {len(self.table.checked)} 款"
            if self.table.checked
            else f"选中的 {len(self.table.selected)} 款"
        )
        menu.add_command(label=f"翻译{scope}", command=lambda: self.on_translate(selected=True))
        menu.add_command(label=f"应用{scope}游戏的名称", command=lambda: self.on_apply(True, "names"))
        menu.add_separator()
        menu.add_command(label=f"将{scope}添加到收藏集…", command=self.on_add_to_collection)
        menu.add_command(label=f"从当前收藏集移除{scope}", command=self.on_remove_from_collection)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _open_name(self, appid: int) -> None:
        if self.busy:
            return
        g = self.games_by_id.get(appid)
        if g:
            NameEditDialog(self, g, self.ctx.state.get_app(appid))

    def _open_category(self, appid: int) -> None:
        if self.busy:
            return
        g = self.games_by_id.get(appid)
        if g:
            CategoryPickerDialog(self, g, self.ctx.state.get_app(appid))

    def _toggle_skipped(self, appid: int) -> None:
        if self.busy:
            return
        if not self.ctx:
            return
        rec = self.ctx.state.get_app(appid)
        rec["skipped"] = not bool(rec.get("skipped"))
        self.ctx.state.save()
        self.refresh_table()
        self.refresh_inspector()
        self.refresh_sidebar()
        self._append_log(("已跳过：" if rec["skipped"] else "已取消跳过：") + str(appid))

    def _skip_unknown_originals(self) -> int:
        if not self.ctx:
            return 0
        records = [self.ctx.state.get_app(g.appid) for g in self.ctx.games]
        targets = [
            r
            for r in records
            if not r.get("skipped")
            and (not str(r.get("orig_name") or "").strip() or r.get("orig_unknown"))
        ]
        if not targets:
            messagebox.showinfo("跳过未知原名", "库中没有需要跳过的游戏。", parent=self.root)
            return 0
        if not messagebox.askyesno(
            "跳过未知原名",
            f"将跳过全库中 {len(targets)} 款原名未核实的游戏，包括已翻译的游戏。\n"
            "跳过后不再自动翻译、应用或复原这些游戏。可在“已跳过”中右键取消跳过。是否继续？",
            parent=self.root,
            default="no",
        ):
            return 0
        for rec in targets:
            rec["skipped"] = True
        self.ctx.state.save()
        self.refresh_table()
        self.refresh_sidebar()
        self._append_log(f"已跳过 {len(targets)} 个原名未知的游戏")
        return len(targets)

    def on_translate(self, selected=False) -> None:
        if not self.ctx or self.busy:
            return
        ids = self.selected_appids() if selected else None
        games = [g for g in self.ctx.games if g.appid in ids] if selected else self.ctx.games
        if not games:
            messagebox.showinfo("未选择游戏", "请先在表格中选择游戏。", parent=self.root)
            return
        if not messagebox.askyesno(
            "自动翻译",
            f"将为 {len(games)} 个条目补齐中文名。\n"
            "按设置中的来源优先级查询，联网源可能较慢。是否继续？",
            parent=self.root,
        ):
            return
        use_network = bool(self.settings.get("use_network", True))
        proxy = str(self.settings.get("proxy") or "").strip() or None
        self.cancel_flag = False
        self._append_log(f"开始翻译（联网：{'是' if use_network else '否'}）...")

        def work():
            service.reset_undo_names(self.ctx, appids=ids, log=lambda m: self.bus.put(("log", m)))
            return service.auto_translate(
                self.ctx,
                games=games,
                use_network=use_network,
                proxy=proxy,
                priority_order=self.settings.get("source_priority"),
                progress=lambda i, n, name: self.bus.put(("progress", (i, n, f"翻译 {i}/{n}: {name}"))),
                should_stop=lambda: self.cancel_flag,
                log=lambda m: self.bus.put(("log", m)),
            )

        self._translate_scope = games
        self.run_task("translate", work)

    def on_categorize(self) -> None:
        if not self.ctx:
            return
        service.reset_undo_categories(self.ctx, log=self._append_log)
        service.auto_categorize(self.ctx)
        self.refresh_table()
        self.refresh_sidebar()
        self.update_status()
        self._append_log("已按类型/标签/简介关键词重新分类（最多 3 个，手动锁定不覆盖）")

    def on_fetch_descriptions(self) -> None:
        if not self.ctx:
            return
        if not bool(self.settings.get("use_network", True)):
            messagebox.showinfo("提示", "设置中未启用联网。", parent=self.root)
            return
        missing = [
            g.appid
            for g in self.ctx.games
            if not getattr(g, "description", "") and not self.ctx.state.is_skipped(g.appid)
        ]
        if not missing:
            messagebox.showinfo("提示", "当前显示的游戏都已有简介缓存。", parent=self.root)
            return
        if not messagebox.askyesno(
            "补全简介",
            f"将为 {len(missing)} 个游戏尝试获取 Steam 商店简介。\n"
            "不可达时会跳过，可能需几分钟。是否继续？",
            parent=self.root,
        ):
            return
        proxy = str(self.settings.get("proxy") or "").strip() or None

        def work():
            cache = descriptions.fetch_many(
                missing,
                proxy=proxy,
                should_stop=lambda: self.cancel_flag,
                progress=lambda i, n: self.bus.put(("progress", (i, n, f"简介 {i}/{n}"))),
            )
            for g in self.ctx.games:
                text = cache.get(str(g.appid))
                if text:
                    g.description = text
                    self.ctx.state.get_app(g.appid)["description"] = text
            self.ctx.state.save()
            return sum(bool(cache.get(str(aid))) for aid in missing)

        self.run_task("fetch_desc", work)

    def on_apply(self, selected: bool, mode: str = "both") -> None:
        if not self.ctx:
            return
        if mode not in ("names", "categories", "both"):
            return
        appids = self.selected_appids() if selected else None
        if selected and not appids:
            messagebox.showinfo("提示", "先在表格中勾选/选中要应用的游戏。", parent=self.root)
            return
        if mode == "categories":
            targets = [
                g
                for g in self.ctx.games
                if (appids is None or g.appid in appids)
                and not self.ctx.state.is_skipped(g.appid)
                and category_state.get_categories(self.ctx.state.get_app(g.appid))
            ]
            empty = "没有可应用的分类。"
        else:
            targets, _ = apply._plan_names(self.ctx.state, self.ctx.games, appids)
            empty = "没有可应用的中文名。"
        if not targets:
            messagebox.showinfo("提示", empty, parent=self.root)
            return
        restart = bool(self.settings.get("restart_steam", True))
        finish = "写入后自动重启 Steam" if restart else "写入后保持 Steam 关闭"
        what = {"names": "中文名", "categories": "分类收藏集", "both": "名称和分类"}[mode]
        if not messagebox.askyesno(
            "应用更改",
            f"将写入 {len(targets)} 个游戏的{what}。\nSteam 正在运行时会先关闭，{finish}。\n是否继续？",
            parent=self.root,
        ):
            return
        lock = bool(self.settings.get("lock_appinfo", False)) and mode in ("names", "both")
        self._last_apply_mode = mode

        def work():
            kwargs = dict(
                selected=appids,
                restart=restart,
                lock_appinfo=lock,
                progress=lambda m: self.bus.put(("progress", (0, 0, m))),
                log=lambda m: self.bus.put(("log", m)),
            )
            if mode == "names":
                res = service.do_apply_names(self.ctx, **kwargs)
            elif mode == "categories":
                kwargs.pop("lock_appinfo")
                res = service.do_apply_categories(self.ctx, **kwargs)
            else:
                res = service.do_apply(self.ctx, **kwargs)
            ver = None
            if res.steam_restarted and mode != "categories":
                ver = service.do_verify(
                    self.ctx, wait=0, log=lambda m: self.bus.put(("log", m)), mode=mode
                )
            return res, ver

        self.run_task("apply", work)

    def on_undo_all(self, mode: str = "both") -> None:
        if not self.ctx:
            return
        names = unknown = categories = 0
        for rec in self.ctx.state.apps.values():
            if rec.get("skipped"):
                continue
            if undo.restore_target(rec):
                names += 1
            elif undo.missing_snapshot(rec):
                unknown += 1
            if category_state.get_categories(rec):
                categories += 1
        collections_count = service.collection_cleanup_count(self.ctx) if mode != "names" else 0
        if (mode == "names" or not (categories or collections_count)) and (
            mode == "categories" or not names
        ):
            if mode != "categories" and unknown:
                messagebox.showwarning(
                    "缺少改名前快照",
                    f"{unknown} 款游戏没有改名前的本地快照，未修改 Steam。\n如有改名前的完整备份，可在“工具 → 还原自动备份”中核对。完整还原也会覆盖收藏集等数据。",
                    parent=self.root,
                )
            else:
                messagebox.showinfo("无需复原", "当前没有可复原的名称或分类。", parent=self.root)
            return
        scope = {"names": "只复原游戏名称", "categories": "只复原游戏分类", "both": "全部复原"}[mode]
        lines = ["⚠ 危险操作", "", f"操作范围：{scope}", ""]
        if mode in ("names", "both"):
            lines.append(f"将从本地快照恢复 {names} 款游戏首次改名前的名称和语言映射，无需联网。")
        if mode in ("categories", "both"):
            lines.append(f"将清空分类：{categories}")
            lines.append(f"将删除分类收藏集：{collections_count}")
            lines.append("  注意：将清除所有分类收藏集（包括非本程序创建的）。")
            lines.append("  这会让所有游戏变为未分类状态。")
            lines.append("  收藏夹、已隐藏和智能过滤收藏集保留。")
            lines.append("  若只需要删去部分收藏集，请直接在 Steam 中进行操作。")
        if unknown and mode != "categories":
            lines.append(f"缺少改名前快照、将跳过：{unknown}")
        lines += ["", "操作前会自动完整备份。", "此操作会修改 Steam 本地数据。", "", "确定继续？"]
        if not messagebox.askyesno(
            "危险操作", "\n".join(lines), parent=self.root, icon="warning", default="no"
        ):
            return
        confirm = simpledialog.askstring("危险操作确认", "请输入“复原”以确认：", parent=self.root)
        if confirm != "复原":
            messagebox.showinfo("已取消", "输入不匹配，未执行任何操作。", parent=self.root)
            return
        restart = bool(self.settings.get("restart_steam", True))

        def work():
            return service.do_undo_all(
                self.ctx,
                restart=restart,
                mode=mode,
                progress=lambda m: self.bus.put(("progress", (0, 0, m))),
                log=lambda m: self.bus.put(("log", m)),
            )

        self.run_task("undo_all", work)

    def on_autofix(self) -> None:
        if not self.ctx:
            return
        if not messagebox.askyesno(
            "一键修复",
            "仅回写已应用且被覆盖的名称。需要写入时会关闭 Steam，并按设置决定是否重启。\n是否继续？",
            parent=self.root,
        ):
            return
        restart = bool(self.settings.get("restart_steam", True))
        lock = bool(self.settings.get("lock_appinfo", False))

        def work():
            res = service.do_autofix(
                self.ctx, restart=restart, lock_appinfo=lock, log=lambda m: self.bus.put(("log", m))
            )
            return res, None

        self.run_task("autofix", work)

    def on_restore(self) -> None:
        if not self.ctx:
            return
        backups = service.latest_backups(10, self.ctx.env.account)
        if not backups:
            messagebox.showinfo("提示", "还没有备份。", parent=self.root)
            return
        win = tk.Toplevel(self.root)
        win.title("选择备份")
        win.configure(bg=BG)
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text="选择要还原的 Steam 本地缓存备份：", bg=BG, fg=FG).pack(padx=12, pady=8)
        lb = tk.Listbox(win, width=60, height=10, bg=PANEL2, fg=FG, relief="flat")
        lb.pack(padx=12, pady=6)
        for b in backups:
            lb.insert("end", b.name)
        lb.selection_set(0)
        restart_var = tk.BooleanVar(value=bool(self.settings.get("restart_steam", True)))
        tk.Checkbutton(
            win,
            text="还原后重新启动 Steam",
            variable=restart_var,
            bg=BG,
            fg=FG,
            selectcolor=PANEL2,
            activebackground=BG,
            activeforeground=FG,
        ).pack(anchor="w", padx=12)

        def do_restore():
            sel = lb.curselection()
            if not sel:
                return
            b = backups[sel[0]]
            restart = bool(restart_var.get())
            win.destroy()
            if not messagebox.askyesno(
                "确认还原",
                f"将从备份 {b.name} 还原游戏缓存、安装清单、收藏集和备份中的译名状态。\n是否继续？",
                parent=self.root,
            ):
                return

            def work():
                service.do_restore(self.ctx, b, restart=restart, log=lambda m: self.bus.put(("log", m)))
                return str(b)

            self.run_task("restore", work)

        tk.Button(win, text="还原", command=do_restore, bg=ACCENT, fg="white").pack(pady=8)

    def on_export(self) -> None:
        if not self.ctx:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="导出清单",
            defaultextension=".csv",
            initialfile="steam_zh_report.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not path:
            return
        service.export_report(self.ctx, Path(path))
        self._append_log(f"已导出到 {path}")
        messagebox.showinfo("导出完成", path, parent=self.root)

    def _collection_selected(self) -> set[int]:
        return self.table.active_ids() if hasattr(self, "table") else set()

    def _run_collection_action(self, label: str, fn, *, detail: str, target: str | None = None) -> None:
        if not self.ctx or self.busy:
            return
        finish = (
            "完成后启动 Steam" if self.settings.get("restart_steam", True) else "完成后保持 Steam 关闭"
        )
        if not messagebox.askyesno(
            label,
            f"{detail}\n\n将备份并写入 Steam 收藏集。若 Steam 正在运行，会先关闭。\n{finish}。是否继续？",
            parent=self.root,
            icon="warning",
            default="no",
        ):
            return
        self._collection_target = target
        self._append_log(f"{label} ...")
        self.run_task("collection_action", fn)

    def on_new_collection(self) -> None:
        if not self.ctx:
            return
        name = simpledialog.askstring("新建收藏集", "收藏集名称：", parent=self.root)
        if not name or not name.strip():
            return
        ids = sorted(self._collection_selected())
        restart = bool(self.settings.get("restart_steam", True))
        self._run_collection_action(
            "新建收藏集",
            lambda: collection_actions.create_collection(
                self.ctx,
                name.strip(),
                ids,
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
            ),
            detail=f"新建“{name.strip()}”，加入 {len(ids)} 款游戏。",
            target=name.strip(),
        )

    def on_rename_collection(self) -> None:
        if not self.ctx or not self._collection_name:
            messagebox.showinfo("未选择收藏集", "请先在左侧选择一个收藏集。", parent=self.root)
            return
        new_name = simpledialog.askstring(
            "重命名收藏集", f"当前：{self._collection_name}\n新名称：", parent=self.root
        )
        if not new_name or not new_name.strip():
            return
        old = self._collection_name
        restart = bool(self.settings.get("restart_steam", True))
        self._run_collection_action(
            "重命名收藏集",
            lambda: collection_actions.rename_collection(
                self.ctx,
                old,
                new_name.strip(),
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
            ),
            detail=f"将“{old}”改名为“{new_name.strip()}”。",
            target=new_name.strip(),
        )

    def on_delete_collection(self) -> None:
        if not self.ctx or not self._collection_name:
            messagebox.showinfo("未选择收藏集", "请先在左侧选择一个收藏集。", parent=self.root)
            return
        name = self._collection_name
        restart = bool(self.settings.get("restart_steam", True))
        self._run_collection_action(
            "删除收藏集",
            lambda: collection_actions.delete_collection(
                self.ctx,
                name,
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
            ),
            detail=f"删除收藏集“{name}”，保留其中的游戏。",
            target="",
        )

    def on_add_to_collection(self, appids: set[int] | None = None) -> None:
        if not self.ctx:
            return
        ids = sorted(self._collection_selected() if appids is None else appids)
        if not ids:
            messagebox.showinfo("未选择游戏", "请先在表格中选择游戏。", parent=self.root)
            return
        try:
            live = collection_plan.read_live_collections(self.ctx)
        except Exception:
            live = []
        names = [c.name for c in live]
        prompt = "目标收藏集名称：\n已有：" + ("、".join(names[:12]) if names else "无")
        target = simpledialog.askstring("添加到收藏集", prompt, parent=self.root)
        if not target or not target.strip():
            return
        target = target.strip()
        restart = bool(self.settings.get("restart_steam", True))
        exists = any(c.name.casefold() == target.casefold() for c in live)
        if exists:
            self._run_collection_action(
                "添加到收藏集",
                lambda: collection_actions.add_games(
                    self.ctx,
                    target,
                    ids,
                    restart=restart,
                    log=lambda m: self.bus.put(("log", m)),
                ),
                detail=f"将 {len(ids)} 款游戏加入“{target}”。",
            )
        else:
            self._run_collection_action(
                "新建收藏集并加入",
                lambda: collection_actions.create_collection(
                    self.ctx,
                    target,
                    ids,
                    restart=restart,
                    log=lambda m: self.bus.put(("log", m)),
                ),
                detail=f"未找到同名收藏集。将新建“{target}”并加入 {len(ids)} 款游戏。",
                target=target,
            )

    def on_remove_from_collection(self) -> None:
        if not self.ctx or not self._collection_name:
            messagebox.showinfo("未选择收藏集", "请先在左侧选择一个收藏集。", parent=self.root)
            return
        ids = sorted(self._collection_selected())
        if not ids:
            messagebox.showinfo("未选择游戏", "请先在表格中选择游戏。", parent=self.root)
            return
        name = self._collection_name
        restart = bool(self.settings.get("restart_steam", True))
        self._run_collection_action(
            "从收藏集移除",
            lambda: collection_actions.remove_games(
                self.ctx,
                name,
                ids,
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
            ),
            detail=f"从“{name}”移除 {len(ids)} 款游戏。",
        )

    def on_restore_backup(self) -> None:
        if not self.ctx:
            return
        chosen = filedialog.askopenfilename(
            title="选择备份中的 cloud-storage-namespace-1.json",
            filetypes=[("Steam 收藏集备份", "cloud-storage-namespace-1.json"), ("JSON", "*.json")],
            parent=self.root,
        )
        if not chosen:
            return
        backup_dir = Path(chosen).parent
        restart = bool(self.settings.get("restart_steam", True))
        self._run_collection_action(
            "还原收藏集备份",
            lambda: collection_actions.restore_backup(
                self.ctx,
                backup_dir,
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
            ),
            detail=f"将从以下备份还原收藏集：\n{backup_dir}",
        )

    def on_export_plan(self) -> None:
        if not self.ctx:
            return
        try:
            plan = collection_plan.build_plan(self.ctx)
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.root)
            return
        if not plan.collections:
            messagebox.showinfo("没有收藏集", "当前 Steam 中没有可导出的静态收藏集。", parent=self.root)
            return
        path = filedialog.asksaveasfilename(
            title="导出分类方案",
            defaultextension=".zip",
            filetypes=[("Steam 统译分类方案", "*.zip")],
            parent=self.root,
            initialfile="Steam分类方案.zip",
        )
        if not path:
            return
        try:
            collection_plan.export_plan(plan, Path(path))
            self._append_log(f"分类方案已导出：{path}")
            messagebox.showinfo(
                "导出完成", f"已导出 {len(plan.collections)} 个收藏集：\n{path}", parent=self.root
            )
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.root)

    def on_presets(self) -> None:
        if not self.busy and self.ctx:
            PresetDialog(self)

    def on_import_plan(self) -> None:
        if not self.ctx:
            return
        path = filedialog.askopenfilename(
            title="导入分类方案",
            filetypes=[("Steam 统译分类方案", "*.zip")],
            parent=self.root,
        )
        if not path:
            return
        try:
            plan = collection_plan.read_plan(Path(path))
            if plan.preset is not None:
                PresetDialog(self, template=plan.preset)
                return
            preview = collection_plan.match_plan(self.ctx, plan)
        except Exception as exc:
            messagebox.showerror("无法导入", str(exc), parent=self.root)
            return
        if not preview.collections:
            messagebox.showinfo("空方案", "方案中没有可用收藏集。", parent=self.root)
            return
        PlanImportDialog(self, preview, self._apply_plan_preview)

    def _apply_plan_preview(self, preview, restart: bool) -> None:
        if not self.ctx:
            return

        def work():
            return collection_plan.apply_preview(
                self.ctx,
                preview,
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
                progress=lambda m: self.bus.put(("progress", (0, 0, m))),
            )

        self.run_task("plan_apply", work)

    def on_settings(self) -> None:
        SettingsDialog(self)

    def on_cancel(self) -> None:
        self.cancel_flag = True
        self.cancel_btn.configure(state="disabled")
        self._append_log("已请求取消（当前网络请求完成后停止）")

    def update_status(self) -> None:
        if not self.ctx:
            self.status_var.set("未加载")
            self.header_status.set("未加载")
            return
        c = service.counts(self.ctx)
        running = steamenv.steam_running()
        cache = "分片缓存" if self.ctx.env.has_shards else "单文件缓存"
        drift = getattr(self, "drift_report", None)
        drift_text = ""
        if drift is not None and getattr(drift, "count", 0):
            drift_text = f" · ⚠ {drift.count} 个名称待回写"
        locked, total = guard.lock_state(self.ctx.env)
        lock_text = f" · 已锁定 {locked}/{total}" if locked else ""
        text = (
            f"{'Steam 运行中' if running else 'Steam 已关闭'} · "
            f"{self.ctx.env.persona or self.ctx.env.account} · {cache} · "
            f"共 {c['total']} · 已应用 {c['applied']} · 待翻译 {c['missing']}"
            f"{drift_text}{lock_text}"
        )
        self.status_var.set(text)
        header = (
            f"{self.ctx.env.persona or self.ctx.env.account} · "
            f"{'Steam 运行中' if running else 'Steam 已关闭'}"
        )
        if drift_text:
            header += drift_text
        self.header_status.set(header + "   ·   " + cache + lock_text)

    def reload(self) -> None:
        if self.busy:
            return
        self._append_log("正在扫描 Steam 本地缓存 ...")
        self.cancel_flag = False

        def work():
            ctx = service.load_context(self.settings)
            try:
                report = service.do_scan_drift(ctx)
            except Exception as exc:
                report = None
                self.bus.put(("log", f"名称检查失败：{exc}"))
            return ctx, report

        self.run_task("load", work)

    def _on_drift_scan(self, report) -> None:
        """Log the drift summary and optionally write the names back."""
        self.drift_report = report
        if report is None:
            return
        self._append_log(report.summary())
        if not report.present:
            return
        if not report.count:
            return
        if bool(self.settings.get("auto_repair_names", True)):
            self._append_log(f"检测到 {report.count} 个名称被 Steam 覆盖，正在自动回写 ...")

            def work():
                return service.do_repair_drift(
                    self.ctx,
                    restart=False,
                    lock=False,
                    allow_close=False,
                    report=report,
                    log=lambda m: self.bus.put(("log", m)),
                )

            self.run_task("guard_repair", work)
        else:
            self._append_log("可在“工具 → 检查名称覆盖”中回写，或在设置中开启“启动后自动回写”。")

    def _refresh_drift(self) -> None:
        """Re-scan the cache after a write-back so the status line is accurate."""
        if not self.ctx:
            return
        try:
            self.drift_report = service.do_scan_drift(self.ctx)
        except Exception as exc:
            self._append_log(f"名称检查失败：{exc}")
            self.update_status()
            return
        if not self.drift_report.present:
            self._append_log(self.drift_report.summary())
        elif self.drift_report.count or self.drift_report.missing:
            self._append_log(self.drift_report.summary())
        else:
            self._append_log("名称检查：全部正常")
        self.update_status()

    def on_check_drift(self) -> None:
        if not self.ctx:
            return
        NameDriftDialog(self)

    def on_unlock_appinfo(self) -> None:
        if not self.ctx:
            return
        locked, total = guard.lock_state(self.ctx.env)
        if not locked:
            messagebox.showinfo("解除锁定", "当前没有只读锁定的 appinfo 文件。", parent=self.root)
            return
        if not messagebox.askyesno(
            "解除锁定",
            f"当前有 {locked}/{total} 个 appinfo 文件被设为只读。\n"
            "解锁后 Steam 会重新更新这些游戏的元数据（中文名可能再次被覆盖）。\n是否继续？",
            parent=self.root,
        ):
            return
        try:
            count = service.do_unlock_names(self.ctx)
        except Exception as exc:
            messagebox.showerror("解除锁定失败", str(exc), parent=self.root)
            return
        self._append_log(f"已解除 {count} 个 appinfo 文件只读")
        self.update_status()

    def _maybe_auto_translate_new(self) -> None:
        if not self.ctx or not bool(self.settings.get("auto_translate_new", False)):
            return
        missing = [
            g
            for g in self.ctx.games
            if not str(self.ctx.state.get_app(g.appid).get("zh_name") or "").strip()
            and not self.ctx.state.get_app(g.appid).get("skipped")
        ]
        if not missing:
            return
        self._append_log(f"发现 {len(missing)} 个新增/待翻译游戏，开始按设置自动翻译 ...")
        proxy = str(self.settings.get("proxy") or "").strip() or None

        def work():
            service.auto_translate(
                self.ctx,
                games=missing,
                use_network=bool(self.settings.get("use_network", True)),
                proxy=proxy,
                priority_order=self.settings.get("source_priority"),
                progress=lambda i, n, name: self.bus.put(("progress", (i, n, f"翻译 {i}/{n}: {name}"))),
                should_stop=lambda: self.cancel_flag,
                log=lambda m: self.bus.put(("log", m)),
            )
            service.auto_categorize(self.ctx)
            return True

        self.run_task("auto_new_translate", work)

    def _start_originals_fetch(self, force: bool = False) -> None:
        if not self.ctx or self.busy or self._originals_running:
            return
        if not self.settings.get("use_network", True):
            messagebox.showinfo("补全原名", "联网已关闭，仅可使用已核实的原名。", parent=self.root)
            return
        if self._originals_attempted and not force:
            return
        self._originals_running = True
        self._originals_attempted = True
        proxy = str(self.settings.get("proxy") or "").strip() or None
        self._append_log("正在从 Steam 中文商店准备全部原名 ...")

        def work():
            return service.fetch_missing_originals(
                self.ctx,
                proxy=proxy,
                force=force,
                progress=lambda i, n, appid: self.bus.put(("progress", (i, n, f"原名 {i}/{n}"))),
                should_stop=lambda: self.cancel_flag,
            )

        self.refresh_table()
        self.run_task("originals", work)

    def on_batch(self, mode: str = "append") -> None:
        if not self.ctx:
            return
        ids = self.selected_appids()
        if not ids:
            messagebox.showinfo("提示", "先在表格中勾选/选中游戏。", parent=self.root)
            return
        BatchCategoryDialog(self, ids, mode)

    def on_auto_selected(self) -> None:
        if not self.ctx:
            return
        ids = self.selected_appids()
        if not ids:
            return
        for appid in ids:
            rec = self.ctx.state.get_app(appid)
            rec["locked"] = False
        service.auto_categorize(self.ctx)
        for appid in ids:
            self.ctx.state.get_app(appid)["locked"] = True
        self.refresh_table()
        self.refresh_inspector()
        self.log(f"已重新自动分类 {len(ids)} 个游戏")

    def on_clear_selected(self) -> None:
        if not self.ctx:
            return
        ids = self.selected_appids()
        if not ids:
            return
        if not messagebox.askyesno("清除分类", f"清除 {len(ids)} 个游戏的分类？", parent=self.root):
            return
        for appid in ids:
            category_state.set_categories(
                self.ctx.state.get_app(appid), [], source="manual", locked=True
            )
        self.ctx.state.save()
        self.refresh_table()
        self.refresh_inspector()
        self.log(f"已清除 {len(ids)} 个游戏的分类")

    def on_undo_batch(self) -> None:
        if not self.ctx or not self.last_batch_snapshot:
            return
        service.batch_undo(self.ctx, self.last_batch_snapshot)
        self.last_batch_snapshot = None
        self.refresh_table()
        self.refresh_sidebar()
        self._update_undo_button()
        self.log("已撤销上次批量分类")

    def on_export_backup(self) -> None:
        if not self.ctx:
            return
        path = filedialog.asksaveasfilename(
            title="导出完整备份",
            defaultextension=".zip",
            filetypes=[("ZIP 备份", "*.zip")],
            parent=self.root,
            initialfile="steam-unify-backup.zip",
        )
        if not path:
            return

        def work():
            return backup_bundle.export_backup(
                self.ctx.env, self.ctx.state, Path(path), log=lambda m: self.bus.put(("log", m))
            )

        self.run_task("export_backup", work)

    def on_import_backup(self) -> None:
        if not self.ctx:
            return
        path = filedialog.askopenfilename(
            title="导入备份", filetypes=[("ZIP 备份", "*.zip")], parent=self.root
        )
        if not path:
            return
        if not messagebox.askyesno(
            "导入备份",
            "导入会覆盖当前名称/分类状态和 Steam 本地缓存，程序会先自动备份。\n继续？",
            parent=self.root,
        ):
            return
        restart = bool(self.settings.get("restart_steam", True))

        def work():
            return backup_bundle.import_backup(
                self.ctx.env,
                self.ctx.state,
                Path(path),
                restart=restart,
                log=lambda m: self.bus.put(("log", m)),
            )

        self.run_task("import_backup", work)

    def _build_ui(self) -> None:
        self.status_var = tk.StringVar(value="正在加载…")
        self.header_status = tk.StringVar(value="正在读取游戏库…")
        self.count_var = tk.StringVar()
        self.sel_var = tk.StringVar()
        self._log_animator = Animator(self.root)
        self._log_height = 0
        self._inspector_candidates = []
        self._brand = ui_art.brand()
        nav = tk.Frame(self.root, bg=T.NAV, width=206)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        brand = tk.Frame(nav, bg=T.NAV)
        brand.pack(fill="x", padx=19, pady=(21, 22))
        if self._brand:
            self.root.iconphoto(True, self._brand)
            tk.Label(brand, image=self._brand, bg=T.NAV).pack(side="left", padx=(0, 9))
        tk.Label(brand, text="Steam 统译", bg=T.NAV, fg=FG, font=(T.FONT, -19, "bold")).pack(anchor="w")
        tk.Label(
            brand,
            text=f"STEAM UNIFY   {APP_VERSION}",
            bg=T.NAV,
            fg=MUTED,
            font=("Segoe UI", -10, "bold"),
        ).pack(anchor="w")
        self.nav_buttons = {}
        for key, label in WORKSPACES:
            button = Action(
                nav, label, lambda k=key: self._set_workspace(k), icon=key, nav=True, height=43
            )
            button.pack(fill="x", padx=12, pady=2)
            self.nav_buttons[key] = button
        tk.Frame(nav, bg=T.BORDER, height=1).pack(fill="x", padx=20, pady=(16, 6))
        bottom = tk.Frame(nav, bg=T.NAV)
        bottom.pack(side="bottom", fill="x", padx=12, pady=(6, 12))
        tk.Frame(bottom, bg=T.BORDER, height=1).pack(fill="x", padx=8, pady=(0, 6))
        self.log_toggle_btn = Action(bottom, "操作日志", self._toggle_log, icon="log", nav=True)
        self.log_toggle_btn.pack(fill="x")
        self.settings_btn = Action(bottom, "设置", self.on_settings, icon="settings", nav=True)
        self.settings_btn.pack(fill="x")
        self.sidebar = SidebarList(nav, self._on_sidebar)
        self.sidebar.pack(fill="both", expand=True, padx=12)
        tk.Frame(self.root, bg=T.BORDER, width=1).pack(side="left", fill="y")

        main = tk.Frame(self.root, bg=BG)
        main.pack(fill="both", expand=True, padx=22)
        self.main_frame = main
        top = tk.Frame(main, bg=BG, height=78)
        top.pack(fill="x")
        top.pack_propagate(False)
        self.page_title = tk.StringVar()
        tk.Label(top, textvariable=self.page_title, font=(T.FONT, -23, "bold"), bg=BG, fg=FG).pack(
            side="left"
        )
        self._build_action_bar(top)
        self.overview = Summary(main, self.sidebar.choose)
        self.overview.pack(fill="x", pady=(0, 16))

        footer = tk.Frame(main, bg=BG, height=40)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        self.cancel_btn = Action(footer, "取消", self.on_cancel, height=30)
        self.progress = TaskProgress(footer)
        for var, color in ((self.sel_var, ACCENT), (self.count_var, MUTED)):
            tk.Label(footer, textvariable=var, bg=BG, fg=color, font=(T.FONT, -12)).pack(
                side="right", padx=6
            )
        self.status_label = tk.Label(
            footer, textvariable=self.header_status, bg=BG, fg=MUTED, anchor="w", font=(T.FONT, -12)
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        body = tk.Frame(main, bg=BG)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.library_card = card = RoundedSurface(body, radius=14, padding=7)
        card.grid(row=0, column=0, sticky="nsew")
        self.inspector = RoundedSurface(body, radius=14, padding=7, width=304)
        self.inspector.grid(row=0, column=1, sticky="ns", padx=(16, 0))
        self.inspector.pack_propagate(False)
        self.details = GameDetails(self.inspector.inner, self)
        self.details.pack(fill="both", expand=True)
        filters = tk.Frame(card.inner, bg=PANEL, height=57)
        filters.pack(fill="x", padx=9)
        filters.pack_propagate(False)
        self._build_filters(filters)
        self.table = ui_widgets.TagTable(
            card.inner,
            on_selection=self._on_table_selection,
            on_double=self.on_table_double,
            on_context=self.on_table_context,
            on_sort=self.on_sort,
        )
        self.table.pack(fill="both", expand=True)
        self.root.bind("<Control-f>", self._focus_search)
        self.root.bind("<F5>", lambda e: self.reload())
        self.root.bind("<F2>", lambda e: self._edit_selected_name())
        self.root.bind("<Configure>", self._resize, add="+")
        self.log_frame = tk.Frame(
            main, bg="#0e141b", highlightthickness=1, highlightbackground="#2a3b4d"
        )
        log_head = tk.Frame(self.log_frame, bg=PANEL)
        log_head.pack(fill="x")
        self.log_last_var = tk.StringVar(value="日志")
        tk.Label(
            log_head,
            textvariable=self.log_last_var,
            bg=PANEL,
            fg=MUTED,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left", padx=8, pady=3, fill="x", expand=True)
        ttk.Button(log_head, text="收起", style="Small.TButton", command=self._toggle_log).pack(
            side="right", padx=4, pady=2
        )
        self.log_body = tk.Frame(self.log_frame, bg=BG)
        self.log_body.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            self.log_body,
            height=6,
            bg="#0e141b",
            fg=MUTED,
            insertbackground=FG,
            relief="flat",
            wrap="word",
            font=("Microsoft YaHei UI", 9),
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        log_sb = ttk.Scrollbar(self.log_body, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_sb.set)
        log_sb.pack(side="right", fill="y")
        self._set_workspace(DEFAULT_WORKSPACE, initial=True)

    def _resize(self, event):
        if event.widget != self.root:
            return
        width = max(266, min(356, int(event.width * 0.224)))
        if int(self.inspector.cget("width")) != width:
            self.inspector.configure(width=width)

    def _focus_search(self, event):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def _build_action_bar(self, parent):
        self.action_frames = {}
        self.buttons = {}

        def add(host, key, title, cmd, icon, primary=False, menu=False):
            b = Action(host, title, cmd, icon=icon, primary=primary, menu=menu)
            b.pack(side="left", padx=(8, 0))
            self.buttons[key] = b

        group = tk.Frame(parent, bg=BG)
        group.pack(side="right")
        add(group, "scan", "扫描库", self.reload, "refresh")
        add(group, "tools", "工具", self._tools, "tools", menu=True)
        for key, _ in WORKSPACES:
            host = tk.Frame(group, bg=BG)
            self.action_frames[key] = host
        names = self.action_frames["names"]
        add(
            names,
            "apply_menu",
            "应用名称",
            lambda: [
                ("应用选中名称", None, lambda: self.on_apply(True, "names")),
                ("应用全部名称", None, lambda: self.on_apply(False, "names")),
                None,
                ("只复原游戏名称…", None, lambda: self.on_undo_all("names")),
            ],
            "save",
            menu=True,
        )
        add(names, "auto_translate", "自动翻译", self.on_translate, "names", primary=True)
        cats = self.action_frames["categories"]
        add(
            cats,
            "plans",
            "分类方案",
            lambda: [
                ("内置分类方案…", None, self.on_presets),
                ("导入方案…", None, self.on_import_plan),
                ("导出方案…", None, self.on_export_plan),
                ("还原收藏集备份…", None, self.on_restore_backup),
            ],
            "down",
            menu=True,
        )
        add(
            cats,
            "manage",
            "管理收藏集",
            lambda: [
                ("新建收藏集", None, self.on_new_collection),
                ("重命名当前收藏集", None, self.on_rename_collection),
                ("删除当前收藏集", None, self.on_delete_collection),
                None,
                ("添加到收藏集…", None, self.on_add_to_collection),
                ("从当前收藏集移除", None, self.on_remove_from_collection),
            ],
            "categories",
            menu=True,
        )
        add(cats, "presets", "内置方案", self.on_presets, "applied", primary=True)

    def _tools(self):
        return [
            ("翻译选中游戏", None, lambda: self.on_translate(selected=True)),
            ("导出清单", None, self.on_export),
            ("补全原名", None, lambda: self._start_originals_fetch(force=True)),
            ("跳过未知原名", None, self._skip_unknown_originals),
            ("补全简介", None, self.on_fetch_descriptions),
            None,
            ("检查名称覆盖", None, self.on_check_drift),
            ("解除 appinfo 只读锁定", None, self.on_unlock_appinfo),
            ("导出备份", None, self.on_export_backup),
            ("导入备份", None, self.on_import_backup),
            ("还原自动备份…", None, self.on_restore),
            None,
            ("全选当前列表", None, lambda: self.table.set_checked({r.appid for r in self.table.rows})),
            ("取消勾选", None, self.table.clear_checked),
            ("编辑名称", None, self._edit_selected_name),
            ("编辑本地分类", None, self._edit_selected_category),
            ("批量编辑本地分类…", None, self.on_batch),
            ("撤销批量分类", None, self.on_undo_batch, not self.last_batch_snapshot),
            None,
            ("使用说明", None, self._show_help),
            ("关于", None, self._show_about),
            ("退出", None, self._on_close),
        ]

    def _set_workspace(self, workspace, initial=False):
        if workspace not in self.action_frames:
            return
        changed = self.workspace != workspace
        self.workspace = workspace
        self.page_title.set("名称翻译" if workspace == "names" else "分类整理")
        for key, frame in self.action_frames.items():
            b = self.nav_buttons[key]
            b.active = key == workspace
            b.draw()
            if b.active:
                frame.pack(side="left")
            else:
                frame.pack_forget()
        self.table.set_profile(workspace)
        self._update_action_state()
        if self.ctx:
            self.refresh_table()
            self.refresh_sidebar()
        if changed and not initial:
            self.library_card.highlight()

    def _toggle_inspector(self):
        self.inspector_visible = not self.inspector_visible
        if self.inspector_visible:
            self.inspector.grid()
            self.refresh_inspector()
            self.inspector.highlight()
        else:
            self.inspector.grid_remove()
        self.pane_button.active = self.inspector_visible
        self.pane_button.draw()

    def _update_action_state(self):
        for button in (*self.buttons.values(), self.settings_btn):
            button.configure(state="disabled" if self.busy else "normal")
        if self.busy:
            if self._active_task in {
                "translate",
                "originals",
                "auto_new_translate",
                "fetch_desc",
            }:
                self.cancel_btn.configure(state="disabled" if self.cancel_flag else "normal")
                self.cancel_btn.pack(side="right", padx=4, before=self.status_label)
            else:
                self.cancel_btn.pack_forget()
            self.progress.pack(side="right", padx=8, before=self.status_label)
        else:
            self.cancel_btn.pack_forget()
            self.progress.pack_forget()

    def _edit_selected_name(self):
        if self.busy:
            return
        appid = self._selected_appid()
        if appid is not None:
            self._open_name(appid)
        else:
            messagebox.showinfo("编辑名称", "请先单击一款游戏。", parent=self.root)

    def _edit_selected_category(self):
        if self.busy:
            return
        appid = self._selected_appid()
        if appid is not None:
            self._open_category(appid)
        else:
            messagebox.showinfo("编辑本地分类", "请先单击一款游戏。", parent=self.root)

    def _show_help(self):
        path = paths.app_dir() / "README.md"
        if path.is_file():
            try:
                os.startfile(str(path))
                return
            except Exception:
                pass
        messagebox.showinfo("使用说明", "README.md 位于程序目录。", parent=self.root)

    def _show_about(self):
        AboutDialog(self)


def main() -> None:
    from . import paths

    paths.ensure_data()
    root = tk.Tk()
    SteamZhApp(root)
    root.mainloop()
