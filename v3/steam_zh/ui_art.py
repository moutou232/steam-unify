"""Local artwork for the library. Never downloads, saves or mutates Steam media."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import math
import random

try:
    from PIL import Image, ImageDraw, ImageOps, ImageTk
except ImportError:
    Image = None


def _round(image, radius):
    mask = Image.new("L", image.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius, fill=255)
    image.putalpha(mask)
    return image


def brand_image():
    if Image is None:
        return None
    im = Image.new("RGBA", (160, 160))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((1, 1, 159, 159), 43, fill="#7866ff")
    d.polygon([(23, 93), (80, 122), (137, 93), (137, 108), (80, 138), (23, 108)], fill="#bdbbff")
    d.polygon([(23, 66), (80, 95), (137, 66), (137, 81), (80, 111), (23, 81)], fill="#e2dfff")
    d.polygon([(23, 54), (80, 24), (137, 54), (80, 83)], fill="white")
    d.polygon([(62, 54), (80, 44), (98, 54), (80, 63)], fill="#7866ff")
    return im


def brand(size=40):
    im = brand_image()
    if im is not None:
        return ImageTk.PhotoImage(im.resize((size, size), Image.Resampling.LANCZOS))


def panorama(width, height):
    if Image is not None:
        return ImageTk.PhotoImage(_panorama(width, height))


@lru_cache(maxsize=2)
def _panorama(width, height):
    """Draw a twilight ridgeline at the actual banner aspect ratio."""
    if Image is None:
        return None
    w, h = width * 2, height * 2
    im = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(im)
    rng = random.Random(45)
    for y in range(h):
        t = min(1, y / h * 1.3)
        color = tuple(int(a + (b - a) * t) for a, b in zip((50, 46, 136), (242, 139, 206)))
        d.line((0, y, w, y), fill=color)
    for _ in range(width // 6):
        x, y = rng.randrange(w), rng.randrange(h * 2 // 3)
        r = rng.choice([1, 1, 1, 2])
        d.ellipse((x - r, y - r, x + r, y + r), fill="#cbc7ff")
    x, y, r = int(w * 0.842), int(h * 0.406), int(h * 0.238)
    for i in range(12, 0, -1):
        rad = r + i * 5
        ImageDraw.Draw(im, "RGBA").ellipse(
            (x - rad, y - rad, x + rad, y + rad), fill=(255, 195, 224, 10)
        )
    d.ellipse((x - r, y - r, x + r, y + r), fill="#fff0dc")
    for i in range(3):
        sx, sy = int(w * (0.67 + i * 0.139)), int(h * (0.33 - i * 0.095))
        d.line((sx, sy, sx + 70, sy - 26), fill="#bbb2ff", width=2)
    for layer, color in enumerate(("#a579d1", "#7b61be", "#56489c", "#393575", "#212349", "#171b36")):
        level = h * (0.53 + layer * 0.099)
        ridge = []
        for x in range(0, w + 6, 5):
            v = (
                math.sin(x / 76 + layer * 3) * 0.48
                + math.sin(x / 37 + layer) * 0.18
                + math.sin(x / 11) * 0.05
                + 0.07 * rng.random()
            )
            y = level + h * (
                v * 0.17
                + 0.12 * math.cos((x / w - 0.838) * 36 + layer * 0.6)
                - 0.22 * max(0, (x / w - 0.88) / 0.12)
            )
            ridge.append((x, int(y)))
        d.polygon([(0, h)] + ridge + [(w, h)], fill=color)
        if layer >= 3:
            for x, y in ridge:
                size = int(rng.uniform(0.025, 0.060 + 0.07 * (layer - 3)) * h)
                for q in range(3):
                    a = int(size * (0.08 + 0.042 * q))
                    b = y - size + q * size // 4
                    d.polygon([(x - a, b + size * 0.56), (x, b), (x + a, b + size * 0.56)], fill=color)
    mask = Image.new("L", (w, 1))
    mask.putdata([int(255 * max(0, min(1, (x / w - 0.36) * 2.45)) ** 2) for x in range(w)])
    bg = Image.new("RGB", (w, h))
    b = ImageDraw.Draw(bg)
    for x in range(w):
        t = x / w
        b.line((x, 0, x, h), fill=(int(32 + t * 18), int(33 + t * 13), int(61 + t * 42)))
    bg.paste(im, (0, 0), mask.resize((w, h)))
    return _round(bg.resize((width, height), Image.Resampling.LANCZOS), 14)


@lru_cache(maxsize=450)
def _art_path(root: Path, appid: int):
    directory = root / str(appid)
    for name in (
        "header_schinese.jpg",
        "library_header_schinese.jpg",
        "header.jpg",
        "library_header.jpg",
        "library_hero_schinese.jpg",
        "library_hero.jpg",
        "library_600x900_schinese.jpg",
        "library_600x900.jpg",
        "capsule_231x87.jpg",
    ):
        for path in (directory / name, root / f"{appid}_{name}"):
            if path.is_file():
                return path
        nested = next(directory.glob("*/" + name), None)
        if nested:
            return nested
    return None


class Covers:
    """Bound Tk image references to a single root and the visible rows."""

    def __init__(self):
        self.folder = None
        self.get = lru_cache(maxsize=96)(self._get)

    def set_root(self, steam_root):
        folder = Path(steam_root) / "appcache" / "librarycache"
        if folder != self.folder:
            self.get.cache_clear()
            self.folder = folder

    def _get(self, appid, width, height):
        if not self.folder or Image is None:
            return None
        try:
            src = _art_path(self.folder, int(appid))
            if not src:
                return None
            with Image.open(src) as original:
                original.draft("RGB", (width, height))
                cover = ImageOps.fit(
                    original.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS
                )
            if "library_hero" in src.name:
                logo = self.folder / str(appid) / "logo_schinese.png"
                if not logo.is_file():
                    logo = logo.with_name("logo.png")
                if logo.is_file():
                    with Image.open(logo) as mark:
                        mark.thumbnail((int(width * 0.8), int(height * 0.76)))
                        overlay = mark.convert("RGBA")
                    cover.paste(
                        overlay, ((width - overlay.width) // 2, (height - overlay.height) // 2), overlay
                    )
            return ImageTk.PhotoImage(_round(cover, 6 if width < 100 else 11))
        except (OSError, ValueError, Image.DecompressionBombError):
            return None
