"""Multi-source name/category evidence providers for Steam 统译 v2.

All network access is best-effort and isolated.  A dead/blocked source must
never prevent the rest from returning.
"""

from __future__ import annotations

import json
import html
import os
import unicodedata
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import category_model, paths, translate
from .metadata import GameInfo
from .state import DEFAULT_SETTINGS, State, stage_name

CACHE_PATH = paths.data_dir() / "provider_cache.json"
CACHE_TTL = 30 * 24 * 3600
ERROR_TTL = 6 * 3600
CACHE_BATCH = 32
BROWSE_BATCH = 40
CJK_RE = re.compile(r"[\u3400-\u9fff]")

PRIORITY = {
    "manual": 100,
    "steam_official": 95,
    "dictionary": 90,
    "xiaoheihe": 85,
    "3dm": 80,
    "steam_store": 86,
    "steam_china": 76,
    "steam_browse": 86,
    "mymemory": 20,
}

BASE_CONFIDENCE = {
    "manual": 1.0,
    "steam_official": 0.98,
    "dictionary": 0.88,
    "xiaoheihe": 0.9,
    "3dm": 0.85,
    "steam_store": 0.92,
    "steam_china": 0.9,
    "steam_browse": 0.92,
    "mymemory": 0.45,
}

LABELS = {
    "steam_official": "Steam 内置中文",
    "steam_store": "Steam 商店",
    "steam_china": "蒸汽平台",
    "steamdb": "SteamDB（手动参考）",
    "steam_browse": "Steam 批量查询",
    "xiaoheihe": "小黑盒",
    "3dm": "3DM",
    "dictionary": "内置词典",
    "offline_hint": "离线直译 · 待确认",
    "mymemory": "MyMemory 机翻",
    "manual": "手动选择",
}

DEFAULT_SOURCE_ORDER = list(DEFAULT_SETTINGS["source_priority"])


@dataclass
class NameCandidate:
    source: str
    name: str
    confidence: float
    url: str = ""
    status: str = "ok"
    detail: str = ""
    score: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "label": (self.detail if self.source == "dictionary" and self.detail.startswith("内置词典 · ")
                      else LABELS.get(self.source, self.source)),
            "name": self.name,
            "confidence": round(self.confidence, 3),
            "url": self.url,
            "status": self.status,
            "detail": self.detail,
            "score": round(self.score, 3),
        }


@dataclass
class CategoryEvidence:
    source: str
    labels: list[str]
    confidence: float
    url: str = ""
    status: str = "ok"

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "label": LABELS.get(self.source, self.source),
            "labels": self.labels,
            "confidence": round(self.confidence, 3),
            "url": self.url,
            "status": self.status,
        }


@dataclass
class NameResolution:
    candidates: list[NameCandidate] = field(default_factory=list)
    selected: NameCandidate | None = None
    errors: list[str] = field(default_factory=list)


_CACHE_LOCK = threading.Lock()
_CACHE_DIRTY = 0
_MEMORY_CACHE: dict[str, Any] | None = None


def _load_cache() -> dict[str, Any]:
    global _MEMORY_CACHE
    if _MEMORY_CACHE is not None:
        return _MEMORY_CACHE
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    _MEMORY_CACHE = data if isinstance(data, dict) else {}
    return _MEMORY_CACHE


def _save_cache(data: dict[str, Any]) -> None:
    global _MEMORY_CACHE
    _MEMORY_CACHE = data
    path = CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    os.replace(tmp, path)


def _cache_key(appid: int, kind: str, source: str) -> str:
    return f"v2:{appid}:{kind}:{source}"


def _cache_get(appid: int, kind: str, source: str) -> dict[str, Any] | None:
    with _CACHE_LOCK:
        data = _load_cache()
        item = data.get(_cache_key(appid, kind, source))
    if not isinstance(item, dict):
        return None
    try:
        age = time.time() - float(item.get("at", 0))
    except (TypeError, ValueError):
        return None
    ttl = CACHE_TTL if item.get("status") == "ok" else ERROR_TTL
    return item if 0 <= age < ttl else None


def _flush_cache() -> None:
    global _CACHE_DIRTY
    with _CACHE_LOCK:
        if _CACHE_DIRTY:
            try:
                _save_cache(_load_cache())
            except OSError:
                # Disk cache is optional. A valid translation must still reach the UI.
                return
            _CACHE_DIRTY = 0


def _cache_put(appid: int, kind: str, source: str, value: dict[str, Any], *, defer=False) -> None:
    global _CACHE_DIRTY
    if value.get("status") not in {"ok", "no-result", "no-cjk", "no-match", "low-quality"}:
        return
    with _CACHE_LOCK:
        _load_cache()[_cache_key(appid, kind, source)] = dict(value, at=time.time())
        _CACHE_DIRTY += 1
        full = _CACHE_DIRTY >= CACHE_BATCH
    if full or not defer:
        _flush_cache()


