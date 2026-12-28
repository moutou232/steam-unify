"""Dialogs for the Steam Chinese-name helper.

Kept separate from the main window so `gui.py` stays focused on layout and
task orchestration.  All category edits go through `category_state` so the
three-label cap is enforced in exactly one place.
"""

from __future__ import annotations

import os
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from . import (
    apply,
    category_model,
    category_state,
    guard,
    providers,
    translate,
    scoring,
    service,
    ui_widgets,
    ui_theme as T,
    ui_art,
)
from .state import APP_VERSION, State, stage_name
from .ui_components import RoundedSurface, ToggleSwitch
from .ui_sidebar import Action
from .ui_anim import set_motion_mode

APP_TITLE = f"Steam 统译 v{APP_VERSION} (Steam Unify)"

# Author / repo / feedback channel shown on first run and in 帮助 → 关于.
AUTHOR = "moutou"
GITHUB_REPO = "moutou232/steam-unify"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"
FEEDBACK_GROUP = "811327972"


def about_lines(first_run: bool = False) -> list[str]:
    """Text shown by the welcome card and 帮助 → 关于 (Kept UI-free for tests)."""
    lines = [
        f"Steam 统译 v{APP_VERSION}",
        "游戏名汉化 / 多标签分类 / 缓存级复原",
        "",
        f"制作者：{AUTHOR}",
        f"GitHub：{GITHUB_REPO}",
        f"反馈群：{FEEDBACK_GROUP}",
    ]
    if first_run:
        lines += [
            "",
            "使用提示：",
            "1. 点“自动翻译”，再点“应用名称 → 应用全部名称”写入 Steam；",
            "2. 若名字被 Steam 更新覆盖，用“工具 → 检查名称覆盖”回写；",
            "3. 设置里已默认开启只读锁定，可防止中文名被覆盖。",
        ]
    return lines


BG = ui_widgets.BG
PANEL = ui_widgets.PANEL
PANEL2 = ui_widgets.PANEL2
FG = ui_widgets.FG
MUTED = ui_widgets.MUTED
ACCENT = ui_widgets.ACCENT
GREEN = T.SUCCESS
ORANGE = T.WARNING
RED = T.DANGER
CATEGORY_COLORS = ui_widgets.CATEGORY_COLORS

SOURCE_LABEL = {
    **providers.LABELS,
    "official": "官方",
    "dictionary": "词典",
    "steam": "商店",
    "machine": "机翻",
    "manual": "手动",
    "already": "已中文",
    "original": "原文",
    "": "待翻译",
}

STATUS_FILTERS = [
    "全部",
    "已翻译",
    "待翻译",
    "待复原",
    "已复原",
    "已跳过",
    "已分类",
    "未分类",
    "机翻",
    "官方/词典",
    "手动",
    "已应用",
    "已安装",
    "已拥有",
]


def _center(dialog, parent):
    dialog.update_idletasks()
    w, h = dialog.winfo_reqwidth(), dialog.winfo_reqheight()
    x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    dialog.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")


class NameEditDialog(tk.Toplevel):
    def __init__(self, app, game, record):
        super().__init__(app.root)
        self.app = app
        self.game = game
        self.record = record
        self.title(f"编辑 - {record.get('orig_name') or game.name}")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(app.root)
        self.grab_set()
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.save())
        content = tk.Frame(self, bg=BG)
        content.pack(fill="both", expand=True, padx=24, pady=22)
        tk.Label(content, text="编辑中文名", font=(T.FONT, -21, "bold"), bg=BG, fg=FG).pack(anchor="w")
        head = tk.Frame(content, bg=PANEL)
        head.pack(fill="x", pady=18)
        self.cover = app.table.covers.get(game.appid, 116, 56)
        if self.cover:
            tk.Label(head, image=self.cover, bg=PANEL).pack(side="left", padx=12, pady=12)
        title = record.get("orig_name") or game.name
        tk.Label(
            head,
            text=title,
            font=(T.FONT, -15, "bold"),
            wraplength=350,
            justify="left",
            bg=PANEL,
            fg=FG,
        ).pack(anchor="w", padx=10, pady=(15, 3))
        src = str(record.get("source") or "")
        tk.Label(
            head,
            text=f"AppID  {game.appid}    ·    {SOURCE_LABEL.get(src, src)}",
            font=(T.FONT, -12),
            bg=PANEL,
            fg=MUTED,
        ).pack(anchor="w", padx=10, pady=(0, 14))
        self.name_var = tk.StringVar(value=str(record.get("zh_name") or ""))
        entry = ttk.Entry(content, textvariable=self.name_var, width=49, font=(T.FONT, -16))
        entry.pack(fill="x", ipady=4)
        entry.focus_set()
        entry.selection_range(0, "end")
        self.lock_var = tk.BooleanVar(value=bool(record.get("locked")))
        lock = tk.Frame(content, bg=BG)
        lock.pack(fill="x", pady=(18, 10))
        ToggleSwitch(lock, self.lock_var).pack(side="left")
        tk.Label(lock, text="锁定中文名", font=(T.FONT, -14), bg=BG, fg=FG).pack(side="left", padx=9)
        if record.get("error"):
            tk.Label(content, text=record["error"], wraplength=460, bg=BG, fg=ORANGE).pack(anchor="w")
        tk.Label(
            content,
            text="保存在本地，点击「应用名称」后才会写入 Steam。",
            font=(T.FONT, -13),
            bg=BG,
            fg=MUTED,
        ).pack(anchor="w")
        buttons = tk.Frame(content, bg=BG)
        buttons.pack(fill="x", pady=(20, 0))
        Action(buttons, "保存译名", self.save, primary=True).pack(side="right")
        Action(buttons, "取消", self.destroy).pack(side="right", padx=8)
        _center(self, app.root)

    def save(self) -> None:
        rec = self.record
        name = self.name_var.get().strip()
        old_name = str(rec.get("zh_name") or "")
        stage_name(rec, name)
        if name and name != old_name:
            rec["source"] = "manual"
            rec["name_selected_source"] = "manual"
            rec["name_selected_by"] = "manual"
            rec["source_url"] = ""
            rec["name_confidence"] = 1.0
            rec["detail"] = "手动修改"
            rec["translated_at"] = int(time.time())
        elif not name:
            rec["name_selected_source"] = ""
            rec["name_selected_by"] = ""
            rec["source_url"] = ""
            rec["name_confidence"] = 0.0
            rec["source"] = ""
            rec["detail"] = ""
        rec["locked"] = bool(self.lock_var.get())
        rec["error"] = ""
        if self.app.ctx:
            self.app.ctx.state.save()
        self.app.refresh_table()
        self.app.refresh_sidebar()
        self.app.refresh_inspector()
        self.app.log(f"已修改 {self.game.name} → {name or '(空)'}")
        self.destroy()


