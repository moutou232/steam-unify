"""Build defaults/catalog.zip from FronkonGames games.json (MIT) and Steam's English tag table."""

import argparse
import collections
import json
from pathlib import Path
import re
import zipfile

GENRES = {
    "action": 1,
    "strategy": 2,
    "rpg": 3,
    "casual": 4,
    "racing": 9,
    "sports": 18,
    "indie": 23,
    "adventure": 25,
    "simulation": 28,
    "massively multiplayer": 29,
    "free to play": 37,
}
FEATURES = {
    "Multi-player": 1,
    "Single-player": 2,
    "Co-op": 9,
    "Shared/Split Screen": 24,
    "Online PvP": 36,
    "Shared/Split Screen PvP": 37,
    "Online Co-op": 38,
    "Shared/Split Screen Co-op": 39,
    "PvP": 49,
}
ALIASES = {
    "rogue-like": 1716,
    "rogue-lite": 3959,
    "puzzle-platformer": 5537,
    "base-building": 7332,
    "clicker": 615955,
    "narration": 7702,
    "conversation": 42152,
    "drama": 1742,
    "e-sports": 5055,
    "dog": 1637,
    "vampire": 12686,
    "assassin": 97070,
    "dwarf": 4535,
    "fox": 507423,
    "elf": 6054,
    "snooker": 4852,
    "coding": 5432,
    "football": 1254546,
    "ambient": 4166,
    "roguevania": 1628,
    "vr only": 21978,
}


# FronkonGames' pretty-printed JSON is >1 GB. Read a single app record at a time.
def records(file):
    for line in file:
        if not re.match(rb'^    "\d+": \{', line):
            continue
        lines = [b"{" + line]
        for row in file:
            if row.startswith(b"    }"):
                break
            lines.append(row)
        ((k, g),) = json.loads(b"".join(lines) + b"}}").items()
        tags = g["tags"]
        if isinstance(tags, dict):
            tags = sorted(tags, key=tags.get, reverse=True)
        yield (
            int(k),
            g["name"],
            g["release_date"],
            g["genres"],
            tags,
            g["categories"],
            g["developers"],
            g["publishers"],
            g["supported_languages"],
            g["full_audio_languages"],
            g.get("short_description", ""),
        )


def clean(names):
    return list(
        dict.fromkeys(
            " ".join(n.split())
            for n in names
            if isinstance(n, str)
            and n.strip()
            and n.strip().casefold() not in {"-", "n/a", "none", "unknown", "tba", "tbd"}
        )
    )


# Only emit a fallback topic for specific terms, never the description itself.
TOPICS = {
    "科幻未来": "sci-fi|science fiction|futuristic|cyborgs?|mechs?|robots?",
    "星际太空": "outer space|spaceships?|spacecraft|galaxies|galaxy|interstellar|aliens?|astronauts?",
    "末日废土": "zombies?|post-apocalyptic|apocalypse|wastelands?",
    "奇幻魔法": "fantasy|dragons?|wizards?|witches|sorcery|magical|elves|goblins?|orc[s]?",
    "历史古典": "medieval|ancient rome|ancient egypt|wild west|samurai|vikings?",
    "恐怖惊悚": "horror|terrifying|nightmares?|creepy|jumpscares?|thriller",
    "动漫漫画": "anime|manga",
    "军事战争": "world war|wwii|ww2|military|battlefields?|soldiers?|tanks?",
    "赛车与运动": "racing|races|rally car|football|soccer|basketball|tennis|baseball|motocross",
    "悬疑推理": "mystery|mysteries|detectives?|murder|investigation",
    "爱情故事": "romance|romantic|dating sim|love story|fall in love",
    "喜剧幽默": "hilarious|comedy|humor|humour|comedic|satirical",
    "复古像素": "retro|pixel art|pixel-art|pixelated|8-bit|16-bit",
    "自然田园": "farm simulator|farming|fishing|gardening|countryside",
    "动物伙伴": "cats?|dogs?|puppies|kittens?|capybaras?",
    "剧情叙事": "story-driven|story rich|story-rich|narrative-driven|interactive fiction|visual novel",
    "休闲治愈": "relaxing|cozy|wholesome|soothing",
    "赛博与蒸汽朋克": "cyberpunk|steampunk",
    "超现实": "surreal|psychedelic",
    "灵异怪谈": "supernatural|ghosts?|haunted|vampires?|occult",
    "手绘卡通": "hand-drawn|hand drawn|cartoon",
    "犯罪谍战": "mafia|gangsters?|criminals?|heist|espionage",
    "桌游棋牌": "card game|board game|tabletop|solitaire|mahjong|poker",
    "虚拟现实": "virtual reality|VR",
    "抽象极简": "abstract|minimalist",
    "海盗冒险": "pirates?",
    "黑客编程": "hacking|hackers?|programming",
    "音乐世界": "rhythm game|musical journey|music game",
}
PATTERN = re.compile(
    r"\b(?:" + "|".join(f"(?P<t{i}>{words})" for i, words in enumerate(TOPICS.values())) + r")\b", re.I
)


