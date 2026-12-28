"""Scrollable library navigation with fixed workspace actions."""

import tkinter as tk
import tkinter.font as tkfont
from . import ui_theme as T, ui_art
from .ui_anim import Animator, lerp_color
from .ui_widgets import _round_rect, FloatingScrollbar
from .ui_components import AnimatedPopup

ICONS = {
    "categorized": "\ue8b7",
    "all": "\ue80a",
    "translated": "\ue73e",
    "missing": "\ue823",
    "pending_restore": "\ue81c",
    "original": "\ue777",
    "skipped": "\ue711",
    "applied": "\ue73a",
    "installed": "\ue896",
    "uncategorized": "\ue8b7",
    "names": "\ue8c1",
    "categories": "\ue8b7",
    "settings": "\ue713",
    "log": "\ue9f9",
    "tools": "\ue90f",
    "help": "\ue897",
    "refresh": "\ue72c",
    "search": "\ue721",
    "edit": "\ue70f",
    "close": "\ue711",
    "pane": "\ue8a6",
    "add": "\ue710",
    "save": "\ue74e",
    "restore": "\ue7a7",
    "up": "\ue74a",
    "down": "\ue74b",
}


class Action(tk.Canvas):
    def __init__(
        self,
        parent,
        text,
        command,
        *,
        icon="",
        width=None,
        primary=False,
        nav=False,
        menu=False,
        height=38,
    ):
        self.label, self.command, self.icon = text, command, icon
        self.primary, self.nav, self.menu = primary, nav, menu
        self.hover = self.active = self.disabled = self.focused = False
        font = tkfont.Font(family=T.FONT, size=-14)
        w = width or (font.measure(text) + 30 + 23 * bool(icon) + 18 * bool(menu))
        super().__init__(
            parent,
            width=w,
            height=height,
            highlightthickness=0,
            bd=0,
            bg=parent.cget("bg"),
            cursor="hand2",
            takefocus=True,
        )
        self._motion = Animator(self)
        self._painted = self._goal = None
        self.bind("<Configure>", self.draw)
        self.bind("<Enter>", lambda e: self._flag("hover", True))
        self.bind("<Leave>", lambda e: self._flag("hover", False))
        self.bind("<FocusIn>", lambda e: self._flag("focused", True))
        self.bind("<FocusOut>", lambda e: self._flag("focused", False))
        self.bind("<Button-1>", self.invoke)
        self.bind("<space>", self.invoke)
        self.bind("<Return>", self.invoke)

    def _flag(self, name, value):
        setattr(self, name, value)
        self._transition()

    def configure(self, cnf=None, **kw):
        if "state" in kw:
            self.disabled = kw.pop("state") == "disabled"
            kw.update(cursor="arrow" if self.disabled else "hand2", takefocus=not self.disabled)
        if "text" in kw:
            self.label = kw.pop("text")
        if kw or cnf:
            super().configure(cnf, **kw)
        self.draw()

    def invoke(self, event=None):
        if not self.disabled:
            if self._painted:
                fill = T.PRIMARY_PRESSED if self.primary else "#38345a"
                self._paint((fill, T.ACCENT, T.TEXT))
                self._transition(155, force=True)
            if self.menu:
                self._popup = AnimatedPopup(self.winfo_toplevel(), self, self.command(), width=212)
            else:
                self.command()
        return "break"

    def _palette(self):
        fill = T.SURFACE_3 if self.hover else T.SURFACE_2
        fg, border = T.TEXT, T.BORDER_2
        if self.nav:
            fill = T.SELECTION if self.active else T.SURFACE_2 if self.hover else self.cget("bg")
            fg = "#c4b9ff" if self.active else T.TEXT if self.hover else "#b3bbd4"
            border = fill
        if self.active and not self.nav:
            fill, border, fg = T.SELECTION, T.PRIMARY, "#d6cfff"
        if self.primary:
            fill = border = T.PRIMARY_HOVER if self.hover else T.PRIMARY
            fg = "#ffffff"
        if self.disabled:
            fill = border = T.SURFACE_2
            fg = T.DIM
        return fill, T.ACCENT if self.focused and not self.disabled else border, fg

    def _paint(self, colors):
        self._painted = colors
        fill, border, fg = colors
        self.itemconfigure("face", fill=fill, outline=border)
        self.itemconfigure("ink", fill=fg)
        self.itemconfigure("stroke", outline=fg)

    def _transition(self, ms=125, force=False):
        target = self._palette()
        if target == self._goal and not force:
            return
        self._goal = target
        start = self._painted
        if self.disabled or start is None or not self.winfo_ismapped():
            self._motion.cancel()
            self._paint(target)
            return

        def update(t):
            self._paint(tuple(lerp_color(a, b, t) for a, b in zip(start, target)))

        self._motion.animate(ms, update)

    def draw(self, event=None):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        fill, border, fg = self._painted or self._palette()
        _round_rect(self, 1, 1, w - 2, h - 2, 10, fill=fill, outline=border, tags="face")
        if self.icon == "pane":
            self.create_rectangle(w / 2 - 8, h / 2 - 6, w / 2 + 8, h / 2 + 6, outline=fg, tags="stroke")
            self.create_line(w / 2 + 2, h / 2 - 6, w / 2 + 2, h / 2 + 6, fill=fg, tags="ink")
        elif self.icon:
            self.create_text(
                23 if self.label else w / 2, h / 2, text=ICONS[self.icon], fill=fg, tags="ink", font=(T.ICON, -16)
            )
        if self.label:
            self.create_text(
                46 if self.nav else w / 2 + 11 * bool(self.icon) - 8 * self.menu,
                h / 2 - 1,
                text=self.label,
                anchor="w" if self.nav else "center",
                fill=fg, tags="ink",
                font=(T.FONT, -14, "bold" if self.primary or self.active else "normal"),
            )
        if self.menu:
            self.create_line(
                w - 23, h / 2 - 2, w - 19, h / 2 + 2, w - 15, h / 2 - 2, fill=fg, tags="ink", width=1.5
            )
        self._transition()