def _text(
    url: str,
    proxy: str | None = None,
    timeout: float = 5.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SteamUnify/2.0",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
        "Accept": "text/html,application/json,*/*",
    }
    if headers:
        base_headers.update(headers)
    req = urllib.request.Request(url, headers=base_headers)
    opener = translate._opener(proxy)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(2_000_000)
        enc = resp.headers.get_content_charset() or "utf-8"
        try:
            return resp.status, raw.decode(enc, "replace")
        except LookupError:
            return resp.status, raw.decode("utf-8", "replace")


def _clean_name(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = translate.clean_text(text)
    if (not CJK_RE.search(text) or len(text) > 180
            or re.search(r"[\x00-\x1f\ufffd\u3040-\u30ff\uac00-\ud7af\uff61-\uff9f\u202a-\u202e\u2066-\u2069<>]|https?://|MYMEMORY WARNING", text, re.I)
            or text in {"小黑盒", "页面不存在", "找不到游戏", "访问受限", "系统错误"}
            or re.search(r"安全验证|访问验证|请先登录|请求过于频繁|人机验证|验证码|页面出错", text)):
        return ""
    return text


def _similarity(a: str, b: str) -> float:
    a = (a or "").strip().lower()
    b = (b or "").strip().lower()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    sa, sb = set(a), set(b)
    return len(sa & sb) / max(1, len(sa | sb))


def _source_quality(source: str, game: GameInfo, name: str) -> float:
    q = 0.7
    if name == (game.official_zh or ""):
        q = 1.0
    elif _similarity(name, game.name) > 0.6:
        q = 0.75
    if source in ("steam_official", "dictionary", "manual", "steam_browse", "steam_store", "steam_china", "xiaoheihe"):
        q = max(q, 0.95)
    return q


def _machine_eligible(name: str) -> bool:
    # Short identifiers and all-capital proper names often become unrelated
    # dictionary words ("AIR" -> "空气"). Try game-specific sources instead.
    text = name.strip().rstrip("™®").strip()
    return bool(text and len(text.encode("utf-8")) <= 500
                and not re.search(r"[\u3040-\u30ff\uac00-\ud7af]", text)
                and not re.fullmatch(r"[A-Z0-9_-]{1,16}|[a-zA-Z0-9]{1,3}", text))


# Historical local aliases and community titles for a different release.
_REJECTED_TITLES = {
    802890: {"Muv-Luv：替代篇"},
    730: {"反恐精英：全球攻势", "反恐精英:全球攻势"},
    397720: {"三国志人物编辑器"},
    310360: {"寒蝉鸣泣之时：鬼影"},
    24010: {"经典模拟列车2024"},
    232770: {"谍血街头"},
    1449560: {"地铁：离乡 完全版"},
}


def _rejected_title(appid: int, source: str, title: str) -> bool:
    return source not in {"manual", "dictionary"} and title in _REJECTED_TITLES.get(appid, ())


def _make_candidate(source: str, game: GameInfo, name: str, url: str = "", detail: str = "") -> NameCandidate | None:
    name = _clean_name(name)
    if not name or _rejected_title(game.appid, source, name):
        return None
    if source == "mymemory" and not _machine_eligible(game.name):
        return None
    q = _source_quality(source, game, name)
    confidence = BASE_CONFIDENCE.get(source, 0.4) * q
    score = confidence * 100 + PRIORITY.get(source, 0)
    return NameCandidate(source, name, confidence, url, "ok", detail, score)


def _dictionary_candidate(game: GameInfo, dictionary: dict[str, str]) -> NameCandidate | None:
    name = dictionary.get(str(game.appid))
    if not name:
        return None
    source = translate.dictionary_source(game.appid, name)
    if source:
        # A cached community name must not mask a localized title added by the publisher.
        official = _clean_name(game.official_zh or "")
        if (source not in ("store", "client") and official and official != name
                and not _rejected_title(game.appid, "steam_official", official)):
            return None
        if _rejected_title(game.appid, "steam_official", name):
            return None
    detail = "内置词典"
    url = ""
    if source:
        detail += " · " + translate.SOURCES[source]
        if source in ("store", "description"):
            url = f"https://store.steampowered.com/app/{game.appid}/?l=schinese"
    return _make_candidate("dictionary", game, name, url, detail)


def _original_chinese(game: GameInfo) -> str:
    # Some Japanese titles use only kanji. These forms are not standard
    # simplified or traditional Chinese. Do not label them as translations.
    if not game.has_cjk or translate.JAPANESE_FORMS.search(game.name):
        return ""
    return game.name


def _local_candidates(game: GameInfo, dictionary: dict[str, str]) -> list[NameCandidate]:
    out: list[NameCandidate] = []
    official = game.official_zh
    if official:
        c = _make_candidate("steam_official", game, official,
                            f"https://store.steampowered.com/app/{game.appid}/",
                            "appinfo name_localized")
        if c:
            out.append(c)
    if candidate := _dictionary_candidate(game, dictionary):
        out.append(candidate)
    if _original_chinese(game):
        c = _make_candidate("steam_official", game, game.name,
                            f"https://store.steampowered.com/app/{game.appid}/",
                            "原名已是中文")
        if c:
            out.append(c)
    return out


def _result(name: str = "", url: str = "", status: str = "no-cjk") -> dict[str, Any]:
    clean = _clean_name(name)
    return {"status": "ok" if clean else status,
            "candidate": {"name": clean, "url": url} if clean else None, "url": url}


def _error_code(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"http {exc.code}"
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return "timeout"
    if isinstance(exc, (ValueError, AttributeError, TypeError)):
        return "bad-response"
    return type(exc).__name__


def _title_key(name: str) -> str:
    name = unicodedata.normalize("NFKC", html.unescape(name).replace("™", "").replace("®", ""))
    name = name.casefold()
    roman = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6",
             "vii": "7", "viii": "8", "ix": "9", "x": "10"}
    name = re.sub(r"\b(?:ii|iii|iv|v|vi|vii|viii|ix|x)\b", lambda m: roman[m[0]], name)
    return re.sub(r"[\W_]+", "", name)


def _3dm_hits(game: GameInfo, text: str) -> list[tuple[str, str, str]]:
    hits = {}
    key = _title_key(game.name)
    for anchor in re.finditer(r"<a\b([^>]*)>(.*?)</a>", text, re.I | re.S):
        attrs, body = anchor.groups()
        href = re.search(r"""\bhref\s*=\s*["']([^"']+)["']""", attrs, re.I)
        if not href:
            continue
        url = urllib.parse.urljoin("https://www.3dmgame.com/", href[1])
        page = re.fullmatch(r"https?://www\.3dmgame\.com/games/([a-z0-9_-]+)/?", url, re.I)
        if not page:
            continue
        name = _clean_name(re.sub("<[^>]+>", "", body))
        if not name or any(x in name for x in ("下载", "攻略", "新闻", "论坛", "专题", "登录", "注册")):
            continue
        # A search for the original frequently also returns its sequel.
        if re.findall(r"\d+", _title_key(name)) != re.findall(r"\d+", key):
            continue
        slug = page[1].lower()
        hits.setdefault(slug, (slug, name, f"https://www.3dmgame.com/games/{slug}/"))
    return list(hits.values())


def _parse_3dm(game: GameInfo, text: str, url: str) -> NameCandidate | None:
    key = _title_key(game.name)
    for slug, name, page in _3dm_hits(game, text):
        if key and key in (_title_key(slug), _title_key(name)):
            return _make_candidate("3dm", game, name, page, "3DM 游戏页")
    return None


def _fetch_3dm(game: GameInfo, proxy: str | None, timeout: float) -> dict[str, Any]:
    url = "https://so.3dmgame.com/?keyword=" + urllib.parse.quote(game.name, safe="")
    started = time.monotonic()
    status, text = _text(url, proxy, timeout)
    if status >= 400:
        return _result(url=url, status=f"http {status}")
    candidate = _parse_3dm(game, text, url)
    if candidate:
        return _result(candidate.name, candidate.url)
    # Short Chinese slugs (e.g. hshwk) need independent English-title evidence.
    hits = _3dm_hits(game, text)
    if len(hits) == 1:
        _, name, page = hits[0]
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            return _result(url=page, status="timeout")
        code, detail = _text(page, proxy, remaining)
        if code >= 400:
            return _result(url=page, status=f"http {code}")
        titles = re.findall(r"<span\b[^>]*>\s*[（(]([^<>]{1,180}?)[）)]\s*</span>", detail, re.I)
        if any(_title_key(game.name) == _title_key(t) for t in titles):
            return _result(name, page)
    return _result(url=url, status="no-match")


def _fetch_xiaoheihe(game: GameInfo, proxy: str | None, timeout: float) -> dict[str, Any]:
    """The old web detail API returns 404. Use the public AppID share page."""
    url = f"https://api.xiaoheihe.cn/game/get_game_detail_share/?steam_appid={game.appid}"
    code, text = _text(url, proxy, timeout)
    if code >= 400:
        return _result(url=url, status=f"http {code}")
    match = re.search(r"heybox://opengame\?appid=(\d*)", text)
    if match and match[1] != str(game.appid):
        return _result(url=url, status="wrong-appid" if match[1] else "no-result")
    title = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    raw = title[1] if title else ""
    if not raw.strip():
        og = re.search(r"""<meta\b(?=[^>]*property=["']og:title["'])[^>]*content=["'](.*?)["']""",
                       text, re.I | re.S)
        raw = og[1] if og else ""
    name = re.sub(r"\s*[-|—]\s*小黑盒.*$", "", raw.strip())
    if not match:
        return _result(url=url, status="unverified-page")
    return _result(name, url)


def _fetch_store(game: GameInfo, proxy: str | None, timeout: float, host: str) -> dict[str, Any]:
    url = f"https://{host}/app/{game.appid}/?l=schinese"
    api = f"https://{host}/api/appdetails?appids={game.appid}&cc=cn&l=schinese&filters=basic"
    data = translate.http_json(api, proxy, timeout=timeout)
    item = data.get(str(game.appid), {})
    if not item.get("success"):
        return _result(url=url, status="no-result")
    info = item.get("data") or {}
    if str(info.get("steam_appid")) != str(game.appid):
        return _result(url=url, status="wrong-appid")
    return _result(info.get("name", ""), url)


def _fetch_steam_china(game: GameInfo, proxy: str | None, timeout: float) -> dict[str, Any]:
    return _fetch_store(game, proxy, timeout, "store.steamchina.com")


def _fetch_steam_store(game: GameInfo, proxy: str | None, timeout: float) -> dict[str, Any]:
    return _fetch_store(game, proxy, timeout, "store.steampowered.com")


def _browse_items(appids: list[int], proxy: str | None, timeout: float) -> dict[int, dict]:
    query = {"ids": [{"appid": i} for i in appids],
             "context": {"language": "schinese", "country_code": "CN"}}
    url = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?" + urllib.parse.urlencode(
        {"input_json": json.dumps(query, separators=(",", ":"))})
    data = translate.http_json(url, proxy, timeout=timeout)
    items = data.get("response", {}).get("store_items")
    if not isinstance(items, list):
        raise ValueError("missing store_items")
    results = {i: _result(status="no-result") for i in appids}
    for item in items:
        appid = item.get("appid")
        if appid in results and item.get("success") == 1:
            results[appid] = _result(item.get("name", ""),
                                     f"https://store.steampowered.com/app/{appid}/?l=schinese")
    return results