def topic_for(title, summary):
    m = PATTERN.search(title + " " + summary[:400])
    return list(TOPICS)[int(m.lastgroup[1:])] if m else ""


def series_index(credits):
    # Require two or more distinct titles and a shared studio or publisher.
    by_root = collections.defaultdict(dict)
    exact = collections.defaultdict(dict)
    split = re.compile(
        r"^(.*?)(?:\s+(?:[1-9]\d?|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII)(?:$|\s*[:–-])|:\s+|\s+[-–]\s+)"
    )
    for aid, (title, companies) in credits.items():
        title = " ".join(title.replace("®", "").replace("™", "").split())
        base = split.match(title)
        name = base.group(1).strip() if base else title
        if not 4 <= len(name) <= 60 or not any(c.isalpha() for c in name):
            continue
        for studio in companies:
            index = (name.casefold(), studio.casefold())
            (by_root if base else exact)[index][aid] = (name, title.casefold())
    result = {}
    for key, items in by_root.items():
        items.update(exact.get(key, {}))
        if len({t for n, t in items.values()}) >= 2:
            name = next(iter(items.values()))[0]
            for aid in items:
                result.setdefault(aid, name)
    return result


def build(rows, tag_data, out, version):
    table = {**ALIASES, **{t["name"].casefold(): t["tagid"] for t in tag_data}}
    chunks = collections.defaultdict(dict)
    credits = {}
    for (
        aid,
        title,
        date,
        genres,
        tags,
        features,
        developers,
        publishers,
        languages,
        audio,
        summary,
    ) in rows:
        if aid <= 0 or not title.strip() or re.search(r"\bplaytest\b", title, re.I):
            continue
        genre_ids = [GENRES[n.lower()] for n in genres if n.lower() in GENRES]
        if not genre_ids and genres:
            continue
        tag_ids = list(dict.fromkeys(table[t.casefold()] for t in tags if t.casefold() in table))[:20]
        feat = [FEATURES[f] for f in features if f in FEATURES]
        dev, pub = clean(developers), clean(publishers)
        if not any((genre_ids, tag_ids, feat, dev, pub)):
            continue
        year = re.search(r"\b(19\d\d|20\d\d)\b", date)
        lang = int(bool(languages))
        for i, code in enumerate(("Simplified Chinese", "Traditional Chinese")):
            if code in languages:
                lang |= 2 << i
            if code in audio:
                lang |= 8 << i
        topics = topic_for(title, summary or "") if not tag_ids else ""
        credits[aid] = (title, dev + pub)
        chunks[aid // 2000][aid] = [
            genre_ids,
            tag_ids,
            feat,
            dev,
            pub,
            int(year[1]) if year else 0,
            lang,
            topics,
            "",
        ]
    series = series_index(credits)
    for aid, name in series.items():
        chunks[aid // 2000][aid][-1] = name
    count = sum(map(len, chunks.values()))
    if count < 100000:
        raise ValueError("Unexpected format or incomplete dataset")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:

        def write(name, obj):
            z.writestr(
                zipfile.ZipInfo(name),
                json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(),
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )

        write(
            "index.json",
            dict(schema=1, count=count, source="fronkongames/steam-games-dataset", version=version),
        )
        for k in sorted(chunks):
            write(str(k), chunks[k])
    print(count, "AppIDs,", out.stat().st_size, "bytes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("tags", type=Path)
    cli.add_argument("version", type=int)
    args = cli.parse_args()
    with zipfile.ZipFile(args.archive) as z, z.open("games.json") as f:
        build(
            records(f), json.loads(args.tags.read_bytes()), Path("defaults/catalog.zip"), args.version
        )