class CategoryPickerDialog(tk.Toplevel):
    def __init__(self, app, game, record):
        super().__init__(app.root)
        self.app = app
        self.game = game
        self.record = record
        self.categories = category_model.category_names()
        self.selected = category_state.get_categories(record)
        self.vars: dict[str, tk.BooleanVar] = {}
        self.check_buttons: list[tuple[str, tk.Checkbutton]] = []
        self.title(f"分类 - {record.get('orig_name') or game.name}")
        self.configure(bg=BG)
        self.geometry("660x700")
        self.minsize(560, 560)
        self.transient(app.root)
        self.grab_set()

        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x")
        tk.Label(
            head,
            text=record.get("orig_name") or game.name,
            bg=PANEL,
            fg=FG,
            font=("Microsoft YaHei UI", 12, "bold"),
            anchor="w",
        ).pack(side="left", padx=14, pady=10)
        tk.Label(
            head,
            text="最多 3 个分类，第一个为主分类",
            bg=PANEL,
            fg=MUTED,
        ).pack(side="right", padx=14)

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=10)
        tk.Label(body, text="已选（可上下调整顺序）", bg=BG, fg=FG).pack(anchor="w")
        sel_row = tk.Frame(body, bg=BG)
        sel_row.pack(fill="x", pady=(4, 8))
        self.sel_list = tk.Listbox(
            sel_row,
            height=4,
            bg=PANEL2,
            fg=FG,
            relief="flat",
            selectbackground="#2f5c7a",
            activestyle="none",
            exportselection=False,
        )
        self.sel_list.pack(side="left", fill="x", expand=True)
        sel_btns = tk.Frame(sel_row, bg=BG)
        sel_btns.pack(side="left", padx=(8, 0))
        ttk.Button(sel_btns, text="↑", width=3, command=lambda: self._move(-1)).pack(pady=1)
        ttk.Button(sel_btns, text="↓", width=3, command=lambda: self._move(1)).pack(pady=1)
        ttk.Button(sel_btns, text="移除", width=5, command=self._remove_sel).pack(pady=1)

        tk.Label(body, text="搜索分类", bg=BG, fg=MUTED).pack(anchor="w", pady=(4, 0))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._filter_checks())
        tk.Entry(
            body,
            textvariable=self.search_var,
            bg=PANEL2,
            fg=FG,
            insertbackground=FG,
            relief="flat",
        ).pack(fill="x", pady=(3, 8), ipady=4)

        checks = tk.Frame(body, bg=BG)
        checks.pack(fill="both", expand=True)
        for i, cat in enumerate(self.categories):
            var = tk.BooleanVar(value=cat in self.selected)
            self.vars[cat] = var
            cb = tk.Checkbutton(
                checks,
                text=cat,
                variable=var,
                command=lambda c=cat: self._on_check(c),
                bg=BG,
                fg=FG,
                selectcolor=PANEL2,
                activebackground=BG,
                activeforeground=FG,
                anchor="w",
            )
            cb.grid(row=i // 2, column=i % 2, sticky="w", padx=4, pady=2)
            self.check_buttons.append((cat, cb))

        rec_row = tk.Frame(body, bg=BG)
        rec_row.pack(fill="x", pady=(8, 4))
        self.rec_var = tk.StringVar(value="正在计算推荐 ...")
        tk.Label(
            rec_row,
            textvariable=self.rec_var,
            bg=BG,
            fg=ACCENT,
            wraplength=520,
            justify="left",
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(rec_row, text="填入推荐", command=self._use_recommendation).pack(side="right")

        self.lock_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            body,
            text="锁定分类（自动分类不覆盖）",
            variable=self.lock_var,
            bg=BG,
            fg=FG,
            selectcolor=PANEL2,
            activebackground=BG,
            activeforeground=FG,
        ).pack(anchor="w", pady=(4, 0))

        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Button(btns, text="取消", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(btns, text="保存", style="Accent.TButton", command=self.save).pack(
            side="right", padx=4
        )
        self._refresh_sel()
        self._recommend()

    def _refresh_sel(self) -> None:
        self.sel_list.delete(0, "end")
        for i, cat in enumerate(self.selected[:3]):
            self.sel_list.insert("end", f"{i + 1}. {cat}")
        for cat, var in self.vars.items():
            var.set(cat in self.selected)

    def _on_check(self, cat: str) -> None:
        if self.vars[cat].get():
            if cat not in self.selected:
                if len(self.selected) >= 3:
                    self.vars[cat].set(False)
                    messagebox.showinfo("最多 3 个", "每个游戏最多 3 个分类。", parent=self)
                    return
                self.selected.append(cat)
        else:
            if cat in self.selected:
                self.selected.remove(cat)
        self._refresh_sel()

    def _remove_sel(self) -> None:
        sel = self.sel_list.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.selected):
            self.selected.pop(idx)
            self._refresh_sel()

    def _move(self, delta: int) -> None:
        sel = self.sel_list.curselection()
        if not sel:
            return
        i = int(sel[0])
        j = i + delta
        if 0 <= j < len(self.selected):
            self.selected[i], self.selected[j] = self.selected[j], self.selected[i]
            self._refresh_sel()
            self.sel_list.selection_set(j)

    def _filter_checks(self) -> None:
        q = self.search_var.get().strip().lower()
        for cat, cb in self.check_buttons:
            if not q or q in cat.lower():
                cb.grid()
            else:
                cb.grid_remove()

    def _recommend(self) -> None:
        try:
            res = scoring.classify(
                self.game,
                description=getattr(self.game, "description", "") or "",
                extra_names=[str(self.record.get("orig_name") or "")],
            )
        except Exception as exc:
            self.rec_var.set(f"推荐失败：{exc}")
            return
        self.recommendation = res
        bits = [f"{cat}({res.scores.get(cat, 0):.1f})" for cat in res.categories]
        reasons = "；".join(f"{c}: {'/'.join(r[:2])}" for c, r in list(res.reasons.items())[:3])
        self.rec_var.set("推荐：" + "、".join(bits) + ("\n" + reasons if reasons else ""))

    def _use_recommendation(self) -> None:
        res = getattr(self, "recommendation", None)
        if not res:
            return
        self.selected = list(res.categories[:3])
        self._refresh_sel()

    def save(self) -> None:
        cats = category_state.normalize_categories(self.selected)
        category_state.set_categories(
            self.record, cats, source="manual", locked=bool(self.lock_var.get())
        )
        if self.app.ctx:
            self.app.ctx.state.save()
        self.app.refresh_table()
        self.app.refresh_sidebar()
        self.app.last_batch_snapshot = None
        self.app.log(f"已设置 {self.game.name} 分类：{' / '.join(cats) or '未分类'}")
        self.destroy()


class BatchCategoryDialog(tk.Toplevel):
    def __init__(self, app, appids: set[int], mode: str = "append"):
        super().__init__(app.root)
        self.app = app
        self.appids = sorted(appids)
        self.categories = category_model.category_names()
        self.targets: list[str] = []
        self.vars: dict[str, tk.BooleanVar] = {}
        self.title(f"批量分类 - 已选 {len(self.appids)} 个游戏")
        self.configure(bg=BG)
        self.geometry("700x650")
        self.minsize(560, 500)
        self.transient(app.root)
        self.grab_set()

        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x")
        tk.Label(
            head,
            text=f"本地批量分类 · {len(self.appids)} 个游戏",
            bg=PANEL,
            fg=FG,
            font=("Microsoft YaHei UI", 12, "bold"),
        ).pack(side="left", padx=14, pady=10)
        tk.Label(head, text="最多 3 个分类，不更改 Steam 收藏集", bg=PANEL, fg=MUTED).pack(
            side="right", padx=14
        )

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=10)
        mode_row = tk.Frame(body, bg=BG)
        mode_row.pack(fill="x", pady=(0, 8))
        tk.Label(mode_row, text="模式", bg=BG, fg=FG).pack(side="left")
        self.mode_var = tk.StringVar(value=mode)
        for value, label in (("append", "追加"), ("replace", "替换"), ("remove", "移除")):
            tk.Radiobutton(
                mode_row,
                text=label,
                value=value,
                variable=self.mode_var,
                bg=BG,
                fg=FG,
                selectcolor=PANEL2,
                activebackground=BG,
                activeforeground=FG,
                command=self._refresh,
            ).pack(side="left", padx=(10, 2))

        tk.Label(body, text="目标分类", bg=BG, fg=FG).pack(anchor="w")
        checks = tk.Frame(body, bg=BG)
        checks.pack(fill="x", pady=(4, 8))
        for i, cat in enumerate(self.categories):
            var = tk.BooleanVar(value=False)
            self.vars[cat] = var
            tk.Checkbutton(
                checks,
                text=cat,
                variable=var,
                command=lambda c=cat: self._on_check(c),
                bg=BG,
                fg=FG,
                selectcolor=PANEL2,
                activebackground=BG,
                activeforeground=FG,
                anchor="w",
            ).grid(row=i // 3, column=i % 3, sticky="w", padx=3, pady=2)

        tk.Label(body, text="预览", bg=BG, fg=FG).pack(anchor="w", pady=(6, 0))
        self.preview_var = tk.StringVar(value="")
        tk.Label(
            body,
            textvariable=self.preview_var,
            bg=PANEL,
            fg=MUTED,
            justify="left",
            anchor="nw",
            wraplength=640,
            padx=10,
            pady=8,
        ).pack(fill="x", pady=4)

        self.trunc_var = tk.StringVar(value="")
        tk.Label(
            body,
            textvariable=self.trunc_var,
            bg=BG,
            fg=ORANGE,
            justify="left",
            anchor="nw",
            wraplength=640,
        ).pack(fill="x")

        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x", padx=14, pady=(0, 12))
        ttk.Button(btns, text="取消", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(btns, text="应用批量分类", style="Accent.TButton", command=self.apply).pack(
            side="right", padx=4
        )
        self._refresh()

    def _on_check(self, cat: str) -> None:
        if self.vars[cat].get():
            if len(self.targets) >= 3:
                self.vars[cat].set(False)
                messagebox.showinfo("最多 3 个", "目标分类最多选择 3 个。", parent=self)
                return
            if cat not in self.targets:
                self.targets.append(cat)
        else:
            if cat in self.targets:
                self.targets.remove(cat)
        self._refresh()

    def _refresh(self) -> None:
        mode = self.mode_var.get()
        if mode != "remove" and not self.targets:
            self.preview_var.set("请选择 1-3 个目标分类。")
            self.trunc_var.set("")
            return
        try:
            preview = service.batch_preview(self.app.ctx, self.appids, self.targets, mode)
        except Exception as exc:
            self.preview_var.set(f"无法预览：{exc}")
            self.trunc_var.set("")
            return
        mode_label = {
            "append": "追加（保留原分类）",
            "replace": "替换（只保留目标）",
            "remove": "移除目标分类",
        }.get(mode, mode)
        self.preview_var.set(
            f"选中 {len(self.appids)} 个；将修改 {len(preview.changed)} 个；"
            f"超限截断 {len(preview.truncated)} 个；其中原本锁定 {len(preview.locked)} 个。\n"
            f"模式：{mode_label}"
        )
        if preview.truncated:
            lines = [
                f"{self.app.games_by_id[p.appid].name}: 丢弃 {' / '.join(p.dropped)}"
                for p in preview.truncated[:8]
            ]
            self.trunc_var.set("将丢弃的分类：\n" + "\n".join(lines))
        else:
            self.trunc_var.set("")

    def apply(self) -> None:
        mode = self.mode_var.get()
        if mode != "remove" and not self.targets:
            messagebox.showinfo("提示", "请先选择目标分类。", parent=self)
            return
        try:
            preview = service.batch_preview(self.app.ctx, self.appids, self.targets, mode)
        except Exception as exc:
            messagebox.showerror("批量分类", str(exc), parent=self)
            return
        if not preview.changed:
            messagebox.showinfo("提示", "没有需要修改的游戏。", parent=self)
            return
        if not messagebox.askyesno(
            "确认批量分类",
            f"将修改 {len(preview.changed)} 个游戏（共选中 {len(self.appids)} 个）。\n"
            + (
                f"有 {len(preview.truncated)} 个游戏超过 3 个分类，将截断。\n"
                if preview.truncated
                else ""
            )
            + "继续？",
            parent=self,
        ):
            return
        snapshot = service.batch_apply(self.app.ctx, preview)
        self.app.last_batch_snapshot = snapshot
        self.app._update_undo_button()
        self.app.refresh_table()
        self.app.refresh_sidebar()
        self.app.log(f"批量分类完成：修改 {len(preview.changed)} 个，截断 {len(preview.truncated)} 个")
        self.destroy()


class SourcePriorityDialog(tk.Toplevel):
    def __init__(self, app, order: list[str], on_save, parent=None):
        super().__init__(parent or app.root)
        self.app = app
        self.on_save = on_save
        self.order = providers.normalize_priority_order(order)
        self.title("参考源优先级")
        self.configure(bg=BG)
        self.geometry("560x500")
        self.minsize(500, 420)
        self.transient(self.master)
        self.grab_set()
        tk.Label(
            self,
            text="手动选择（始终最高，不可调整）",
            bg=PANEL,
            fg=GREEN,
            anchor="w",
            padx=14,
            pady=8,
        ).pack(fill="x")
        tk.Label(
            self,
            text="靠前的来源有结果时优先使用；没有结果时自动使用下一个。",
            bg=BG,
            fg=MUTED,
            anchor="w",
            padx=14,
            pady=4,
        ).pack(fill="x")
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=14, pady=4)
        self.lb = tk.Listbox(
            body,
            bg=PANEL2,
            fg=FG,
            selectbackground="#2a475e",
            selectforeground="#ffffff",
            relief="flat",
            activestyle="none",
            font=("Microsoft YaHei UI", 10),
        )
        self.lb.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(body, orient="vertical", command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._render()

        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", padx=14, pady=4)
        ttk.Button(buttons, text="上移", command=lambda: self._move(-1)).pack(side="left", padx=3)
        ttk.Button(buttons, text="下移", command=lambda: self._move(1)).pack(side="left", padx=3)
        ttk.Button(buttons, text="恢复默认", command=self._reset).pack(side="left", padx=3)
        ttk.Button(buttons, text="本地优先", command=self._local_first).pack(side="left", padx=3)
        self.reselect_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            self,
            text="保存后按新顺序重选已有自动译名（不自动写入 Steam）",
            variable=self.reselect_var,
            bg=BG,
            fg=FG,
            selectcolor=PANEL2,
            activebackground=BG,
            activeforeground=FG,
            anchor="w",
        ).pack(fill="x", padx=14, pady=4)
        bottom = tk.Frame(self, bg=BG)
        bottom.pack(fill="x", padx=14, pady=(4, 12))
        ttk.Button(bottom, text="取消", command=self.destroy).pack(side="right", padx=4)
        ttk.Button(bottom, text="保存", style="Accent.TButton", command=self._save).pack(
            side="right", padx=4
        )

    def _render(self):
        self.lb.delete(0, "end")
        for i, source in enumerate(self.order, 1):
            self.lb.insert("end", f"{i}. {providers.LABELS.get(source, source)}")
        if self.lb.size():
            self.lb.selection_set(0)

    def _move(self, delta: int):
        sel = self.lb.curselection()
        if not sel:
            return
        i = int(sel[0])
        j = i + delta
        if j < 0 or j >= len(self.order):
            return
        self.order[i], self.order[j] = self.order[j], self.order[i]
        self._render()
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(j)
        self.lb.see(j)

    def _local_first(self):
        self.order = providers.normalize_priority_order(["dictionary", "steam_official", *self.order])
        self._render()

    def _reset(self):
        self.order = list(providers.DEFAULT_SOURCE_ORDER)
        self._render()

    def _save(self):
        self.on_save(list(self.order), bool(self.reselect_var.get()))
        self.destroy()


class SettingsDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("设置")
        self.configure(bg=BG)
        s = app.settings
        self.vars = {}
        self.bind("<Escape>", lambda e: self.destroy())
        frame = tk.Frame(self, bg=BG)
        frame.pack(fill="both", expand=True, padx=24, pady=20)
        tk.Label(frame, text="设置", bg=BG, fg=FG, font=(T.FONT, -22, "bold")).pack(
            anchor="w", pady=(0, 16)
        )
        tabs = tk.Frame(frame, bg=BG)
        tabs.pack(fill="x", pady=(0, 12))
        panel = tk.Frame(frame, bg=PANEL, width=620, height=350)
        panel.pack(fill="both", expand=True)
        panel.grid_propagate(False)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)
        self.pages = []
        self.tabs = []
        for index, title in enumerate(("游戏库与窗口", "翻译与网络", "写入与备份")):
            page = tk.Frame(panel, bg=PANEL)
            page.grid(row=0, column=0, sticky="nsew", padx=18, pady=14)
            self.pages.append(page)
            button = Action(tabs, title, lambda i=index: self.show_page(i), width=146)
            button.pack(side="left", padx=(0, 8))
            self.tabs.append(button)
        library, network, safety = self.pages

        def row(page, title, description=""):
            host = tk.Frame(page, bg=PANEL)
            host.pack(fill="x", pady=7)
            labels = tk.Frame(host, bg=PANEL)
            labels.pack(side="left", fill="x", expand=True)
            tk.Label(labels, text=title, bg=PANEL, fg=FG, font=(T.FONT, -14)).pack(anchor="w")
            if description:
                tk.Label(labels, text=description, bg=PANEL, fg=MUTED, font=(T.FONT, -12)).pack(
                    anchor="w"
                )
            return host

        def toggle(page, key, title, description=""):
            self.vars[key] = tk.BooleanVar(value=bool(s.get(key)))
            ToggleSwitch(row(page, title, description), self.vars[key]).pack(side="right", padx=4)

        def entry(page, key, title, hint):
            self.vars[key] = tk.StringVar(value=str(s.get(key) or ""))
            ttk.Entry(
                row(page, title, hint), textvariable=self.vars[key], font=(T.FONT, -13), width=37
            ).pack(side="right", padx=4)

        def choice(key, title, values, default):
            self.vars[key] = tk.StringVar(value=s.get(key) or default)
            host = row(library, title)
            for value, label in reversed(values):
                tk.Radiobutton(
                    host,
                    variable=self.vars[key],
                    value=value,
                    text=label,
                    font=(T.FONT, -13),
                    bg=PANEL,
                    fg=FG,
                    selectcolor=PANEL2,
                    activebackground=PANEL,
                    activeforeground=FG,
                ).pack(side="right", padx=5)

        entry(library, "steam_root", "Steam 安装目录", "留空时自动识别")
        entry(library, "account", "账号目录", "留空时使用当前账号")
        toggle(library, "all_known", "显示缓存中的全部游戏", "包括家庭共享和其他账号的本地缓存")
        toggle(library, "include_software", "显示软件和工具")
        choice(
            "window_mode",
            "启动窗口",
            [("maximized", "最大化"), ("fullscreen", "全屏"), ("windowed", "记住窗口大小")],
            "maximized",
        )
        choice(
            "ui_motion", "界面动效", [("full", "完整"), ("reduced", "减少"), ("off", "关闭")], "full"
        )

        toggle(network, "use_network", "允许联网",
               f"关闭后仍可用内置词典（{translate.bundled_count():,} 款）和 Steam 本地中文名")
        toggle(network, "auto_translate_new", "启动时自动翻译", "自动处理新增游戏和待翻译游戏")
        entry(network, "proxy", "代理地址", "留空直连，如 http://127.0.0.1:7890")
        self._source_priority = providers.normalize_priority_order(s.get("source_priority"))
        self._reselect_priority = False
        self.priority_summary = tk.StringVar()
        self._update_priority_summary()
        host = row(network, "翻译来源优先级")
        Action(host, "调整顺序", self.open_source_priority).pack(side="right")
        tk.Label(
            network, textvariable=self.priority_summary, bg=PANEL, fg=ACCENT, font=(T.FONT, -13)
        ).pack(anchor="w")
        self.probe_button = Action(network, "测试联网翻译", self.test_network, width=146)
        self.probe_button.pack(anchor="w", pady=13)

        toggle(safety, "restart_steam", "应用完成后重新启动 Steam")
        toggle(
            safety,
            "auto_repair_names",
            "启动时自动修复被覆盖的名称",
            "仅在 Steam 已退出时回写已应用的名称",
        )
        toggle(
            safety,
            "lock_appinfo",
            "将写入后的缓存设为只读",
            "会影响同一缓存分片内其他游戏的信息更新，可在工具中解除",
        )
        self.vars["backup_keep"] = tk.IntVar(value=int(s.get("backup_keep", 10)))
        tk.Spinbox(
            row(safety, "保留自动备份", "保留最近 1 至 50 份"),
            from_=1,
            to=50,
            textvariable=self.vars["backup_keep"],
            width=6,
            bg=PANEL2,
            fg=FG,
            insertbackground=FG,
            buttonbackground=PANEL2,
            font=(T.FONT, -15),
            relief="flat",
        ).pack(side="right", padx=4)
        Action(safety, "打开备份目录", self.open_backups).pack(anchor="w", pady=12)
        footer = tk.Frame(frame, bg=BG)
        footer.pack(fill="x", pady=(16, 0))
        Action(footer, "保存并重载", self.save, primary=True).pack(side="right")
        Action(footer, "取消", self.destroy).pack(side="right", padx=8)
        self.show_page(0)
        _center(self, app.root)

    def show_page(self, index):
        self.pages[index].lift()
        for i, tab in enumerate(self.tabs):
            tab.active = i == index
            tab.draw()

    def _update_priority_summary(self) -> None:
        labels = [providers.LABELS.get(s, s) for s in self._source_priority[:4]]
        self.priority_summary.set(
            " > ".join(labels) + (" > …" if len(self._source_priority) > 4 else "")
        )

    def open_source_priority(self) -> None:
        child = SourcePriorityDialog(self.app, self._source_priority, self._apply_priority, parent=self)

        def restore_focus(event):
            if event.widget is child and self.winfo_exists():
                self.grab_set()
                self.focus_set()

        child.bind("<Destroy>", restore_focus, add="+")

    def _apply_priority(self, order: list[str], reselect: bool) -> None:
        self._source_priority = providers.normalize_priority_order(order)
        self._reselect_priority = reselect
        self._update_priority_summary()

    def open_backups(self) -> None:
        apply.BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(apply.BACKUP_ROOT))
        except Exception as exc:
            messagebox.showerror("错误", str(exc), parent=self)

    def test_network(self) -> None:
        if not self.vars["use_network"].get():
            messagebox.showinfo("测试翻译源", "请先勾选允许联网，再进行测试。", parent=self)
            return
        if getattr(self, "_probing", False):
            return
        self._probing = True
        proxy = str(self.vars["proxy"].get() or "").strip() or None
        self.probe_button.configure(text="测试中…", state="disabled")

        def work():
            try:
                msg = providers.format_probe(providers.probe_sources(proxy))
            except Exception as exc:
                msg = f"测试失败：{exc}"
            self.app.bus.put(("source_probe", (self, msg)))

        threading.Thread(target=work, daemon=True).start()

    def finish_probe(self, msg: str) -> None:
        self._probing = False
        self.app.log(msg)
        if self.winfo_exists():
            self.probe_button.configure(text="测试联网翻译", state="normal")
            messagebox.showinfo("翻译源实测", msg, parent=self)

    def save(self) -> None:
        try:
            keep = int(self.vars["backup_keep"].get())
            if not 1 <= keep <= 50:
                raise ValueError
        except (tk.TclError, ValueError):
            self.show_page(2)
            messagebox.showerror("设置", "备份保留数量应为 1 至 50 的整数。", parent=self)
            return
        new = {
            "steam_root": str(self.vars["steam_root"].get()).strip(),
            "account": str(self.vars["account"].get()).strip(),
            "proxy": str(self.vars["proxy"].get()).strip(),
            "include_software": bool(self.vars["include_software"].get()),
            "all_known": bool(self.vars["all_known"].get()),
            "auto_translate_new": bool(self.vars["auto_translate_new"].get()),
            "use_network": bool(self.vars["use_network"].get()),
            "restart_steam": bool(self.vars["restart_steam"].get()),
            "lock_appinfo": bool(self.vars["lock_appinfo"].get()),
            "auto_repair_names": bool(self.vars["auto_repair_names"].get()),
            "backup_keep": keep,
            "window_mode": str(self.vars["window_mode"].get() or "maximized"),
            "ui_motion": str(self.vars["ui_motion"].get() or "full"),
            "source_priority": list(self._source_priority),
        }
        old = dict(self.app.settings)
        self.app.settings.update(new)
        set_motion_mode(str(new.get("ui_motion") or "full"))
        if self.app.ctx:
            self.app.ctx.state.save_settings(self.app.settings)
        else:
            State.load().save_settings(self.app.settings)
        reselected = 0
        if self._reselect_priority and self.app.ctx:
            reselected = providers.reselect_cached_candidates(self.app.ctx.state, self._source_priority)
            self.app.refresh_table()
            self.app.refresh_sidebar()
            self.app.refresh_inspector()
            self.app.log(f"已按新顺序重选 {reselected} 个自动译名；点“应用名称”后才会写入 Steam")
        self.destroy()
        need_reload = any(
            old.get(k) != new.get(k) for k in ("steam_root", "account", "include_software", "all_known")
        )
        if need_reload:
            self.app.reload()
        else:
            self.app.update_status()
        self.app.apply_window_mode()