def _fetch_steam_browse(game: GameInfo, proxy: str | None, timeout: float) -> dict[str, Any]:
    return _browse_items([game.appid], proxy, timeout)[game.appid]


def _fetch_mymemory(game: GameInfo, proxy: str | None, timeout: float) -> dict[str, Any]:
    if not _machine_eligible(game.name):
        return _result(status="unsupported-title")
    query = urllib.parse.urlencode({"q": game.name, "langpair": "en|zh-CN"})
    data = translate.http_json("https://api.mymemory.translated.net/get?" + query, proxy, timeout=timeout)
    status = str(data.get("responseStatus", ""))
    if data.get("quotaFinished") or status == "429":
        return _result(status="http 429")
    if status != "200":
        return _result(status="bad-response")
    name = (data.get("responseData") or {}).get("translatedText", "")
    if (re.search(r"[\u3400-\u9fff][xX*×]+[\u3400-\u9fff]", name)
            or re.findall(r"\d+", _title_key(name)) != re.findall(r"\d+", _title_key(game.name))):
        return _result(status="low-quality")
    return _result(name)


PROVIDER_FUNCS: dict[str, Callable] = {
    "xiaoheihe": _fetch_xiaoheihe,
    "steam_browse": _fetch_steam_browse,
    "steam_store": _fetch_steam_store,
    "steam_china": _fetch_steam_china,
    "3dm": _fetch_3dm,
    "mymemory": _fetch_mymemory,
}


