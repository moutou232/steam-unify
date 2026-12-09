"""Windows high-DPI helpers for the Tkinter UI.

Tkinter itself never declares DPI awareness, so on a scaled display Windows
renders the whole window into a small bitmap and stretches it to the panel
resolution - text looks soft and blurry.  This module fixes that in two steps:

1. tell Windows the process handles DPI on its own (before the first ``Tk()``),
2. expose ``px()`` so every hard-coded pixel in the layout can be expressed in
   96-dpi design units and still land on whole device pixels.

Fonts are declared in points and are scaled by Tk itself once ``tk scaling``
is set to ``dpi / 72`` (see :func:`apply_tk_scaling`).
"""

from __future__ import annotations

import ctypes
import sys

__all__ = ["init", "scale", "px", "dpi", "apply_tk_scaling"]

_scale = 1.0
_dpi = 96
_ready = False


def _query_dpi() -> int:
    """Return the effective DPI of the primary display (96 = 100%)."""
    if sys.platform != "win32":
        return 96
    user32 = ctypes.windll.user32
    try:  # Windows 10 1607+
        value = int(user32.GetDpiForSystem())
        if value > 0:
            return value
    except Exception:
        pass
    try:
        hdc = user32.GetDC(0)
        try:
            value = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
        finally:
            user32.ReleaseDC(0, hdc)
        if value > 0:
            return value
    except Exception:
        pass
    return 96


def init(force_scale: float | None = None) -> float:
    """Declare DPI awareness and cache the UI scale factor.

    Must run before the first ``tkinter.Tk()`` creation.  Safe to call twice.
    """
    global _scale, _dpi, _ready
    if _ready:
        return _scale
    _ready = True
    if sys.platform == "win32":
        # SYSTEM_AWARE is intentional: Tk cannot follow a WM_DPICHANGED
        # re-layout, so per-monitor awareness would leave the window at the
        # wrong size when dragged to a monitor with a different scale.
        declared = False
        try:  # 8.1+
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            declared = True
        except Exception:
            pass
        if not declared:
            try:  # Vista+
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    _dpi = _query_dpi()
    _scale = force_scale if force_scale else max(1.0, min(3.0, _dpi / 96.0))
    return _scale


def scale() -> float:
    """Current UI scale factor (1.0 at 100 %, 2.0 at 200 %)."""
    if not _ready:
        init()
    return _scale


def dpi() -> int:
    """Effective system DPI (96 / 120 / 144 / 192 ...)."""
    if not _ready:
        init()
    return _dpi


def px(value: float) -> int:
    """Convert a 96-dpi design pixel to a device pixel."""
    return int(round(value * scale()))


def apply_tk_scaling(root) -> None:
    """Make Tk treat point-sized fonts as real points on this display."""
    try:
        root.tk.call("tk", "scaling", (dpi() / 72.0))
    except Exception:
        pass
