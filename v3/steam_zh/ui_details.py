"""Game details and source comparison. Previewing a row never checks it."""

import tkinter as tk
from urllib.parse import quote
import webbrowser

from . import ui_theme as T, providers, category_state
from .ui_widgets import _round_rect, FloatingScrollbar
from .ui_sidebar import ICONS


class GameDetails(tk.Canvas):
    def __init__(self, parent, app):
        super().__init__(
            parent, bg=T.SURFACE, bd=0, highlightthickness=0, width=240, height=150, yscrollincrement=12
        )
        self.app = app
        self.appid = None
        self.row = None
        self.choice = -1
        self.bind("<Configure>", self.draw)
        self.bind("<MouseWheel>", lambda e: self.yview_scroll(3 if e.delta < 0 else -3, "units"))
        self.bind("<Motion>", self._hover)
        self.bind("<Button-1>", self._click)
        self.scroll = FloatingScrollbar(self, command=self.yview)
        self.configure(yscrollcommand=self.scroll.set)
        self.actions = []

    def _action(self, e):
        y = self.canvasy(e.y)
        for x1, y1, x2, y2, fn in self.actions:
            if x1 <= e.x <= x2 and y1 <= y <= y2:
                return fn

    def _hover(self, e):
        self.configure(cursor="hand2" if self._action(e) else "")

    def _click(self, e):
        if fn := self._action(e):
            fn()

    def show(self, row):
        self.row = row
        appid = row.appid if row else None
        if appid != self.appid:
            self.yview_moveto(0)
            self.appid = appid
            self.choice = 0
        self.draw()

    def _choose(self, i):
        self.choice = i
        self.draw()

    def draw(self, event=None):
        self.actions = []
        self.delete("all")
        app = self.app
        row = self.row
        w = self.winfo_width()
        if w < 100:
            return

        def text(x, y, label, size=13, color=T.TEXT, bold=False, anchor="w", **kw):
            return self.create_text(
                x,
                y,
                anchor=anchor,
                text=label,
                fill=color,
                font=(T.FONT, -size, "bold" if bold else "normal"),
                **kw,
            )

        def block(y, value, size=14, color=T.TEXT, bold=False):
            label = text(14, y, value, size, color, bold, "nw", width=w - 28)
            return self.bbox(label)[3] + 6

        def button(x, y, x2, name, fn, primary=False):
            bg = T.PRIMARY if primary else T.SURFACE_2
            _round_rect(self, x, y, x2, y + 34, 8, fill=bg, outline=bg if primary else T.BORDER_2)
            text((x + x2) / 2, y + 16, name, 13, "white" if primary else T.TEXT, primary, "center")
            self.actions.append((x, y, x2, y + 34, fn))

        text(14, 20, "游戏预览" if row and not app.table.active_ids() else "游戏详情", 15, bold=True)
        self.create_text(w - 22, 20, text=ICONS["close"], fill=T.MUTED, font=(T.ICON, -13))
        self.actions.append((w - 42, 0, w, 38, app._toggle_inspector))
        if not row:
            self.configure(scrollregion=(0, 0, w, 100))
            self.yview_moveto(0)
            block(60, "选择一款游戏查看详情与参考译名。", 13, T.MUTED)
            return
        aid = row.appid
        rec = app.ctx.state.get_app(aid)
        h = int((w - 28) * 0.467)
        self.cover = app.table.covers.get(aid, w - 28, h)
        if self.cover:
            self.create_image(14, 46, image=self.cover, anchor="nw")
        else:
            _round_rect(self, 14, 46, w - 14, 46 + h, 10, fill="#272943", outline="")
            self.create_text(w / 2, 46 + h / 2, text="\ue7fc", font=(T.ICON, -38), fill=T.ACCENT)
        y = block(
            58 + h, row.zh if app.workspace == "categories" and row.zh else row.orig, 16, T.TEXT, True
        )
        text(14, y + 8, f"AppID  {aid}", 12, T.MUTED)
        text(
            w - 14,
            y + 8,
            "已安装" if row.installed else "未安装",
            12,
            T.SUCCESS if row.installed else T.DIM,
            anchor="e",
        )
        y += 32
        self.create_line(14, y, w - 14, y, fill=T.BORDER)
        if app.workspace == "categories":
            text(14, y + 24, "Steam 收藏集", 14, bold=True)
            y = block(y + 45, "  ·  ".join(row.categories) or "未加入收藏集", 14, T.ACCENT)
            text(14, y + 24, "本地分类", 14, bold=True)
            text(w - 14, y + 24, "编辑  ↗", 13, T.ACCENT, anchor="e")
            self.actions.append((w - 82, y + 4, w - 6, y + 41, lambda: app._open_category(aid)))
            y = block(
                y + 45, "  ·  ".join(category_state.get_categories(rec)) or "暂无本地分类", 14, T.TEXT
            )
            y = (
                block(
                    y + 10,
                    "本地分类仅保存在工具中。要更改 Steam 收藏集，请使用上方的“管理收藏集”。",
                    13,
                    T.MUTED,
                )
                + 18
            )
        else:
            if row.local_name:
                y = block(y + 9, "上方为当前库名，原名尚未核实。", 12, T.WARNING)
            text(14, y + 23, "中文译名", 13, T.MUTED)
            text(w - 14, y + 23, "编辑  ↗", 13, T.ACCENT, anchor="e")
            self.actions.append((w - 82, y + 4, w - 6, y + 41, lambda: app._open_name(aid)))
            y = block(y + 39, row.zh or "暂无译名", 16, T.TEXT if row.zh else T.DIM, True)
            if row.zh:
                y = block(y + 1, row.source + "   ·   " + row.status, 12, T.MUTED)
            if rec.get("error"):
                y = block(y + 2, str(rec["error"]), 12, T.WARNING)
            y += 8
            loading = aid in app._source_loading
            button(
                14,
                y,
                w - 14,
                "正在查询…" if loading else "获取参考译名",
                app._fetch_selected_sources,
                True,
            )
            y += 54
            candidates = app._inspector_candidates
            if candidates:
                text(14, y, "译名候选", 14, bold=True)
                text(w - 14, y, f"{len(candidates)} 个不同译名", 12, T.MUTED, anchor="e")
                y += 20
                if not 0 <= self.choice < len(candidates):
                    self.choice = 0
                for i, c in enumerate(candidates):
                    active = i == self.choice
                    label = c.get("label") or providers.LABELS.get(c.get("source"), c.get("source"))
                    text(26, y + 15, label, 12, T.ACCENT if active else T.MUTED)
                    text(
                        w - 28,
                        y + 15,
                        "仅供参考" if c.get("source") == "offline_hint"
                        else f"匹配评分 {float(c.get('confidence') or 0) * 100:.0f}",
                        12,
                        T.MUTED,
                        anchor="e",
                    )
                    end = (
                        self.bbox(text(26, y + 28, c.get("name"), 14, anchor="nw", width=w - 52))[3]
                        + 11
                    )
                    rect = _round_rect(
                        self,
                        14,
                        y,
                        w - 14,
                        end,
                        9,
                        fill=T.SELECTION if active else T.SURFACE_2,
                        outline=T.PRIMARY if active else T.BORDER,
                    )
                    self.tag_lower(rect)
                    self.actions.append((14, y, w - 14, end, lambda index=i: self._choose(index)))
                    y = end + 7
                url = candidates[self.choice].get("url")
                if url:
                    button(14, y, w / 2 - 4, "打开来源", app._open_selected_source)
                button(w / 2 + 4 if url else 14, y, w - 14, "采用此译名", app._use_selected_candidate)
                y += 54
        text(14, y, "外部参考", 13, T.MUTED)
        y += 22
        for i, (name, url) in enumerate(
            [
                ("Steam 商店", f"https://store.steampowered.com/app/{aid}/?l=schinese"),
                ("SteamDB", f"https://steamdb.info/app/{aid}/"),
                ("小黑盒", f"https://api.xiaoheihe.cn/game/get_game_detail_share/?steam_appid={aid}"),
                ("3DM", f"https://so.3dmgame.com/?keyword={quote(row.orig)}"),
            ]
        ):
            x = 14 + (i % 2) * (w / 2 - 10)
            button(x, y + (i // 2) * 41, x + w / 2 - 18, name + " ↗", lambda u=url: webbrowser.open(u))
        y += 90
        if app.workspace == "names":
            for err in rec.get("name_provider_errors") or []:
                y = block(y, str(err), 12, T.DIM)
        self.configure(scrollregion=(0, 0, w, y + 10))