def normalize_priority_order(value: Any) -> list[str]:
    """Return a clean user source order, filling missing defaults at the end."""
    known = [s for s in DEFAULT_SOURCE_ORDER]
    supplied: list[str] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            source = str(item).strip()
            if source == "steamdb":
                source = "steam_browse"
            if source in known and source not in supplied:
                supplied.append(source)
    for source in known:
        if source not in supplied:
            supplied.append(source)
    return supplied


def _priority_rank(order: list[str]) -> dict[str, int]:
    rank = {source: 1000 - index for index, source in enumerate(order)}
    rank["manual"] = 2000
    return rank


def order_name_candidates(
    candidates: list[NameCandidate],
    priority_order: list[str] | None = None,
) -> list[NameCandidate]:
    """Order candidates by the user's source priority, then confidence."""
    if priority_order is None:
        priority_order = DEFAULT_SOURCE_ORDER
    order = normalize_priority_order(priority_order)
    rank = _priority_rank(order)

    def key(c: NameCandidate):
        return (-rank.get(c.source, 0), -c.confidence, -c.score)

    by_name: dict[str, NameCandidate] = {}
    for c in candidates:
        name_key = c.name.casefold()
        old = by_name.get(name_key)
        if old is None or key(c) < key(old):
            by_name[name_key] = c
    return sorted(by_name.values(), key=key)


