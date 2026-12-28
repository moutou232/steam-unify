"""Virtualized game list with local header art and aligned title columns."""

from __future__ import annotations

from . import ui_art, ui_theme as T
from .ui_anim import Animator, lerp, lerp_color
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from typing import Any, Callable

from . import ui_theme as _theme

BG = _theme.BG
PANEL = _theme.SURFACE
PANEL2 = _theme.SURFACE_2
HEADER = "#1e2131"
FG = _theme.TEXT
MUTED = _theme.MUTED
ACCENT = _theme.ACCENT
ZEBRA = "#151d27"
HOVER = "#20253a"
SELECTED = _theme.SELECTION
BORDER = _theme.BORDER
SUCCESS = _theme.SUCCESS
WARNING = _theme.WARNING
DANGER = _theme.DANGER
TROUGH = PANEL
THUMB = "#51587a"

CATEGORY_COLORS: dict[str, str] = {
    "视觉小说": "#9b6dff",
    "沙盒生存": "#d08b4f",
    "恐怖": "#d94126",
    "音乐节奏": "#e86fb3",
    "模拟经营": "#76b852",
    "肉鸽": "#f0a23a",
    "卡牌": "#c58b3a",
    "解谜": "#35c5c9",
    "平台跳跃": "#ff8fa3",
    "竞速": "#ef5b5b",
    "体育": "#6fcf97",
    "策略": "#5b9bd5",
    "射击": "#e67e22",
    "角色扮演": "#e2c044",
    "动作": "#e05a47",
    "冒险": "#48b3a2",
    "休闲": "#8fbf7f",
    "多人": "#8f9fd8",
    "独立": "#8fa6b8",
    "其他": "#7d8a96",
}

ROW_H = 60
HEADER_H = 38
PILL_H = 24


def columns_for(profile, width):
    """Allocate the available width before resorting to horizontal scroll."""
    width = max(488, width)
    area = width - 44 - 94
    source = min(118, width - 620) if profile == "names" and width >= 720 else 0
    game = max(200, int((area - source) * 0.56))
    cols = [
        ("check", "", 44, "center"),
        ("game", "游戏名称" if profile == "categories" else "游戏 / 原名", game, "w"),
    ]
    if profile == "categories":
        cols.append(("categories", "Steam 收藏集", area - game, "w"))
    else:
        cols.append(("zh", "中文译名", area - game - source, "w"))
        if source:
            cols.append(("source", "翻译来源", source, "w"))
    return cols + [("status", "名称状态" if profile == "categories" else "翻译状态", 94, "w")]


def _round_rect(
    canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs: Any
) -> int:
    points = [
        x1 + r,
        y1,
        x2 - r,
        y1,
        x2,
        y1,
        x2,
        y1 + r,
        x2,
        y2 - r,
        x2,
        y2,
        x2 - r,
        y2,
        x1 + r,
        y2,
        x1,
        y2,
        x1,
        y2 - r,
        x1,
        y1 + r,
        x1,
        y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=10, **kwargs)


@dataclass
class TableRow:
    appid: int
    zh: str
    orig: str
    categories: list[str]
    source: str
    status: str
    installed: bool
    raw: Any = None
    local_name: bool = False


class _AutoHideBar(tk.Canvas):
    _hide_after: str | None = None

    def _cancel_hide(self):
        if self._hide_after is not None:
            self.after_cancel(self._hide_after)
            self._hide_after = None

    def _schedule_hide(self):
        self._cancel_hide()
        self._hide_after = self.after(1200, self._hide)

    def _hide(self):
        self._hide_after = None
        self.place_forget()

    def destroy(self):
        self._cancel_hide()
        super().destroy()


