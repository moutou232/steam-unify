"""Browse generated collections without changing Steam or the local draft."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import catalog, collection_plan, presets, ui_theme as T
from .gui_plan_dialogs import PlanImportDialog
from .ui_sidebar import Action
from .ui_components import ToggleSwitch


class PresetDialog(tk.Toplevel):
    def __init__(self, app, template=None):
        super().__init__(app.root)
        self.app = app
        self.ctx = app.ctx
        self.title("内置分类方案")
        self.configure(bg=T.BG)
        self.transient(app.root)
        self.grab_set()
        self.bind("<Escape>", lambda e: self.destroy())
        w, h = min(1000, self.winfo_screenwidth() - 32), min(630, self.winfo_screenheight() - 82)
        self.geometry(
            f"{w}x{h}+{max(0, (self.winfo_screenwidth() - w) // 2)}+{max(0, (self.winfo_screenheight() - h) // 2)}"
        )
        self.minsize(min(w, 850), min(h, 540))
        self.games = {g.appid: g for g in presets.eligible(self.ctx)}
        self.selection = app.selected_appids() & self.games.keys()
        self.scoped = tk.BooleanVar(self, bool(self.selection and app.table.checked_ids()))
        self.compact = tk.BooleanVar(self, True)
        self.include_missing = tk.BooleanVar(self, False)
        self.key = "genre"
        self.buttons = {}
        self.titles = {
            i: self.ctx.state.apps.get(str(i), {}).get("zh_name") or g.name
            for i, g in self.games.items()
        }

        nav = tk.Frame(self, bg=T.NAV, width=176)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        self._text(nav, "内置方案", 19, T.TEXT, True).pack(anchor="w", padx=21, pady=(22, 16))
        for k, item in presets.PRESETS.items():
            button = Action(nav, item.title, lambda k=k: self.select(k), nav=True, height=43)
            button.pack(fill="x", padx=12, pady=2)
            self.buttons[k] = button
        count = catalog.bundled().count
        self._text(nav, f"离线索引  {count:,} 款" if count else "仅使用本机缓存", 12, T.MUTED).pack(
            side="bottom", pady=24
        )
        body = tk.Frame(self, bg=T.BG)
        body.pack(fill="both", expand=True, padx=22, pady=19)
        header = tk.Frame(body, bg=T.BG)
        header.pack(fill="x")
        self.title_label = self._text(header, "", 22, T.TEXT, True)
        self.title_label.pack(side="left")
        self.summary = self._text(header, "", 14, T.SUCCESS, True)
        self.summary.pack(side="right")
        self.description = self._text(body, "", 13, T.MUTED)
        self.description.pack(anchor="w", pady=(6, 16))

        options = tk.Frame(body, bg=T.BG)
        options.pack(fill="x", pady=(0, 14))
        if self.selection:
            self._switch(options, f"仅整理选中 {len(self.selection)} 款", self.scoped).pack(
                side="left", padx=(0, 16)
            )
        self._switch(options, "未匹配放入待整理", self.include_missing).pack(side="left", padx=(0, 16))
        self.compact_option = self._switch(options, "按字母合并单作", self.compact)
        footer = tk.Frame(body, bg=T.BG)
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        self._text(footer, "通用方案不含个人库存", 12, T.MUTED).pack(side="left")
        self.next_button = Action(footer, "核对并应用…", self.review, primary=True)
        self.next_button.pack(side="right")
        self.share_button = Action(
            footer, "分享通用方案", lambda: self.export(universal=True), icon="down"
        )
        self.share_button.pack(side="right", padx=(0, 10))
        self.export_button = Action(footer, "导出个人清单", self.export)
        self.export_button.pack(side="right", padx=10)
        self.hint = self._text(body, "", 13, T.MUTED)
        self.hint.configure(wraplength=595, justify="left", anchor="w")
        self.hint.pack(side="bottom", fill="x", pady=(10, 0))
        panes = tk.Frame(body, bg=T.BG)
        panes.pack(fill="both", expand=True)
        panes.columnconfigure(0, weight=4, uniform="col")
        panes.columnconfigure(1, weight=5, uniform="col")
        panes.rowconfigure(0, weight=1)
        left = tk.Frame(panes, bg=T.SURFACE)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        right = tk.Frame(panes, bg=T.SURFACE)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        group_head = tk.Frame(left, bg=T.SURFACE)
        group_head.pack(fill="x", padx=12, pady=10)
        self._text(group_head, "收藏集", 14, T.TEXT, True).pack(side="left")
        self.search = tk.Entry(
            group_head,
            width=14,
            relief="flat",
            bg=T.SURFACE_2,
            fg=T.TEXT,
            insertbackground=T.TEXT,
            font=(T.FONT, -13),
        )
        self.search.pack(side="right", ipady=3)
        self._text(group_head, "查找", 12, T.MUTED).pack(side="right", padx=7)
        self.search.bind("<Return>", self._locate)
        self.search.bind("<KeyRelease>", self._locate)
        self.bind("<Control-f>", lambda e: self.search.focus_set())
        self.members_title = self._text(right, "游戏", 14, T.TEXT, True)
        self.members_title.pack(anchor="w", padx=14, pady=12)
        self.groups = self._list(left)
        self.groups.configure(columns=("name", "count"))
        self.groups.column("count", width=50, anchor="center", stretch=False)
        self.members = self._list(right)
        self.groups.bind("<<TreeviewSelect>>", self._show_group)
        self.members.bind("<<TreeviewSelect>>", self._show_game)
        if template:
            self.title("通用方案 · 按本机游戏库生成")
            self.scoped.set(False)
            self.compact.set(template["compact"])
            self.include_missing.set(template["include_missing"])
            self.key = template["key"]
        self.select(self.key)

    @staticmethod
    def _text(parent, text, size, color, bold=False):
        return tk.Label(
            parent,
            text=text,
            fg=color,
            bg=parent["bg"],
            font=(T.FONT, -size, "bold" if bold else "normal"),
        )

    def _switch(self, parent, title, var):
        row = tk.Frame(parent, bg=T.BG)
        ToggleSwitch(row, var, command=self.refresh).pack(side="left")
        self._text(row, title, 13, T.TEXT).pack(side="left", padx=(7, 0))
        return row

    @staticmethod
    def _list(parent):
        sb = ttk.Scrollbar(parent, orient="vertical")
        sb.pack(side="right", fill="y", pady=(0, 8))
        style = ttk.Style(parent)
        style.configure(
            "Preset.Treeview",
            background=T.SURFACE,
            fieldbackground=T.SURFACE,
            foreground=T.TEXT,
            borderwidth=0,
            rowheight=32,
            font=(T.FONT, -14),
        )
        style.map(
            "Preset.Treeview",
            background=[("selected", T.SELECTION)],
            foreground=[("selected", "#dcd5ff")],
        )
        box = ttk.Treeview(
            parent,
            style="Preset.Treeview",
            columns=("name",),
            show="",
            selectmode="browse",
            yscrollcommand=sb.set,
        )
        box.column("name", width=160, minwidth=65)
        box.tag_configure("missing", foreground=T.WARNING)
        sb.configure(command=box.yview)
        box.pack(fill="both", expand=True, padx=(8, 0), pady=(0, 8))
        return box

    def _locate(self, event):
        query = self.search.get().strip().casefold()
        if not query or not self.rows:
            return
        start = 0
        if event.keysym == "Return":
            if event.type == tk.EventType.KeyRelease:
                return
            if self.groups.selection():
                start = int(self.groups.selection()[0]) + 1
        for step in range(len(self.rows)):
            i = (start + step) % len(self.rows)
            name, ids = self.rows[i]
            match = next(
                (
                    aid
                    for aid in ids
                    if query in self.titles[aid].casefold()
                    or query in self.games[aid].name.casefold()
                    or query == str(aid)
                    or (
                        self.key in presets.CREDITS
                        and any(
                            query in v.casefold()
                            for v in (
                                presets.labels_for(self.games[aid], self.key)[0]
                                if aid in self.plan.supplemented
                                else getattr(self.games[aid], presets.CREDITS[self.key])
                            )
                        )
                    )
                ),
                None,
            )
            if query in name.casefold() or match is not None:
                self.groups.selection_set(str(i))
                self.groups.see(str(i))
                self._show_group()
                if match is not None:
                    self.members.selection_set(str(match))
                    self.members.see(str(match))
                return
        self.hint.configure(text="没有找到对应收藏集或游戏。")

    def select(self, key):
        self.key = key
        for k, b in self.buttons.items():
            b.active = k == key
            b.draw()
        self.title_label.configure(text=presets.PRESETS[key].title)
        self.description.configure(text=presets.PRESETS[key].description)
        if key in presets.CREDITS:
            self.compact_option.pack(side="left")
        else:
            self.compact_option.pack_forget()
        self.refresh()

    def refresh(self):
        scope = self.selection if self.scoped.get() else set(self.games)
        self.plan = presets.build(
            self.ctx,
            self.key,
            selection=scope,
            compact=self.compact.get(),
            include_missing=self.include_missing.get(),
        )
        self.rows = [(c.name, c.appids) for c in self.plan.collections]
        pending = presets.PRESETS[self.key].prefix + " · 待整理"
        hits = {i for name, ids in self.rows if name != pending for i in ids}
        missing = scope - hits
        if missing and not self.include_missing.get():
            self.rows.append(("未匹配（仅预览）", sorted(missing)))
        stats = f"匹配 {len(hits)} / {len(scope)} 款   ·   {len(self.plan.collections)} 个收藏集"
        if self.plan.supplemented:
            stats += f"   ·   索引补充 {len(self.plan.supplemented)}"
        if self.plan.inferred:
            stats += f"（含推测 {len(self.plan.inferred)}）"
        self.summary.configure(text=stats)
        self.search.delete(0, "end")
        self.groups.delete(*self.groups.get_children())
        self.active_row = None
        for idx, (name, ids) in enumerate(self.rows):
            tags = ("missing",) if idx >= len(self.plan.collections) or name == pending else ()
            self.groups.insert("", "end", iid=str(idx), values=("  " + name, len(ids)), tags=tags)
        for b in (self.next_button, self.export_button):
            b.configure(state="normal" if self.plan.collections else "disabled")
        self.members.delete(*self.members.get_children())
        if self.rows:
            self.groups.selection_set("0")
            self.groups.focus("0")
            self.groups.yview_moveto(0)
            self._show_group()
        else:
            self.members_title.configure(text="没有可整理的游戏")
            self.hint.configure(text="只处理当前库中的游戏，已跳过的游戏和软件工具不参与。")

    def _show_group(self, event=None):
        selection = self.groups.selection()
        if not selection or selection[0] == self.active_row:
            return
        self.active_row = selection[0]
        name, ids = self.rows[int(selection[0])]
        self.member_ids = sorted(ids, key=lambda i: self.titles[i].casefold())
        self.members_title.configure(text=f"游戏清单   ·   {len(ids)} 款")
        self.members.delete(*self.members.get_children())
        for i in self.member_ids:
            mark = (
                "  ·  推测"
                if i in self.plan.inferred
                else "  ·  索引"
                if i in self.plan.supplemented
                else ""
            )
            self.members.insert("", "end", iid=str(i), values=("  " + self.titles[i] + mark,))
        self.members.yview_moveto(0)
        self.hint.configure(text=f"{name}    ·    选择游戏查看详情")

    def _show_game(self, event=None):
        selection = self.members.selection()
        if not selection:
            return
        aid = int(selection[0])
        game = self.games[aid]
        if aid in self.plan.supplemented:
            labels, source = presets.labels_for(game, self.key)
            detail = (
                ("依据厂商与标题推测" if self.key == "franchise" else "依据标题或简介推测")
                if source == "inferred"
                else "离线索引"
            )
            detail += " · " + " / ".join(labels)
        elif self.key in presets.CREDITS:
            detail = " / ".join(getattr(game, presets.CREDITS[self.key])) or "未登记"
        elif self.key in ("theme", "genre"):
            detail = " / ".join(game.tag_names[:6])
        else:
            detail = game.name
        self.hint.configure(text=f"{self.titles[aid]}    ·    AppID {aid}    {detail}"[:144])

    def export(self, universal=False):
        if universal:
            plan = presets.universal(
                self.key, compact=self.compact.get(), include_missing=self.include_missing.get()
            )
            title = "分享通用方案（按接收者的全部游戏重新生成）"
        else:
            plan = self.plan
            title = "导出个人清单（包含当前方案的游戏名称和编号）"
        path = filedialog.asksaveasfilename(
            parent=self,
            title=title,
            defaultextension=".zip",
            initialfile=f"Steam分类_{plan.name}.zip",
            filetypes=[("Steam 统译分类方案", "*.zip")],
        )
        if not path:
            return
        try:
            collection_plan.export_plan(plan, Path(path))
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)
            return
        note = (
            "通用方案不含你的游戏名单。接收者使用 v3.4 或更新版本导入时，会按自己的游戏库生成分类。"
            if universal
            else f"已导出 {len(plan.collections)} 个收藏集，文件包含游戏名称与编号。"
        )
        messagebox.showinfo("导出完成", note, parent=self)

    def review(self):
        try:
            preview = collection_plan.match_plan(self.ctx, self.plan)
        except Exception as exc:
            messagebox.showerror("无法预览", str(exc), parent=self)
            return
        self.destroy()
        PlanImportDialog(self.app, preview, self.app._apply_plan_preview)