def reselect_cached_candidates(
    state: State,
    priority_order: list[str] | None = None,
) -> int:
    """Re-select existing automatic names from cached candidates only."""
    order = normalize_priority_order(priority_order)
    rank = _priority_rank(order)
    changed = 0
    for appid, rec in state.apps.items():
        if rec.get("skipped") or rec.get("locked"):
            continue
        if rec.get("source") == "manual" or rec.get("name_selected_by") == "manual":
            continue
        raw = rec.get("name_candidates")
        if not isinstance(raw, list) or not raw:
            continue
        candidates: list[NameCandidate] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            source = str(item.get("source") or "")
            name = _clean_name(str(item.get("name") or ""))
            if source not in DEFAULT_SOURCE_ORDER or not name:
                continue
            if _rejected_title(int(appid), source, name):
                continue
            if source == "mymemory" and not _machine_eligible(rec.get("orig_name") or ""):
                continue
            candidates.append(NameCandidate(
                source=source,
                name=name,
                confidence=float(item.get("confidence") or 0),
                url=str(item.get("url") or ""),
                status=str(item.get("status") or "ok"),
                detail=str(item.get("detail") or ""),
                score=float(item.get("score") or 0),
            ))
        if not candidates:
            continue

        def key(c: NameCandidate):
            return (-rank.get(c.source, 0), -c.confidence, -c.score)

        best = sorted(candidates, key=key)[0]
        if (str(rec.get("zh_name") or "") != best.name
                or str(rec.get("source") or "") != best.source):
            stage_name(rec, best.name)
            rec["source"] = best.source
            rec["name_selected_source"] = best.source
            rec["detail"] = best.detail or LABELS.get(best.source, best.source)
            rec["source_url"] = best.url
            rec["name_confidence"] = best.confidence
            rec["name_selected_by"] = "auto"
            changed += 1
    if changed:
        state.save()
    return changed


def _offline_hint(game: GameInfo) -> NameCandidate | None:
    # A word-for-word gloss is not a translation source. In particular it
    # cannot participate in automatic source selection or cache reselection.
    text = _clean_name(translate.title_hint(game))
    if not text:
        return None
    return NameCandidate("offline_hint", text, 0.0, detail="按英文词义组合，仅供手动参考")


def fetch_name_candidates(
    game: GameInfo,
    *,
    network: bool = True,
    proxy: str | None = None,
    timeout: float = 5.0,
    sources: list[str] | None = None,
    priority_order: list[str] | None = None,
) -> NameResolution:
    dictionary = translate.load_dictionary()
    candidates = _local_candidates(game, dictionary)
    errors: list[str] = []
    wanted = list(PROVIDER_FUNCS) if sources is None else list(dict.fromkeys(sources))
    wanted = [s for s in wanted if s in PROVIDER_FUNCS]
    if network and wanted:
        with ThreadPoolExecutor(max_workers=len(wanted)) as pool:
            jobs = {pool.submit(fetch_source_candidate, game, source, proxy=proxy,
                                timeout=timeout, defer=True): source for source in wanted}
            for future in as_completed(jobs):
                source = jobs[future]
                try:
                    status, candidate = future.result()
                except Exception as exc:
                    status, candidate = _error_code(exc), None
                if candidate:
                    candidates.append(candidate)
                else:
                    errors.append(f"{LABELS[source]}：{status_text(status)}")
        _flush_cache()

    unique = order_name_candidates(candidates, priority_order)
    selected = unique[0] if unique else None
    if not unique and (hint := _offline_hint(game)):
        unique.append(hint)
    return NameResolution(unique, selected, errors)


def candidate_dicts(resolution: NameResolution) -> list[dict[str, Any]]:
    return [c.as_dict() for c in resolution.candidates]