class FloatingScrollbar(_AutoHideBar):
    """A slim rounded scrollbar that fades in while scrolling."""

    def __init__(self, parent, command, width: int = 9):
        super().__init__(parent, width=width, bg=BG, highlightthickness=0, bd=0)
        self.command = command
        self._first = 0.0
        self._last = 1.0
        self._drag_y: float | None = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._show())
        self.bind("<Leave>", lambda _e: self._schedule_hide())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def set(self, first, last):
        try:
            self._first, self._last = float(first), float(last)
        except (TypeError, ValueError):
            return
        if self._last - self._first >= 0.9999:
            self.place_forget()
            return
        self._show()
        self._schedule_hide()
        self._draw()

    def _show(self):
        self._cancel_hide()
        self.place(relx=1.0, x=-10, y=2, rely=0, relheight=1.0)
        self.tk.call("raise", self._w)

    def _geometry(self):
        h = max(1, self.winfo_height())
        span = max(0.0, self._last - self._first)
        thumb_h = max(24, int(h * span)) if span < 1 else h
        top = int(h * self._first)
        return top, min(h, top + thumb_h)

    def _draw(self):
        self.delete("all")
        top, bottom = self._geometry()
        self.create_rectangle(2, 0, 7, self.winfo_height(), fill=TROUGH, outline="")
        self._round(1, top + 2, 8, bottom - 2, 3, THUMB, "")

    def _round(self, x1, y1, x2, y2, r, fill, outline):
        _round_rect(self, x1, y1, x2, y2, r, fill=fill, outline=outline)

    def _press(self, event):
        top, bottom = self._geometry()
        if top <= event.y <= bottom:
            self._drag_y = event.y - top
        else:
            self.command("moveto", max(0.0, min(1.0, event.y / max(1, self.winfo_height()))))
        self._draw()

    def _move(self, event):
        if self._drag_y is None:
            return
        h = max(1, self.winfo_height())
        start = max(0.0, min(1.0, (event.y - self._drag_y) / h))
        self.command("moveto", start)
        self._draw()

    def _release(self, _event):
        self._drag_y = None
        self._draw()


class FloatingHScrollbar(_AutoHideBar):
    """Slim rounded horizontal scrollbar with auto-hide."""

    def __init__(self, parent, command):
        super().__init__(parent, height=7, bg=BG, highlightthickness=0, bd=0)
        self.command = command
        self._first = 0.0
        self._last = 1.0
        self._drag_x: float | None = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._show())
        self.bind("<Leave>", lambda _e: self._schedule_hide())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def set(self, first, last):
        try:
            self._first, self._last = float(first), float(last)
        except (TypeError, ValueError):
            return
        if self._last - self._first >= 0.9999:
            self.place_forget()
            return
        self._show()
        self._schedule_hide()
        self._draw()

    def _show(self):
        self._cancel_hide()
        self.place(relx=0, rely=1.0, y=-9, relwidth=1.0)
        self.tk.call("raise", self._w)

    def _geometry(self):
        w = max(1, self.winfo_width())
        span = max(0.0, self._last - self._first)
        thumb = max(24, int(w * span)) if span < 1 else w
        left = int(w * self._first)
        return left, min(w, left + thumb)

    def _draw(self):
        self.delete("all")
        left, right = self._geometry()
        self.create_rectangle(0, 2, self.winfo_width(), 5, fill=TROUGH, outline="")
        _round_rect(self, left + 2, 1, right - 2, 6, 3, fill=THUMB, outline="")

    def _press(self, event):
        left, right = self._geometry()
        if left <= event.x <= right:
            self._drag_x = event.x - left
        else:
            self.command("moveto", max(0.0, min(1.0, event.x / max(1, self.winfo_width()))))
        self._draw()

    def _move(self, event):
        if self._drag_x is None:
            return
        w = max(1, self.winfo_width())
        self.command("moveto", max(0.0, min(1.0, (event.x - self._drag_x) / w)))
        self._draw()

    def _release(self, _event):
        self._drag_x = None
        self._draw()


