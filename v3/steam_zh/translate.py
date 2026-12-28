"""Translate game names to Simplified Chinese using several fallback sources."""

from __future__ import annotations

import gzip
import zlib
import html
import json
import re
import ssl
from functools import lru_cache
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .metadata import GameInfo
from . import paths
from .state import State, now_ts, stage_name

USER_AGENT = (
    "SteamZhName/1.0 (+https://github.com/local; game library name translator)"
)
JAPANESE_FORMS = re.compile(r"[\u3040-\u30ff\uac00-\ud7af\uff61-\uff9f焼獣霊戦録覚発撃悪剣図楽弾広鉄対桜仮絵黒竜売総雑駅険伝読続薬関実満仏団応]")
CJK_RE = re.compile(r"[\u3400-\u9fff]")


@dataclass
class Translation:
    name: str
    source: str
    detail: str = ""


def _read_names(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in data.items():
        if isinstance(v, str) and v.strip():
            out[str(k)] = v.strip()
    return out


# Large release data is read-only. Keep it out of the editable user file
# so old snapshots cannot shadow corrections shipped by a later version.
SOURCES = {
    "store": "Steam 商店",
    "client": "Steam 本地化",
    "description": "商店简介",
    "wiki": "维基数据",
    "catalog": "原版标题",
    "reviewed": "常用译名",
}


@lru_cache(maxsize=2)
def _expanded(base: Path) -> tuple[dict[str, str], dict[str, str]]:
    try:
        with gzip.open(base / "offline_names.json.gz", "rt", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, EOFError, ValueError, zlib.error):
        return {}, {}
    names, sources = {}, {}
    if isinstance(data, dict):
        for source, entries in data.items():
            if source not in SOURCES or not isinstance(entries, dict):
                continue
            for key, name in entries.items():
                if key.isdecimal() and isinstance(name, str) and CJK_RE.search(name):
                    names[key] = name
                    sources[key] = source
    return names, sources


def dictionary_source(appid: int, name: str) -> str:
    names, sources = _expanded(paths.resource_data_dir())
    key = str(appid)
    return sources.get(key, "") if names.get(key) == name else ""


@lru_cache(maxsize=2)
def _hints(base: Path) -> dict[str, list[str]]:
    try:
        with gzip.open(base / "title_hints.json.gz", "rt", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, EOFError, ValueError, zlib.error):
        return {}
    hints = data.get("hints") if isinstance(data, dict) else None
    if not isinstance(hints, dict):
        return {}
    return {k: v for k, v in hints.items() if isinstance(v, list) and len(v) == 2
            and all(isinstance(t, str) and t.strip() for t in v)}


def title_hint(game: GameInfo) -> str:
    pair = _hints(paths.resource_data_dir()).get(str(game.appid))
    if not pair or pair[0].strip().casefold() != game.name.strip().casefold():
        return ""
    return pair[1]


def bundled_count() -> int:
    base = paths.resource_data_dir()
    names, _ = _expanded(base)
    return len(names.keys() | _read_names(base / "official_names.json").keys())


def load_dictionary() -> dict[str, str]:
    # Older portable releases bootstrap a copy of the bundled dictionary.
    # Merge new entries and replace only exact, unchanged legacy defaults.
    base = paths.resource_data_dir()
    names = _expanded(base)[0].copy()
    names.update(_read_names(base / "official_names.json"))
    custom = paths.data_dir() / "official_names.json"
    if custom.is_file():
        previous = _read_names(base / "previous_names.json")
        for key, value in _read_names(custom).items():
            if key not in names or value != previous.get(key):
                names[key] = value
    return names


def clean_text(text: str) -> str:
    text = html.unescape(str(text or "")).strip()
    text = text.replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"^\s*\(\s*\d+\s*\)\s*", "", text)
    for left, right in (("《", "》"), ("「", "」"), ("『", "』"), ("“", "”"), ('"', '"')):
        if text.startswith(left) and text.endswith(right):
            text = text[1:-1].strip()
            break
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text or ""))


@lru_cache(maxsize=1)
def _ssl_context():
    return ssl.create_default_context()