def fetch_source_candidate(
    game: GameInfo,
    source: str,
    *,
    network: bool = True,
    proxy: str | None = None,
    timeout: float = 5.0,
    dictionary: dict[str, str] | None = None,
    defer: bool = False,
) -> tuple[str, NameCandidate | None]:
    """Fetch one source for one game.  Used by phase-ordered translation."""
    if source == "steam_official":
        official = _clean_name(game.official_zh or "")
        raw = official or _original_chinese(game)
        candidate = _make_candidate(
            "steam_official", game, raw,
            f"https://store.steampowered.com/app/{game.appid}/",
            "appinfo name_localized" if official else "当前库名已含中文",
        )
        return ("ok" if candidate else "no-result", candidate)
    if source == "dictionary":
        dictionary = dictionary if dictionary is not None else translate.load_dictionary()
        candidate = _dictionary_candidate(game, dictionary)
        return ("ok" if candidate else "no-result", candidate)
    if not network:
        return "network-disabled", None
    if source not in PROVIDER_FUNCS:
        return "unsupported", None

    if source == "mymemory" and not _machine_eligible(game.name):
        return "unsupported-title", None
    result = _cache_get(game.appid, "name", source)
    if source in ("3dm", "mymemory") and result and result.get("query") != game.name:
        result = None
    if not result:
        try:
            result = PROVIDER_FUNCS[source](game, proxy, timeout)
        except Exception as exc:
            return _error_code(exc), None
        if source in ("3dm", "mymemory"):
            result["query"] = game.name
        _cache_put(game.appid, "name", source, result, defer=defer)
    return _candidate_from_result(game, source, result)


def _candidate_from_result(game: GameInfo, source: str, result: dict) -> tuple[str, NameCandidate | None]:
    payload = result.get("candidate")
    if result.get("status") == "ok" and isinstance(payload, dict):
        candidate = _make_candidate(source, game, payload.get("name", ""),
                                    payload.get("url") or result.get("url", ""), LABELS[source])
        return ("ok" if candidate else "no-cjk"), candidate
    return result.get("status") or "no-result", None


def status_text(code: str) -> str:
    return {
        "ok": "正常", "no-cjk": "未提供简体中文名", "no-result": "查无条目",
        "no-match": "未找到可靠匹配", "wrong-appid": "游戏编号不符",
        "low-quality": "已过滤可疑译名", "unverified-page": "无法验证页面",
        "bad-response": "返回格式异常", "timeout": "连接超时",
        "http 403": "拒绝访问 (403)", "http 429": "请求受限 (429)",
        "unsupported-title": "不适合英文机翻", "URLError": "网络连接失败",
        "paused": "本轮暂时跳过",
    }.get(code, code)


def probe_sources(proxy: str | None = None, timeout: float = 8.0) -> dict[str, dict]:
    """Live tests never use library data or the provider cache."""
    def check(source):
        game = (GameInfo(570, "Dota 2", "Game") if source == "steam_china" else
                GameInfo(1145360, "Hades", "Game") if source == "3dm" else
                GameInfo(2358720, "Black Myth: Wukong", "Game"))
        started = time.monotonic()
        try:
            result = PROVIDER_FUNCS[source](game, proxy, timeout)
            code, candidate = _candidate_from_result(game, source, result)
            title = candidate.name if candidate else ""
            expected = {570: "刀塔", 1145360: "哈迪斯", 2358720: "黑神话悟空"}
            if title and expected[game.appid] not in _title_key(title):
                code = "low-quality"
        except Exception as exc:
            code, title = _error_code(exc), ""
        return {"status": code, "name": title, "appid": game.appid,
                "ms": round(1000 * (time.monotonic() - started))}
    with ThreadPoolExecutor(max_workers=len(PROVIDER_FUNCS)) as pool:
        return dict(zip(PROVIDER_FUNCS, pool.map(check, PROVIDER_FUNCS)))


def format_probe(results: dict[str, dict]) -> str:
    lines = []
    for source, item in results.items():
        name = item["name"] if item["status"] == "ok" else status_text(item["status"])
        lines.append(f"{LABELS[source]}  ·  {name}  ·  {item['ms']} ms")
    lines.append("SteamDB  ·  仅提供手动查询链接")
    return "\n".join(lines)