class TagTable(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_selection: Callable[[set[int]], None] | None = None,
        on_check: Callable[[set[int]], None] | None = None,
        on_double: Callable[[int, str], None] | None = None,
        on_context: Callable[[tk.Event, int], None] | None = None,
        on_sort: Callable[[str], None] | None = None,
    ):
        super().__init__(parent, bg=BG, highlightthickness=0, bd=0)
        self.on_selection = on_selection
        self.on_check = on_check
        self.on_double = on_double
        self.on_context = on_context
        self.on_sort = on_sort
        self.rows: list[TableRow] = []
        self.selected: set[int] = set()
        self.checked: set[int] = set()
        self.hover_appid: int | None = None
        self._hover_y: int | None = None
        self._wheel = Animator(self)
        self._wheel_target = None
        self._hover_motion = Animator(self)
        self._backgrounds: dict[int, int] = {}
        self._fading_row = None
        self.sort_key = ""
        self.sort_desc = True
        self._scroll_render: str | None = None
        self._last_selected: int | None = None
        self.profile = "names"
        self.covers = ui_art.Covers()
        self.body_font = tkfont.Font(family=T.FONT, size=-14)
        self.small_font = tkfont.Font(family=T.FONT, size=-12)
        self.header_font = tkfont.Font(family=T.FONT, size=-13)
        self.columns = []
        self.total_width = total_w = 488
        self.x_offsets = {}

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.header = tk.Canvas(self, height=HEADER_H, bg=HEADER, highlightthickness=0, bd=0)
        self.header.grid(row=0, column=0, sticky="ew")
        self.header.configure(scrollregion=(0, 0, total_w, HEADER_H))

        wrap = tk.Frame(self, bg=BG)
        wrap.grid(row=1, column=0, sticky="nsew")
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(
            wrap,
            bg=PANEL,
            highlightthickness=0,
            bd=0,
            yscrollincrement=ROW_H // 2,
            takefocus=True,
        )
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb = FloatingScrollbar(wrap, command=self._yview)
        self.hsb = FloatingHScrollbar(wrap, command=self._xview)
        self.canvas.configure(yscrollcommand=self._on_yscroll)
        self.canvas.configure(xscrollcommand=self._body_xscroll)
        self.header.configure(xscrollcommand=self._header_xscroll)

        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Control-Button-1>", self._on_ctrl_click)
        self.canvas.bind("<Shift-Button-1>", self._on_shift_click)
        self.canvas.bind("<Double-1>", self._on_double)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-3>", self._on_right)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Up>", lambda _e: self._key_move(-1))
        self.canvas.bind("<Down>", lambda _e: self._key_move(1))
        self.canvas.bind("<Home>", lambda _e: self._key_home())
        self.canvas.bind("<End>", lambda _e: self._key_end())
        self.canvas.bind("<space>", lambda _e: self._toggle_current())
        self.canvas.bind("<Control-a>", lambda _e: self.select_all_checked())
        self.canvas.bind("<Button-1>", lambda _e: self.canvas.focus_set(), add="+")
        self.canvas.bind("<Configure>", lambda _e: self._schedule_render())
        self.header.bind("<Button-1>", self._on_header_click)
        self.header.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Control-a>", lambda _e: self.select_all_checked())

    # ---------------------------------------------------------------- data
    def set_profile(self, profile: str) -> None:
        if self.profile != profile:
            self.profile = profile
            self.render()

    def _layout_columns(self):
        columns = columns_for(self.profile, self.canvas.winfo_width())
        if self.columns == columns:
            return
        self.columns = columns
        self.x_offsets = {}
        x = 0
        for key, _, width, _anchor in columns:
            self.x_offsets[key] = (x, x + width)
            x += width
        self.total_width = x
        self.header.configure(scrollregion=(0, 0, x, HEADER_H))
        self.canvas.configure(scrollregion=(0, 0, x, max(ROW_H, len(self.rows) * ROW_H)))

    def set_rows(self, rows: list[TableRow]) -> None:
        self._stop_wheel()
        self.rows = rows
        visible = {r.appid for r in rows}
        self.checked &= visible
        self.selected &= visible
        self.hover_appid = None
        self.canvas.configure(scrollregion=(0, 0, self.total_width, max(ROW_H, ROW_H * len(rows))))
        self.render()
        self._notify()

    def set_checked(self, ids: set[int]) -> None:
        self.checked = set(ids) & {r.appid for r in self.rows}
        self.render()
        self._notify()

    def selected_ids(self) -> set[int]:
        return set(self.selected)

    def checked_ids(self) -> set[int]:
        return set(self.checked)

    def active_ids(self) -> set[int]:
        return set(self.checked or self.selected)

    def select_all_checked(self) -> None:
        visible = {r.appid for r in self.rows}
        if visible and visible <= self.checked:
            self.checked -= visible
        else:
            self.checked |= visible
        self.render()
        self._notify()

    def clear_checked(self) -> None:
        self.checked.clear()
        self.render()
        self._notify()

    def scroll_to_top(self) -> None:
        self._stop_wheel()
        self.canvas.yview_moveto(0)

    # -------------------------------------------------------------- drawing
    def _fit(self, text: str, width: float, font: tkfont.Font) -> str:
        text = str(text or "")
        if font.measure(text) <= width:
            return text
        ell = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid] + ell) <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + ell if lo else ""

    def _pill(self, x: float, y: float, category: str, max_right: float) -> float:
        color = lerp_color(CATEGORY_COLORS.get(category, ACCENT), "#ffffff", 0.30)
        text = self._fit(category, max(30, max_right - x - 18), self.small_font)
        width = self.small_font.measure(text) + 16
        if x + width > max_right:
            return x
        _round_rect(
            self.canvas, x, y, x + width, y + PILL_H, 8, fill=lerp_color(PANEL, color, 0.14), outline=""
        )
        self.canvas.create_text(
            x + width / 2,
            y + PILL_H / 2,
            text=text,
            fill=color,
            font=self.small_font,
            anchor="center",
        )
        return x + width + 5

    def _checkbox(self, c, y, active, partial=False):
        _round_rect(
            c,
            14,
            y - 7,
            28,
            y + 7,
            4,
            fill=T.PRIMARY if active or partial else "",
            outline=T.PRIMARY if active or partial else "#606781",
        )
        if active:
            c.create_line(17, y, 20, y + 3, 25, y - 3, width=2, fill="white")
        elif partial:
            c.create_line(17, y, 25, y, width=2, fill="white")

    def render(self) -> None:
        self._hover_motion.cancel()
        self._fading_row = None
        self._backgrounds.clear()
        c = self.canvas
        c.delete("all")
        self._layout_columns()
        self._draw_header()
        width = self.total_width
        height = max(1, c.winfo_height())
        top = c.canvasy(0)
        # Scrolling moves the rows under a stationary pointer without a Motion event.
        if self._hover_y is not None:
            idx = self._row_at(c.canvasy(self._hover_y)) if 0 <= self._hover_y < height else None
            self.hover_appid = self.rows[idx].appid if idx is not None else None
        if not self.rows:
            c.create_text(width / 2, height / 2 - 22, text="\ue721", fill=T.DIM, font=(T.ICON, -26))
            c.create_text(
                width / 2, height / 2 + 16, text="没有符合条件的游戏", fill=MUTED, font=self.body_font
            )
            return
        self.images = []
        for idx in range(
            max(0, int(top // ROW_H) - 1), min(len(self.rows), int((top + height) // ROW_H) + 2)
        ):
            row = self.rows[idx]
            y = idx * ROW_H
            mid = y + ROW_H / 2
            selected = row.appid in self.selected
            checked = row.appid in self.checked
            bg = SELECTED if selected else HOVER if row.appid == self.hover_appid or checked else PANEL
            self._backgrounds[row.appid] = c.create_rectangle(
                0, y, width, y + ROW_H, fill=bg, outline=""
            )
            if selected:
                _round_rect(c, 0, y + 9, 3, y + ROW_H - 9, 2, fill=ACCENT, outline="")
            self._checkbox(c, mid, checked)
            x, end = self.x_offsets["game"]
            cover = self.covers.get(row.appid, 74, 36)
            if cover:
                self.images.append(cover)
                c.create_image(x + 4, mid, image=cover, anchor="w")
            else:
                _round_rect(c, x + 4, mid - 18, x + 78, mid + 18, 6, fill="#2c3050", outline="")
                c.create_text(x + 41, mid, text="\ue7fc", fill=ACCENT, font=(T.ICON, -19))
            x += 90
            original = (
                (row.zh if self.profile == "categories" else "")
                or row.orig
                or getattr(row.raw, "name", "")
            )
            c.create_text(
                x,
                mid - 10,
                text=self._fit(original, end - x - 10, self.body_font),
                fill=FG,
                font=self.body_font,
                anchor="w",
            )
            sub = f"ID  {row.appid}"
            if row.local_name and self.profile == "names":
                sub = f"库名  ·  {row.appid}"
            if row.installed:
                c.create_oval(x, mid + 7, x + 6, mid + 13, fill=SUCCESS, outline="")
                x += 12
            c.create_text(
                x,
                mid + 10,
                text=self._fit(sub, end - x - 5, self.small_font),
                fill=T.DIM,
                font=self.small_font,
                anchor="w",
            )
            if "zh" in self.x_offsets:
                x, end = self.x_offsets["zh"]
                title = row.zh or "—"
                c.create_text(
                    x + 8,
                    mid - 10 if row.zh and "source" not in self.x_offsets else mid,
                    text=self._fit(title, end - x - 18, self.body_font),
                    fill=FG if row.zh else T.DIM,
                    anchor="w",
                    font=self.body_font,
                )
                if row.zh and "source" not in self.x_offsets:
                    c.create_text(
                        x + 8,
                        mid + 10,
                        text=self._fit(row.source, end - x - 18, self.small_font),
                        fill=MUTED,
                        anchor="w",
                        font=self.small_font,
                    )
            if "source" in self.x_offsets:
                x, end = self.x_offsets["source"]
                label = row.source if row.zh else "—"
                c.create_text(
                    x + 8,
                    mid,
                    text=self._fit(label, end - x - 14, self.small_font),
                    fill=MUTED,
                    anchor="w",
                    font=self.small_font,
                )
            if "categories" in self.x_offsets:
                x, end = self.x_offsets["categories"]
                px = x + 8
                if not row.categories:
                    c.create_text(px, mid, text="未分类", fill=T.DIM, anchor="w", font=self.small_font)
                for category in row.categories:
                    if end - px < 47:
                        break
                    px = self._pill(px, mid - PILL_H / 2, category, end - 5)
            x, end = self.x_offsets["status"]
            color = self._status_color(row.status)
            _round_rect(
                c, x + 6, mid - 12, x + 80, mid + 12, 12, fill=lerp_color(bg, color, 0.115), outline=""
            )
            c.create_oval(x + 16, mid - 3, x + 22, mid + 3, fill=color, outline="")
            c.create_text(
                x + 29, mid - 1, text=row.status, fill=color, font=self.small_font, anchor="w"
            )
            c.create_line(8, y + ROW_H - 1, width - 8, y + ROW_H - 1, fill="#262a3c")

    def _draw_header(self):
        h = self.header
        h.delete("all")
        self._checkbox(
            h, HEADER_H / 2, bool(self.rows) and len(self.rows) == len(self.checked), bool(self.checked)
        )
        for key, title, width, anchor in self.columns:
            if key == "check":
                continue
            x1, x2 = self.x_offsets[key]
            arrow = ("  ↓" if self.sort_desc else "  ↑") if self.sort_key == key else ""
            h.create_text(
                x1 + 8,
                HEADER_H / 2 - 1,
                text=title + arrow,
                anchor="w",
                fill=ACCENT if arrow else MUTED,
                font=self.header_font,
            )
        h.create_line(0, HEADER_H - 1, self.total_width, HEADER_H - 1, fill=BORDER)

    @staticmethod
    def _status_color(status: str) -> str:
        if status in ("已应用", "已复原"):
            return SUCCESS
        if status in ("可应用",):
            return ACCENT
        if status in ("待翻译", "待复原"):
            return WARNING
        return MUTED

    # -------------------------------------------------------------- events
    def _content_pos(self, event: tk.Event) -> tuple[float, float]:
        return self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)

    def _row_at(self, y: float) -> int | None:
        if y < 0:
            return None
        idx = int(y // ROW_H)
        return idx if 0 <= idx < len(self.rows) else None

    def _col_at(self, x: float) -> str:
        for key, (x1, x2) in self.x_offsets.items():
            if x1 <= x < x2:
                return key
        return ""

    def _notify(self) -> None:
        if self.on_selection:
            self.on_selection(set(self.selected))
        if self.on_check:
            self.on_check(set(self.checked))

    def _toggle_checked(self, idx: int) -> None:
        appid = self.rows[idx].appid
        if appid in self.checked:
            self.checked.remove(appid)
        else:
            self.checked.add(appid)
        self._notify()
        self.render()

    def _key_move(self, delta: int) -> None:
        if not self.rows:
            return
        ids = [r.appid for r in self.rows]
        current = next(iter(self.selected), None)
        idx = ids.index(current) if current in ids else (-1 if delta > 0 else len(ids))
        idx = max(0, min(len(ids) - 1, idx + delta))
        self.selected = {ids[idx]}
        self._last_selected = ids[idx]
        self._notify()
        self.render()
        self._scroll_to(ids[idx])

    def _key_home(self) -> None:
        self._stop_wheel()
        if self.rows:
            self._last_selected = self.rows[0].appid
            self.selected = {self._last_selected}
            self._notify()
            self.render()
            self.canvas.yview_moveto(0)

    def _key_end(self) -> None:
        self._stop_wheel()
        if self.rows:
            self._last_selected = self.rows[-1].appid
            self.selected = {self._last_selected}
            self._notify()
            self.render()
            self.canvas.yview_moveto(1.0)

    def _toggle_current(self) -> None:
        appid = next(iter(self.selected), None)
        if appid is not None:
            if appid in self.checked:
                self.checked.remove(appid)
            else:
                self.checked.add(appid)
            self._notify()
            self.render()

    def _scroll_to(self, appid: int) -> None:
        self._stop_wheel()
        for idx, row in enumerate(self.rows):
            if row.appid == appid:
                total = max(1, ROW_H * len(self.rows))
                top = self.canvas.canvasy(0)
                height = self.canvas.winfo_height()
                if idx * ROW_H < top:
                    self.canvas.yview_moveto(idx * ROW_H / total)
                elif (idx + 1) * ROW_H > top + height:
                    self.canvas.yview_moveto(((idx + 1) * ROW_H - height) / total)
                return

    def _on_click(self, event: tk.Event) -> None:
        x, y = self._content_pos(event)
        idx = self._row_at(y)
        if idx is None:
            self.selected.clear()
            self._notify()
            self.render()
            return
        row = self.rows[idx]
        if self._col_at(x) == "check":
            self._toggle_checked(idx)
            return
        self.selected = {row.appid}
        self._last_selected = row.appid
        self._notify()
        self.render()

    def _on_ctrl_click(self, event: tk.Event) -> None:
        x, y = self._content_pos(event)
        idx = self._row_at(y)
        if idx is None:
            return
        row = self.rows[idx]
        if self._col_at(x) == "check":
            self._toggle_checked(idx)
            return
        if row.appid in self.selected:
            self.selected.remove(row.appid)
        else:
            self.selected.add(row.appid)
        self._last_selected = row.appid
        self._notify()
        self.render()

    def _on_shift_click(self, event: tk.Event) -> None:
        if self._last_selected is None:
            self._on_click(event)
            return
        x, y = self._content_pos(event)
        idx = self._row_at(y)
        if idx is None:
            return
        ids = [r.appid for r in self.rows]
        try:
            a = ids.index(self._last_selected)
        except ValueError:
            a = idx
        lo, hi = sorted((a, idx))
        self.selected.update(ids[lo : hi + 1])
        self._notify()
        self.render()

    def _on_double(self, event: tk.Event) -> None:
        x, y = self._content_pos(event)
        idx = self._row_at(y)
        if idx is None:
            return
        row = self.rows[idx]
        col = self._col_at(x)
        if col in ("game", "zh", "categories"):
            if self.on_double:
                self.on_double(row.appid, col)

    def _on_motion(self, event: tk.Event) -> None:
        self._hover_y = event.y
        _x, y = self._content_pos(event)
        idx = self._row_at(y)
        appid = self.rows[idx].appid if idx is not None else None
        self._hover_row(appid)

    def _on_leave(self, _event: tk.Event) -> None:
        self._hover_y = None
        self._hover_row(None)

    def _hover_row(self, appid):
        if appid == self.hover_appid:
            return
        old, self.hover_appid = self.hover_appid, appid
        self._hover_motion.cancel()
        # Limit pointer traffic to the two row fills, even on rapid reversals.
        c = self.canvas
        if self._fading_row is not None and self._fading_row != appid:
            c.itemconfigure(self._backgrounds[self._fading_row], fill=PANEL)
        self._fading_row = None
        transitions = []
        for key, target in ((old, PANEL), (appid, HOVER)):
            if key not in self._backgrounds or key in self.selected or key in self.checked:
                continue
            item = self._backgrounds[key]
            transitions.append((item, c.itemcget(item, "fill"), target))
            if key == old:
                self._fading_row = key

        def paint(t):
            for item, start, end in transitions:
                c.itemconfigure(item, fill=lerp_color(start, end, t))
            if t == 1:
                self._fading_row = None

        if transitions:
            self._hover_motion.animate(115, paint)

    def _on_right(self, event: tk.Event) -> None:
        x, y = self._content_pos(event)
        idx = self._row_at(y)
        if idx is None or not self.on_context:
            return
        row = self.rows[idx]
        if row.appid not in self.selected:
            self.selected = {row.appid}
            self._notify()
            self.render()
        self.on_context(event, row.appid)

    def _on_header_click(self, event: tk.Event) -> None:
        x = self.header.canvasx(event.x)
        if x < 44:
            self.select_all_checked()
            return
        col = self._col_at(x)
        if col and col != "check" and self.on_sort:
            if self.sort_key == col:
                self.sort_desc = not self.sort_desc
            else:
                self.sort_key = col
                self.sort_desc = True
            self.on_sort(col)

    def _stop_wheel(self):
        self._wheel.cancel()
        self._wheel_target = None

    def _on_wheel(self, event: tk.Event) -> None:
        if event.widget is self.canvas:
            self._hover_y = event.y
        horizontal = bool(event.state & 0x0001)
        view = self.canvas.xview if horizontal else self.canvas.yview
        move = self.canvas.xview_moveto if horizontal else self.canvas.yview_moveto
        span = self.total_width if horizontal else ROW_H * len(self.rows)
        start, end = view()
        origin = start
        if self._wheel_target and self._wheel_target[0] == horizontal:
            origin = self._wheel_target[1]
        step = (60 if horizontal else ROW_H) / max(1, span)
        target = max(0.0, min(1 - (end - start), origin + (-step if event.delta > 0 else step)))
        self._stop_wheel()
        if start == target:
            return
        self._wheel_target = (horizontal, target)

        def finish():
            self._wheel_target = None

        self._wheel.animate(95, lambda t: move(lerp(start, target, t)), finish, spatial=True)

    def _on_yscroll(self, first: str, last: str) -> None:
        self.vsb.set(first, last)
        self._schedule_render()

    def destroy(self):
        if self._scroll_render is not None:
            self.after_cancel(self._scroll_render)
            self._scroll_render = None
        super().destroy()

    def _schedule_render(self) -> None:
        if self._scroll_render is None:
            self._scroll_render = self.after(20, self._do_scroll_render)

    def _do_scroll_render(self) -> None:
        self._scroll_render = None
        self.render()

    def _yview(self, *args: Any) -> None:
        self._stop_wheel()
        self.canvas.yview(*args)

    def _xview(self, *args: Any) -> None:
        self._stop_wheel()
        self.canvas.xview(*args)

    def _body_xscroll(self, first: str, last: str) -> None:
        if self.hsb is not None:
            self.hsb.set(first, last)
        self.header.xview_moveto(first)

    def _header_xscroll(self, first: str, last: str) -> None:
        if self.hsb is not None:
            self.hsb.set(first, last)
