"""Lazy offline metadata fallback for presets only. No library entries are added."""

from __future__ import annotations

import json
import zipfile
import zlib
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from . import paths


class Catalog:
    def __init__(self, path: Path):
        self.count = 0
        self.version = 0
        self.archive = None
        try:
            self.archive = zipfile.ZipFile(path)
            info = json.loads(self.archive.read("index.json"))
            if info["schema"] == 1:
                self.version = int(info["version"])
                self.count = int(info["count"])
        except (KeyError, TypeError, ValueError, OSError, zlib.error, zipfile.BadZipFile):
            self.close()

    def close(self):
        if self.archive:
            self.archive.close()
        self.archive = None
        self.count = 0

    @lru_cache(maxsize=256)
    def _block(self, number):
        try:
            return json.loads(self.archive.read(str(number)))
        except (KeyError, ValueError, OSError, zlib.error, zipfile.BadZipFile):
            return {}

    def lookup(self, appid):
        row = self._block(appid // 2000).get(str(appid)) if self.count else None
        if not row:
            return {}, "", ""
        genres, tags, features, developers, publishers, year, lang, topic, series = row
        result = dict(
            genres=genres,
            tags=tags,
            features=set(features),
            developers=developers,
            publishers=publishers,
        )
        if year:
            result["release_time"] = int(datetime(year, 7, 1, tzinfo=timezone.utc).timestamp())
        if lang:
            langs = {}
            for i, key in enumerate(("schinese", "tchinese")):
                if lang & (10 << i):
                    langs[key] = {"supported"}
                    if lang & (8 << i):
                        langs[key].add("full_audio")
            # Preserve the distinction between no language record and no
            # Chinese entry without claiming support for another language.
            result["languages"] = langs or {"other": {"supported"}}
        return result, topic, series


@lru_cache(maxsize=1)
def bundled():
    return Catalog(paths.resource_data_dir() / "catalog.zip")