def _phase_results(pending, source, proxy, timeout, dictionary, should_stop):
    """Bound in-flight requests and stop firing at a blocked service."""
    def cancelled():
        return should_stop is not None and should_stop()

    def fetch(game):
        try:
            return fetch_source_candidate(game, source, proxy=proxy, timeout=timeout,
                                          dictionary=dictionary, defer=True)
        except Exception as exc:
            return _error_code(exc), None

    if source not in PROVIDER_FUNCS:
        for game in pending:
            if cancelled():
                break
            yield game.appid, *fetch(game)
        return

    uncached = []
    for game in pending:
        if cancelled():
            return
        if source == "mymemory" and not _machine_eligible(game.name):
            yield game.appid, "unsupported-title", None
            continue
        cached = _cache_get(game.appid, "name", source)
        if cached and (source not in ("3dm", "mymemory") or cached.get("query") == game.name):
            yield game.appid, *_candidate_from_result(game, source, cached)
        else:
            uncached.append(game)
    if not uncached:
        return

    if source == "steam_browse":
        failures = 0
        for start in range(0, len(uncached), BROWSE_BATCH):
            if cancelled():
                return
            batch = uncached[start:start + BROWSE_BATCH]
            try:
                records = _browse_items([g.appid for g in batch], proxy, timeout)
            except Exception as exc:
                code = _error_code(exc)
                for game in batch:
                    yield game.appid, code, None
                failures += 1
                if failures >= 2 or code in ("http 403", "http 429"):
                    break
                continue
            failures = 0
            for game in batch:
                result = records[game.appid]
                _cache_put(game.appid, "name", source, result, defer=True)
                yield game.appid, *_candidate_from_result(game, source, result)
        return

    workers = 4 if source == "xiaoheihe" else 2
    consecutive = 0
    queue = iter(uncached)
    paused = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {}
        while not cancelled():
            while not paused and len(jobs) < workers:
                game = next(queue, None)
                if game is None:
                    break
                jobs[pool.submit(fetch, game)] = game.appid
            if not jobs:
                break
            done, _ = wait(jobs, return_when=FIRST_COMPLETED)
            for future in done:
                appid = jobs.pop(future)
                code, candidate = future.result()
                if code in {"timeout", "URLError", "bad-response", "unverified-page"} or code.startswith("http "):
                    consecutive += 1
                else:
                    consecutive = 0
                if code in ("http 403", "http 429") or consecutive >= 4:
                    paused = True
                yield appid, code, candidate


def _protected_status(rec: dict) -> str | None:
    if rec.get("skipped"):
        return "skipped"
    if rec.get("zh_name") and (rec.get("locked") or rec.get("source") == "manual"
                               or rec.get("name_selected_by") == "manual"):
        return "locked"
    return None