def _opener(proxy: str | None):
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    else:
        handler = urllib.request.ProxyHandler({})
    return urllib.request.build_opener(handler, urllib.request.HTTPSHandler(context=_ssl_context()))


def http_json(url: str, proxy: str | None = None, timeout: float = 10.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        },
    )
    opener = _opener(proxy)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(2_000_000)
    for enc in ("utf-8-sig", "utf-8"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    return json.loads(text)


def _legacy_lookup(game: GameInfo, source: str, proxy: str | None) -> str | None:
    from .providers import PROVIDER_FUNCS
    try:
        result = PROVIDER_FUNCS[source](game, proxy, 5.0)
        return (result.get("candidate") or {}).get("name")
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def mymemory(name: str, proxy: str | None = None) -> str | None:
    return _legacy_lookup(GameInfo(0, name, "Game"), "mymemory", proxy)


def steam_store(appid: int, proxy: str | None = None) -> str | None:
    return _legacy_lookup(GameInfo(appid, "", "Game"), "steam_store", proxy)


def steam_china(appid: int, proxy: str | None = None) -> str | None:
    return _legacy_lookup(GameInfo(appid, "", "Game"), "steam_china", proxy)


def probe(proxy: str | None = None) -> dict[str, bool]:
    from .providers import probe_sources
    results = {s: item["status"] == "ok" for s, item in probe_sources(proxy).items()}
    results["steam"] = results["steam_store"]
    return results


def translate_one(
    game: GameInfo,
    state: State,
    dictionary: dict[str, str],
    use_network: bool,
    proxy: str | None = None,
    delay: float = 0.6,
) -> Translation | None:
    rec = state.get_app(game.appid)
    if rec.get("locked") and rec.get("zh_name"):
        return None
    if rec.get("zh_name") and rec.get("source") in (
        "official",
        "dictionary",
        "steam",
        "manual",
        "already",
        "",
    ):
        return None
    if rec.get("zh_name") and rec.get("source") == "manual":
        return None

    # A name that is already Chinese needs no translation.
    if game.has_cjk and not JAPANESE_FORMS.search(game.name):
        return Translation(game.name, "already", "原名已是中文")

    # 1) official localized name from appinfo
    official = game.official_zh
    if official:
        return Translation(official, "official", "Steam 内置简体中文名")

    # 2) bundled dictionary
    dict_name = dictionary.get(str(game.appid))
    if dict_name:
        return Translation(dict_name, "dictionary", "内置词典")

    if not use_network:
        return None

    # 3) official store / Steam China
    steam = steam_store(game.appid, proxy)
    if not steam:
        steam = steam_china(game.appid, proxy)
    if steam:
        return Translation(steam, "steam", "Steam 商店官方中文名")

    # 4) machine translation
    if delay:
        time.sleep(delay)
    machine = mymemory(game.name, proxy)
    if machine:
        return Translation(machine, "machine", "MyMemory 机翻")
    return None


def translate_games(
    games: list[GameInfo],
    state: State,
    use_network: bool = True,
    proxy: str | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[int, str]:
    """Fill state translations. Returns {appid: status message}."""
    dictionary = load_dictionary()
    status: dict[int, str] = {}
    total = len(games)
    for i, game in enumerate(games, 1):
        if should_stop and should_stop():
            break
        rec = state.get_app(game.appid)
        if rec.get("zh_name") and (rec.get("locked") or rec.get("source") == "manual"):
            status[game.appid] = "已锁定/手动，跳过"
            if progress:
                progress(i, total, game.name)
            continue
        tr = translate_one(game, state, dictionary, use_network, proxy)
        if tr:
            stage_name(rec, tr.name)
            rec["source"] = tr.source
            rec["detail"] = tr.detail
            rec["error"] = ""
            rec["translated_at"] = now_ts()
            status[game.appid] = tr.source
        else:
            if not rec.get("zh_name"):
                rec["error"] = "未找到中文名，请手动填写"
                rec["source"] = ""
            status[game.appid] = rec.get("source") or "missing"
        if progress:
            progress(i, total, game.name)
        state.save()
    return status