class Summary(tk.Canvas):
    def __init__(self, parent, command):
        super().__init__(parent, bg=T.BG, height=110, bd=0, highlightthickness=0)
        self.command = command
        self.step = 110
        self.values = []
        self._motion = Animator(self)
        self._previous = {}
        self.bind("<Configure>", self.draw)
        self.bind("<Button-1>", self._pick)
        self.bind("<Motion>", lambda e: self.configure(cursor="hand2" if self._hit(e) else ""))

    def _hit(self, event):
        i = int((event.x - 10) // self.step)
        if 0 <= i < len(self.values):
            return self.values[i][0]

    def _pick(self, event):
        key = self._hit(event)
        if key:
            self.command(key)

    def draw(self, event=None):
        self.delete("all")
        w, h = max(1, self.winfo_width()), max(1, self.winfo_height())
        self.step = int(max(110, min(192, w * 0.158)))
        if w < 100:
            return
        self.art = ui_art.panorama(w, h)
        if self.art:
            self.create_image(0, 0, image=self.art, anchor="nw")
        else:
            _round_rect(self, 0, 0, w - 1, h - 1, 14, fill="#232642", outline=T.BORDER)
        self._motion.cancel()
        updated = False
        for i, ((key, label, value), color) in enumerate(
            zip(self.values, ("#c0b6ff", T.SUCCESS, T.WARNING, "#89c7ff"))
        ):
            x = 28 + i * self.step
            if i:
                self.create_line(x - 20, 27, x - 20, h - 27, fill="#48476a")
            self.create_text(x, h / 2 - 21, text=ICONS[key], fill=color, font=(T.ICON, -15), anchor="w")
            self.create_text(
                x + 24, h / 2 - 22, text=label, fill="#c8cbe2", font=(T.FONT, -13), anchor="w"
            )
            changed = self._previous.get(key) != value
            updated |= changed
            self.create_text(
                x, h / 2 + 12, text=str(value), fill=T.TEXT, font=("Segoe UI", -31, "bold"), anchor="w",
                tags="changed" if changed else (),
            )
        self._previous = {key: value for key, _, value in self.values}
        if updated:
            # Show the real count on the first frame, without redrawing the panorama.
            self.itemconfigure("changed", fill=T.ACCENT)
            self._motion.animate(220, lambda t: self.itemconfigure(
                "changed", fill=lerp_color(T.ACCENT, T.TEXT, t)
            ))


class SidebarList(tk.Canvas):
    ROW = 35

    def __init__(self, parent, command):
        super().__init__(parent, bg=T.NAV, width=180, height=120, bd=0, highlightthickness=0)
        self.command = command
        self.rows = []
        self.selected = "all"
        self.hover = None
        self._over_motion = Animator(self)
        self._hover_item = None
        self._positions = {}
        self.font = tkfont.Font(family=T.FONT, size=-13)
        self.bind("<Configure>", self.draw)
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._over(None))
        self.bind("<MouseWheel>", self._scroll)
        self.scroll = FloatingScrollbar(self, command=self.yview)
        self.configure(yscrollcommand=self.scroll.set)
        self.configure(yscrollincrement=self.ROW)

    def set_rows(self, rows):
        self.rows = rows
        if self.selected and self.selected not in {row[0] for row in rows}:
            self.selected = "all"
        self.hover = None
        self.draw()

    def choose(self, key):
        self.selected = key
        self.draw()
        self.command(key)

    def _scroll(self, e):
        if len(self.rows) * self.ROW > self.winfo_height():
            self.yview_scroll(-2 if e.delta > 0 else 2, "units")

    def _at(self, e):
        i = int(self.canvasy(e.y) // self.ROW)
        if 0 <= i < len(self.rows):
            return self.rows[i][0]

    def _click(self, e):
        if key := self._at(e):
            self.choose(key)

    def _motion(self, e):
        self._over(self._at(e))

    def _over(self, value):
        if value == self.hover:
            return
        self.hover = value
        self.configure(cursor="hand2" if value else "")
        self._over_motion.cancel()
        if self._hover_item is not None:
            self.delete(self._hover_item)
            self._hover_item = None
        if value is not None and value != self.selected and value in self._positions:
            self._hover_item = _round_rect(
                self, *self._positions[value], 8, fill=T.NAV, outline=""
            )
            self.tag_lower(self._hover_item)
            self._over_motion.animate(100, lambda t: self.itemconfigure(
                self._hover_item, fill=lerp_color(T.NAV, T.SURFACE_2, t)
            ))

    def draw(self, e=None):
        self._over_motion.cancel()
        self._positions.clear()
        self._hover_item = None
        self.delete("all")
        w = self.winfo_width()
        self.ROW = min(35, max(29, self.winfo_height() // max(1, len(self.rows))))
        self.configure(yscrollincrement=self.ROW, scrollregion=(0, 0, 1, len(self.rows) * self.ROW))
        for i, (key, title, count) in enumerate(self.rows):
            y = (i + 0.5) * self.ROW
            if not key:
                self.create_text(
                    14, y + 2, text=title, anchor="w", fill=T.DIM, font=(T.FONT, -12, "bold")
                )
                continue
            active = key == self.selected
            color = T.TEXT if active else "#b2bad1"
            rect = (1, y - self.ROW / 2 + 1, w - 2, y + self.ROW / 2 - 1)
            self._positions[key] = rect
            if active:
                _round_rect(self, *rect, 8, fill="#25283e", outline="")
            elif key == self.hover:
                self._hover_item = _round_rect(self, *rect, 8, fill=T.SURFACE_2, outline="")
            if key in ICONS:
                self.create_text(
                    22, y, text=ICONS[key], fill=T.ACCENT if active else T.MUTED, font=(T.ICON, -14)
                )
            else:
                self.create_oval(
                    18,
                    y - 4,
                    26,
                    y + 4,
                    outline="",
                    fill=("#a696ff", "#4fd7c2", "#faad91", "#6cb5ff", "#ef8bca")[i % 5],
                )
            label = title
            while label and self.font.measure(label) > w - 88:
                label = label[:-1]
            self.create_text(
                42,
                y - 1,
                text=label + ("…" if label != title else ""),
                fill=color,
                font=self.font,
                anchor="w",
            )
            self.create_text(
                w - 14,
                y - 1,
                text=count,
                fill=T.ACCENT if active else T.MUTED,
                font=("Segoe UI", -13),
                anchor="e",
            )