def translate_games_v2(
    games: list[GameInfo],
    state: State,
    *,
    use_network: bool = True,
    proxy: str | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    timeout: float = 5.0,
    force: bool = False,
    priority_order: list[str] | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[int, str]:
    """Resolve names source-by-source in the user's priority order.

    Source-major batching is deliberate: every source gets a full pass over the
    games that are still unresolved, so one slow/parallel source cannot starve
    the others.  Once a game gets a candidate, lower-priority sources are not
    queried for that game.
    """
    status: dict[int, str] = {}
    eligible: list[GameInfo] = []
    for game in games:
        rec = state.get_app(game.appid)
        if protected := _protected_status(rec):
            status[game.appid] = protected
            continue
        if rec.get("zh_name") and not force and str(rec.get("source") or "") not in ("", "original"):
            status[game.appid] = str(rec.get("source") or "existing")
            continue
        eligible.append(game)
    if not eligible:
        return status

    dictionary = translate.load_dictionary()
    order = normalize_priority_order(priority_order)
    resolved: set[int] = set()
    errors_by_appid: dict[int, list[str]] = {}
    source_hits: dict[str, int] = {}
    interrupted = False
    dirty = 0
    if log:
        log("自动翻译开始：按优先级逐来源检索："
            + " → ".join(LABELS.get(s, s) for s in order))

    for index, source in enumerate(order, 1):
        pending = [g for g in eligible if g.appid not in resolved]
        if not pending:
            break
        if should_stop and should_stop():
            interrupted = True
            break
        label = LABELS.get(source, source)
        if source not in ("steam_official", "dictionary") and not use_network:
            if log:
                log(f"[{index}/{len(order)}] {label}：已跳过（未启用联网）")
            continue
        if source not in ("steam_official", "dictionary") and source not in PROVIDER_FUNCS:
            if log:
                log(f"[{index}/{len(order)}] {label}：无可用接口，已跳过")
            continue
        if log:
            log(f"[{index}/{len(order)}] {label}：待查 {len(pending)} 个游戏")

        results: dict[int, NameCandidate] = {}
        failures = 0
        completed = 0

        phase = _phase_results(pending, source, proxy, timeout, dictionary, should_stop)
        processed = set()
        try:
            for appid, code, candidate in phase:
                processed.add(appid)
                completed += 1
                if candidate is not None:
                    results[appid] = candidate
                else:
                    errors_by_appid.setdefault(appid, []).append(f"{label}：{status_text(code)}")
                    if code not in ("no-result", "no-cjk", "no-match", "low-quality", "unsupported-title"):
                        failures += 1
                if progress and (completed == len(pending) or completed % max(1, len(pending) // 200) == 0):
                    progress(completed, len(pending), f"{label} {completed}/{len(pending)}")
                if log and completed % 50 == 0:
                    log(f"{label}：已处理 {completed}/{len(pending)}，命中 {len(results)}")
                if should_stop and should_stop():
                    interrupted = True
                    break
        finally:
            phase.close()
            _flush_cache()
        if should_stop and should_stop():
            interrupted = True
        if not interrupted and completed < len(pending):
            for game in pending:
                if game.appid not in processed:
                    errors_by_appid.setdefault(game.appid, []).append(f"{label}：本轮暂时跳过")
            if log:
                log(f"{label} 请求受限或连续出错，剩余 {len(pending) - completed} 个游戏转到下一来源")

        for game in pending:
            # The user may have edited the title while the network request ran.
            rec = state.get_app(game.appid)
            if protected := _protected_status(rec):
                status[game.appid] = protected
                resolved.add(game.appid)
                results.pop(game.appid, None)
                continue
            candidate = results.get(game.appid)
            if candidate is None:
                continue
            stage_name(rec, candidate.name)
            rec["source"] = candidate.source
            rec["detail"] = candidate.detail or LABELS.get(candidate.source, candidate.source)
            rec["source_url"] = candidate.url
            rec["name_selected_source"] = candidate.source
            rec["name_confidence"] = candidate.confidence
            rec["name_selected_by"] = "auto"
            rec["name_candidates"] = [candidate.as_dict()]
            rec["name_provider_errors"] = list(errors_by_appid.get(game.appid, []))
            rec["error"] = ""
            status[game.appid] = candidate.source
            resolved.add(game.appid)
            dirty += 1
        source_hits[source] = len(results)
        if log:
            log(f"[{index}/{len(order)}] {label}：完成，命中 {len(results)}，"
                f"剩余 {len(eligible) - len(resolved)}，失败 {failures}")
        if dirty >= 20:
            state.save()
            dirty = 0
        if interrupted:
            break

    if not interrupted:
        for game in eligible:
            if game.appid in resolved:
                continue
            rec = state.get_app(game.appid)
            rec["error"] = ("所有来源均未找到可靠中文名，建议保留原名或手动填写"
                            if not _machine_eligible(game.name) else "所有来源均未找到中文名，请手动填写")
            if not rec.get("zh_name") and (hint := _offline_hint(game)):
                previous = [c for c in rec.get("name_candidates") or []
                            if isinstance(c, dict) and c.get("source") != "offline_hint"]
                rec["name_candidates"] = [*previous, hint.as_dict()]
                rec["error"] = "仅有离线直译，请核对后手动采用"
            rec["name_provider_errors"] = list(errors_by_appid.get(game.appid, []))
            status[game.appid] = "missing"
    state.save()
    if log:
        remaining = sum(1 for g in eligible if g.appid not in resolved)
        hits = "，".join(
            f"{LABELS.get(s, s)} {n}" for s, n in source_hits.items() if n
        ) or "无"
        if interrupted:
            log(f"自动翻译已取消：已命中 {len(resolved)}，未完成 {remaining}")
        else:
            log(f"自动翻译完成：{hits}；未找到 {remaining}")
    return status


def load_category_evidence(
    game: GameInfo,
    *,
    network: bool = False,
    proxy: str | None = None,
    timeout: float = 5.0,
) -> list[CategoryEvidence]:
    """Return cached/available category evidence from community sources."""
    if not network:
        cached = []
        for source in ("3dm", "xiaoheihe", "steamdb"):
            item = _cache_get(game.appid, "category", source)
            if isinstance(item, dict) and item.get("labels"):
                cached.append(CategoryEvidence(
                    source, [str(x) for x in item["labels"]],
                    float(item.get("confidence", 0.5)),
                    str(item.get("url", "")),
                    str(item.get("status", "ok")),
                ))
        return cached
    # Only follow a verified game URL, never an unrelated search hit.
    _, candidate = fetch_source_candidate(game, "3dm", proxy=proxy, timeout=timeout)
    if not candidate or not re.fullmatch(r"https://www\.3dmgame\.com/games/[a-z0-9_-]+/", candidate.url):
        return []
    page_url = candidate.url
    try:
        status, text = _text(page_url, proxy, timeout)
    except Exception:
        return []
    if status >= 400:
        return []
    labels = [c for c in category_model.category_names() if c in text]
    if not labels:
        return []
    evidence = CategoryEvidence("3dm", labels[:3], 0.5, page_url, "ok")
    _cache_put(game.appid, "category", "3dm", {
        "labels": evidence.labels,
        "confidence": evidence.confidence,
        "url": page_url,
        "status": "ok",
    })
    return [evidence]
