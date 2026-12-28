"""Build the offline AppID dictionary from public snapshots, without reading Steam.
Run from the project root. Only the build step needs opencc-python-reimplemented.
Input file layout and field meanings are in defaults/OFFLINE_NAMES.md.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import unicodedata
import zipfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.title_terms import gloss
from steam_zh.translate import JAPANESE_FORMS
from steam_zh.providers import _clean_name, _rejected_title


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def norm(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", re.sub("[®™©]", "", text)).casefold())


def digits(text):
    return re.findall(r"\d+", unicodedata.normalize("NFKC", text))


def clean(raw):
    if re.search(
        r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\uff61-\uff9f]|[\x00-\x1f]|www\.|[\u0400-\u04ff]",
        raw,
        re.I,
    ):
        return ""
    text = _clean_name(raw)
    if re.search(
        r"(?:仅限|不要购买|敬请期待|暂未公布|暂定名|未命名游戏|测试专用|测试占位|无效条目|已下架|已停运|已停止运营)",
        text,
    ):
        return ""
    if text.count("《") != text.count("》"):
        return ""
    if text.count("(") + text.count("（") == text.count(")") + text.count("）") == 1:
        text = text.replace("(", "（").replace(")", "）")
    return text


def remove_english(title, original):
    # Remove a parallel English title only when it exactly duplicates the
    # original and all edition numbers are preserved in the Chinese half.
    if not original or re.search(r"[\u3400-\u9fff]", original) or len(original) < 3:
        return title
    orig = re.escape(original.strip().rstrip("™®").strip())
    if len(orig) < 3:
        return title
    left = re.match(rf"^{orig}\s*(?:[-|/：:]\s*)?(.+)$", title, re.I)
    right = re.match(rf"^(.+?)\s*(?:[-|/：:]\s*)?[(（]?\s*{orig}\s*[)）]?$", title, re.I)
    if not (left or right):
        return title
    part = (left or right).group(1).strip()
    if part[:1] in ("(", "（") and part[-1:] in (")", "）"):
        part = part[1:-1]
    part = clean(part)
    if (
        not part
        or not re.fullmatch(r"[\u3400-\u9fff0-9 ·！：，、。—–-]+", part)
        or len(re.findall(r"[\u3400-\u9fff]", part)) < 2
    ):
        return title
    if digits(original) != digits(part) or part in (
        "中文版",
        "简体中文",
        "繁体中文",
        "国服",
        "国际服",
        "中国版",
        "重制版",
        "完整版",
        "豪华版",
        "试玩版",
        "正式版",
        "增强版",
        "终极版",
        "传承版",
    ):
        return title
    return part


def desc_title(original, description):
    # The opening title must be the subject introducing the game, not
    # a comparison, publisher credit, predecessor or expansion dependency.
    match = re.match(r"^《([^《》]{2,45})》\s*是(?:一款|一部|一个)", description.strip())
    if not match or description.count("《") != 1:
        return ""
    title = clean(match.group(1))
    if (
        not title
        or digits(original) != digits(title)
        or re.search(
            r"\b(?:II|III|IV|V|VI|VII|VIII|IX|X|edition|dlc|demo|prologue|soundtrack|remastered|remake|VR|beta|expansion|pack|bundle|collection)\b",
            original,
            re.I,
        )
        or re.search(
            r"系列|前作|续作|灵感|精神续|扩展包|资料片|本体|改编自|基于该|DLC", description, re.I
        )
        or re.search(r"[（(]|系列$|游戏$", title)
    ):
        return ""
    return title


def wiki_title(original, english, localized):
    if not english or not localized or norm(english) != norm(original):
        return ""
    text = re.sub(
        r"\s*[(（](?:\d{4}年?)?(?:电子|电视|电脑|网络|动作|角色扮演|视频|手机)?游戏[)）]$",
        "",
        localized,
    )
    text = clean(text)
    if not text or re.search(r"[()（）]|[一-龥]/[一-龥]|消歧义|系列$|电子游戏$", text):
        return ""
    if digits(original) != digits(text):
        return ""
    return text


def wiki_records(work):
    records = defaultdict(lambda: defaultdict(dict))
    for file in ("wiki", "wiki_en2", "wiki_mul"):
        for row in read(work / (file + ".json"))["results"]["bindings"]:
            appid = row["id"]["value"]
            item = row["item"]["value"]
            label = row["name"]
            records[appid][item][label["xml:lang"]] = label["value"]
    for key, items in records.items():
        if len(items) != 1:
            continue
        data = next(iter(items.values()))
        yield (
            key,
            (
                data.get("en") or data.get("mul"),
                data.get("zh-cn") or data.get("zh-hans") or data.get("zh"),
            ),
        )


def load_batches(path):
    result = {}
    for f in sorted(path.glob("*.json")):
        result.update(read(f))
    return result


def build(work):
    from opencc import OpenCC

    cc = OpenCC("t2s")
    base = ROOT / "defaults"
    with zipfile.ZipFile(base / "catalog.zip") as z:
        keys = sorted(
            (k for n in z.namelist() if n.isdecimal() for k in json.loads(z.read(n))), key=int
        )
    manual = read(base / "official_names.json")
    reviewed = read(ROOT / "tools" / "reviewed_names.json")
    catalog = read(work / "titles.json")
    client = load_batches(work / "pics")
    if len(client.keys() & set(keys)) < len(keys) * 0.99:
        raise ValueError("Incomplete public title snapshot")
    store = {k: [v, ""] for k, v in load_batches(work / "schineseCN").items()}
    store.update(load_batches(work / "store"))
    wiki = dict(wiki_records(work))
    output = defaultdict(dict)
    suggestions = {}
    descriptions = {}
    for key in keys:
        if key in manual:
            continue
        original, local = client.get(key, (catalog[key][0], ""))
        title, description = store.get(key, ("", ""))
        if key in reviewed:
            source, name = "reviewed", clean(reviewed[key])
        elif name := clean(title) or clean(local):
            source = "store" if clean(title) else "client"
            name = remove_english(name, original)
            name = remove_english(name, catalog[key][0])
        elif not JAPANESE_FORMS.search(original) and (name := clean(original)):
            source = "catalog"
        elif key in wiki and (
            name := wiki_title(original, wiki[key][0], cc.convert(wiki[key][1] or ""))
        ):
            source = "wiki"
        elif name := desc_title(original, description):
            source = "description"
        else:
            hint = gloss(original)
            if hint and key in client:
                suggestions[key] = [original, hint]
            # Other mentions (credits, comparisons, etc.) need manual review.
            if matches := re.findall(r"《([^《》]{2,64})》", description):
                if any(clean(m) for m in matches):
                    descriptions[key] = [original, description]
            continue
        if name and not _rejected_title(int(key), "steam_official", name):
            output[source][key] = name
    (work / "inspect_descriptions.json").write_text(
        json.dumps(descriptions, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return dict(output), suggestions


def save(output, target):
    raw = json.dumps(output, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf8")
    target.write_bytes(gzip.compress(raw, mtime=0))
    print({k: len(v) for k, v in output.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshots", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "defaults" / "offline_names.json.gz")
    args = parser.parse_args()
    auto, hints = build(args.snapshots)
    save(auto, args.output)
    save({"hints": hints}, args.output.with_name("title_hints.json.gz"))
