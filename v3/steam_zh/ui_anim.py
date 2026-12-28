"""Single-clock animation primitives for Tkinter."""

from __future__ import annotations

import sys
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Callable


MOTION_MODE = "full"


def set_motion_mode(mode: str) -> None:
    global MOTION_MODE
    MOTION_MODE = mode if mode in ("full", "reduced", "off") else "full"


def duration(ms: int, *, spatial: bool = False) -> int:
    if MOTION_MODE == "off" or (spatial and MOTION_MODE == "reduced"):
        return 0
    if MOTION_MODE == "reduced":
        return min(90, max(0, int(ms)))
    return max(0, int(ms))


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


def ease_out_cubic(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_out(t: float) -> float:
    t = clamp(t)
    return t * t * (3 - 2 * t)


def ease_out_quint(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 5


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * clamp(t)


def lerp_color(a: str, b: str, t: float) -> str:
    def rgb(value: str):
        value = value.lstrip("#")
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))

    ar, ag, ab = rgb(a)
    br, bg, bb = rgb(b)
    t = clamp(t)
    return "#%02x%02x%02x" % (
        round(ar + (br - ar) * t),
        round(ag + (bg - ag) * t),
        round(ab + (bb - ab) * t),
    )


@dataclass
class _Tween:
    duration: float
    delay: float
    update: Callable[[float], None]
    done: Callable[[], None] | None
    started: float
    spatial: bool
    cancelled: bool = False


class MotionClock:
    """One pending Tk callback per application, only while work is active."""

    def __init__(self, root: tk.Misc):
        self.root = root
        self._tweens: list[_Tween] = []
        self._tick_id: str | None = None
        self._running = False
        self._stopped = False

    @classmethod
    def shared(cls, widget: tk.Misc) -> MotionClock:
        root = widget._root()
        clock = getattr(root, "_motion_clock", None)
        if clock is None:
            clock = root._motion_clock = cls(root)
            root.bind("<Destroy>", lambda e: clock.stop() if e.widget is root else None, add="+")
        return clock

    def animate(self, ms: int, update: Callable[[float], None],
                done: Callable[[], None] | None = None, delay: int = 0,
                *, spatial: bool = False) -> _Tween | None:
        if self._stopped:
            return None
        seconds = duration(ms, spatial=spatial) / 1000
        if not seconds:
            update(1.0)
            if done:
                done()
            return None
        tween = _Tween(seconds, duration(delay) / 1000, update, done, time.perf_counter(), spatial)
        self._tweens.append(tween)
        self._ensure_tick()
        return tween

    def cancel(self, tween: _Tween | None) -> None:
        if tween:
            tween.cancelled = True

    def stop(self) -> None:
        self._stopped = True
        self._tweens.clear()
        if self._tick_id is not None:
            self.root.after_cancel(self._tick_id)
            self._tick_id = None

    def _ensure_tick(self) -> None:
        if self._tweens and not self._running and self._tick_id is None and not self._stopped:
            self._tick_id = self.root.after(16, self._tick)

    def _tick(self) -> None:
        self._tick_id = None
        self._running = True
        now = time.perf_counter()
        running, self._tweens = self._tweens, []
        try:
            for tween in running:
                if tween.cancelled or self._stopped:
                    continue
                elapsed = now - tween.started - tween.delay
                length = tween.duration
                if MOTION_MODE != "full":
                    length = 0 if MOTION_MODE == "off" or tween.spatial else min(length, 0.09)
                if length and elapsed < 0:
                    self._tweens.append(tween)
                    continue
                t = min(1.0, elapsed / length) if length else 1.0
                try:
                    tween.update(ease_out_cubic(t))
                    if tween.cancelled or self._stopped:
                        continue
                    if t < 1.0:
                        self._tweens.append(tween)
                    elif tween.done:
                        tween.done()
                except Exception:
                    self.root.report_callback_exception(*sys.exc_info())
        finally:
            self._running = False
            self._ensure_tick()


class Animator:
    """A replaceable transition tied to the lifetime of a Tk widget."""

    def __init__(self, root: tk.Misc):
        self.clock = MotionClock.shared(root)
        self._current: _Tween | None = None
        root.bind("<Destroy>", lambda e: self.cancel() if e.widget is root else None, add="+")

    @property
    def active(self) -> bool:
        return self._current is not None

    def cancel(self) -> None:
        self.clock.cancel(self._current)
        self._current = None

    def animate(self, duration: int, update: Callable[[float], None],
                done: Callable[[], None] | None = None, *, spatial: bool = False) -> None:
        self.cancel()

        def finish():
            self._current = None
            if done:
                done()

        # A synchronous completion can itself start a new animation.
        tween = self.clock.animate(duration, update, finish, spatial=spatial)
        if tween is not None:
            self._current = tween