class NameDriftDialog(tk.Toplevel):
    """List the names Steam replaced and offer one-click write-back."""

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("检查名称覆盖")
        self.configure(bg=PANEL)
        self.transient(app.root)
        self.grab_set()
        self.resizable(False, False)
        self.surface = RoundedSurface(self, radius=14, padding=16)
        self.surface.pack(fill="both", expand=True)
        content = self.surface.inner

        try:
            self.report = service.do_scan_drift(app.ctx)
        except Exception as exc:
            messagebox.showerror("检查失败", str(exc), parent=self)
            self.destroy()
            return

        report = self.report
        locked, total = guard.lock_state(app.ctx.env)
        kind = {
            "shards": "分片缓存 appinfo_*.vdf",
            "monolithic": "单文件缓存 appinfo.vdf",
        }.get(report.cache_kind, "未找到 appinfo 缓存")
        tk.Label(content, text=f"Steam 名称守护 · {kind}", bg=PANEL, fg=FG).pack(anchor="w")
        rows = [
            f"已记录应用名称：{report.applied_total} 个",
            f"名称正常：{max(0, report.checked - report.count)} 个",
            f"被 Steam 覆盖：{report.count} 个",
        ]
        if report.missing:
            rows.append(f"缓存中已不存在（家庭共享失效/下架）：{len(report.missing)} 个")
        if report.recent_refreshes:
            rows.append(
                f"Steam 最近刷新：{len(report.recent_refreshes)} 个，"
                f"其中 {len(report.refreshed_drifted)} 个名称被覆盖"
            )
        if locked:
            rows.append(f"只读锁定：{locked}/{total} 个 appinfo 文件")
        tk.Label(content, text="\n".join(rows), bg=PANEL, fg=MUTED, justify="left").pack(
            anchor="w", pady=(4, 8)
        )

        if report.drifted:
            box = tk.Frame(content, bg=PANEL2)
            box.pack(fill="both", expand=True)
            lb = tk.Listbox(
                box,
                height=min(12, max(4, len(report.drifted))),
                width=92,
                bg=PANEL2,
                fg=FG,
                relief="flat",
                highlightthickness=0,
            )
            lb.pack(side="left", fill="both", expand=True, padx=4, pady=4)
            scroll = tk.Scrollbar(box, command=lb.yview)
            scroll.pack(side="right", fill="y")
            lb.configure(yscrollcommand=scroll.set)
            refreshed = set(report.refreshed_drifted)
            for appid in sorted(report.drifted, key=lambda a: str(a)):
                rec = app.ctx.state.get_app(appid)
                zh = str(rec.get("zh_name") or "")
                mark = "  [Steam 刚刷新]" if appid in refreshed else ""
                lb.insert(
                    "end",
                    f"{appid}  {zh}  ←  {report.drifted[appid]}{mark}",
                )
        else:
            tk.Label(
                content,
                text="没有已应用的名称可供检查。"
                if not report.applied_total
                else "本次未发现名称被覆盖。",
                bg=PANEL,
                fg=MUTED,
                wraplength=760,
                justify="left",
            ).pack(anchor="w", pady=6)

        btns = tk.Frame(content, bg=PANEL)
        btns.pack(fill="x", pady=(10, 0))
        if report.drifted:
            ttk.Button(
                btns,
                text="仅回写（需先退出 Steam）",
                command=lambda: self._start(lock=False, restart=False, close=False),
            ).pack(side="left", padx=4)
            ttk.Button(
                btns,
                text="回写并重启 Steam",
                style="Accent.TButton",
                command=lambda: self._start(lock=False, restart=True, close=True),
            ).pack(side="left", padx=4)
            ttk.Button(
                btns,
                text="回写并锁定（推荐）",
                command=lambda: self._start(lock=True, restart=True, close=True),
            ).pack(side="left", padx=4)
            ttk.Button(btns, text="全部重写…", command=self._full_rewrite).pack(side="left", padx=4)
        if locked:
            ttk.Button(btns, text="解除只读锁定", command=self._unlock).pack(side="left", padx=4)
        ttk.Button(btns, text="关闭", command=self.destroy).pack(side="right", padx=4)

        self.update_idletasks()
        w, h = (
            self.surface.fit_content(860, 460) if report.drifted else self.surface.fit_content(655, 210)
        )
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(w, sw - 40), min(h, sh - 80)
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(20, (sh - h) // 2)}")

    def _start(self, *, lock: bool, restart: bool, close: bool) -> None:
        report = self.report
        action = "会关闭并重启 Steam。" if close and restart else "需要先退出 Steam。"
        if lock:
            action += "写入后将锁定相关缓存文件。"
        if not messagebox.askyesno(
            "回写名称",
            f"将向 Steam 回写 {report.count} 款游戏的名称。{action}\n是否继续？",
            parent=self,
            default="no",
        ):
            return
        self.destroy()

        def work():
            return service.do_repair_drift(
                self.app.ctx,
                restart=restart,
                lock=lock,
                allow_close=close,
                report=report,
                log=lambda m: self.app.bus.put(("log", m)),
            )

        self.app.run_task("guard_apply", work)

    def _full_rewrite(self) -> None:
        self.destroy()
        self.app.on_autofix()

    def _unlock(self) -> None:
        self.destroy()
        self.app.on_unlock_appinfo()


class AboutDialog(tk.Toplevel):
    """Author / repo / feedback card used by the welcome and 关于 entry."""

    def __init__(self, app, first_run: bool = False):
        super().__init__(app.root)
        self.app = app
        self.first_run = first_run
        self.title("欢迎使用 Steam 统译" if first_run else "关于 Steam 统译")
        self.configure(bg=BG)
        self.transient(app.root)
        self.grab_set()
        self.resizable(False, False)
        self.bind("<Escape>", lambda e: self.destroy())
        pane = tk.Frame(self, bg=BG)
        pane.pack(padx=22, pady=22)
        sky = tk.Canvas(pane, width=532, height=108, bg=BG, bd=0, highlightthickness=0)
        sky.pack()
        self.sky = ui_art.panorama(532, 108)
        if self.sky:
            sky.create_image(0, 0, image=self.sky, anchor="nw")
        sky.create_text(23, 40, text="Steam 统译", font=(T.FONT, -24, "bold"), fill="white", anchor="w")
        sky.create_text(
            23,
            75,
            text=f"STEAM UNIFY    /    v{APP_VERSION}",
            font=("Segoe UI", -13),
            fill="#cecbff",
            anchor="w",
        )
        if first_run:
            for i, title in enumerate(
                [
                    "自动翻译会将译名保存到本地。",
                    "选中游戏可对照原名、查看来源，双击即可编辑。",
                    "确认译名后，通过「应用名称」写入 Steam。",
                ],
                1,
            ):
                row = tk.Frame(pane, bg=BG)
                row.pack(fill="x", pady=(12, 0))
                tk.Label(row, text=f"0{i}", bg=BG, fg=ACCENT, font=("Segoe UI", -14, "bold")).pack(
                    side="left"
                )
                tk.Label(row, text=title, bg=BG, fg=FG, font=(T.FONT, -14)).pack(side="left", padx=9)
        tk.Label(
            pane,
            text=f"制作者  {AUTHOR}     ·     反馈群  {FEEDBACK_GROUP}",
            font=(T.FONT, -13),
            bg=BG,
            fg=MUTED,
        ).pack(anchor="w", pady=(20, 0))
        self.status_var = tk.StringVar(value=GITHUB_REPO)
        tk.Label(pane, textvariable=self.status_var, bg=BG, fg=MUTED).pack(anchor="w")
        buttons = tk.Frame(pane, bg=BG)
        buttons.pack(fill="x", pady=(18, 0))
        Action(buttons, "GitHub ↗", self._open_repo).pack(side="left")
        Action(buttons, "复制群号", self._copy_group).pack(side="left", padx=8)
        Action(buttons, "开始使用" if first_run else "关闭", self.destroy, primary=True).pack(
            side="right"
        )
        _center(self, app.root)

    def _open_repo(self) -> None:
        try:
            webbrowser.open(GITHUB_URL)
            self.status_var.set(f"已在浏览器打开 {GITHUB_REPO}")
        except Exception as exc:
            self.status_var.set(f"打开失败：{exc}")

    def _copy_group(self) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(FEEDBACK_GROUP)
            self.update()
            self.status_var.set(f"已复制反馈群号 {FEEDBACK_GROUP}")
        except Exception as exc:
            self.status_var.set(f"复制失败：{exc}")
