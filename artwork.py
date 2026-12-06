from __future__ import annotations

import hashlib
import html
import io
import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from launcher import DATA, read_json


try:
    from PIL import Image, ImageChops, ImageOps, ImageTk
except ImportError:
    sys.path.insert(0, str(Path(__file__).with_name("vendor")))
    from PIL import Image, ImageChops, ImageOps, ImageTk


ASSETS = Path(__file__).with_name("assets")
ART_CACHE = DATA / "gorseller"
STEAM_STORE = "https://store.steampowered.com"
STEAM_IMAGES = "https://shared.steamstatic.com/store_item_assets/steam/apps"
MAX_DOWNLOAD = 8 * 1024 * 1024


@dataclass(frozen=True)
class Artwork:
    appid: str = ""
    cover: Path | None = None
    hero: Path | None = None
    description: str = ""
    release: str = ""
    developers: tuple[str, ...] = ()
    genres: tuple[str, ...] = ()
    screenshots: tuple[Path, ...] = ()


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "OyunMerkezi/2.0"})
    with urllib.request.urlopen(request, timeout=5) as stream:
        data = stream.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError("Görsel boyutu sınırı aşıldı")
    return data


def get_json(path, params):
    url = STEAM_STORE + path + "?" + urllib.parse.urlencode(params)
    return json.loads(download(url))


def title_key(title):
    return re.sub(r"[^\w]+", "", title.replace("™", "").replace("®", "").casefold())


def appid_for(game):
    if game.platform == "Steam":
        return game.key.removeprefix("steam:")
    result = get_json("/api/storesearch/", {"term": game.title, "l": "english", "cc": "TR"})
    wanted = title_key(game.title)
    listings = result.get("items", [])
    match = next((item for item in listings if title_key(item.get("name", "")) == wanted), None)
    if match is None:
        # Some PC storefronts list the same base game with an edition suffix.
        editions = (" reloaded", " standard edition", " definitive edition", " complete edition")
        match = next((item for item in listings
                      if any(item.get("name", "").casefold().endswith(edition)
                             and title_key(item["name"][:-len(edition)]) == wanted
                             for edition in editions)), {})
    return str(match["id"]) if match.get("id") else ""


def metadata_file(game):
    key = hashlib.sha256(game.key.encode()).hexdigest()[:20]
    return ART_CACHE / (key + ".json")


def genre_names(data):
    return tuple(item["description"] for item in data.get("genres", []) if "description" in item)


def cached_genres(game):
    metadata = metadata_file(game)
    full = read_json(metadata, {}).get("data", {})
    if "genres" in full:
        return genre_names(full)
    partial = read_json(metadata.with_suffix(".genres.json"), {})
    return genre_names(partial) if "genres" in partial else None


def lookup_genres(game):
    cached = cached_genres(game)
    if cached is not None:
        return cached
    appid = appid_for(game)
    if not appid.isdecimal():
        return ()
    response = get_json("/api/appdetails", {
        "appids": appid, "l": "turkish", "cc": "TR", "filters": "genres",
    })
    entry = response.get(appid, {})
    if not entry.get("success"):
        return ()
    record = {"genres": (entry.get("data") or {}).get("genres", [])}
    ART_CACHE.mkdir(parents=True, exist_ok=True)
    metadata_file(game).with_suffix(".genres.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8",
    )
    return genre_names(record)


def fetch_image(urls, file):
    if file.is_file():
        return file
    for url in urls:
        if not url or not url.startswith("https://"):
            continue
        if urllib.parse.urlsplit(url).hostname not in {
            "shared.steamstatic.com", "shared.cloudflare.steamstatic.com",
            "cdn.akamai.steamstatic.com", "cdn.cloudflare.steamstatic.com",
            "steamcdn-a.akamaihd.net", "shared.akamai.steamstatic.com",
        }:
            continue
        pending = file.with_suffix(f".{uuid4().hex}.tmp")
        try:
            with Image.open(io.BytesIO(download(url))) as source:
                source.thumbnail((2000, 1200), Image.Resampling.LANCZOS)
                source.convert("RGB").save(pending, format="JPEG", quality=89)
            pending.replace(file)
            return file
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
        finally:
            pending.unlink(missing_ok=True)
    return None


def load(game):
    ART_CACHE.mkdir(parents=True, exist_ok=True)
    metadata = metadata_file(game)
    saved = read_json(metadata, {})
    try:
        appid = saved.get("appid") or appid_for(game)
    except (OSError, ValueError, KeyError, TypeError):
        return Artwork()
    if not appid.isdecimal():
        return Artwork()
    if "data" in saved:
        data = saved["data"]
    else:
        data = {}
        try:
            for language in ("turkish", "english"):
                response = get_json("/api/appdetails", {"appids": appid, "l": language, "cc": "TR"})
                data = response.get(appid, {}).get("data") or {}
                if data.get("short_description"):
                    break
        except (OSError, ValueError, TypeError):
            pass
        if data:
            metadata.write_text(json.dumps({"appid": appid, "data": data}, ensure_ascii=False), encoding="utf-8")

    base = f"{STEAM_IMAGES}/{appid}"
    screenshots = [item.get("path_full", "") for item in data.get("screenshots", [])]
    cover = fetch_image([base + "/library_600x900.jpg", data.get("header_image"), base + "/header.jpg"],
                        ART_CACHE / (appid + "-kapak.jpg"))
    hero = fetch_image([base + "/library_hero.jpg", *screenshots[:2], data.get("background_raw"),
                        data.get("header_image")], ART_CACHE / (appid + "-arka.jpg"))
    gallery = []
    for index, url in enumerate(screenshots[:3]):
        screenshot = fetch_image([url], ART_CACHE / f"{appid}-ekran-{index}.jpg")
        if screenshot:
            gallery.append(screenshot)
    description = html.unescape(re.sub(r"<[^>]+>", " ", data.get("short_description", "")))
    return Artwork(appid, cover, hero or cover, re.sub(r"\s+", " ", description).strip(),
                   data.get("release_date", {}).get("date", ""),
                   tuple(data.get("developers") or ()),
                   genre_names(data), tuple(gallery))


def fitted(path, size, focus=(0.5, 0.5)):
    with Image.open(path) as source:
        return ImageOps.fit(source.convert("RGB"), size, Image.Resampling.LANCZOS, centering=focus)


def dim(image, horizontal, vertical):
    width, height = image.size
    xs = Image.new("L", (width, 1))
    ys = Image.new("L", (1, height))
    xs.putdata([round(255 * horizontal(x / max(1, width - 1))) for x in range(width)])
    ys.putdata([round(255 * vertical(y / max(1, height - 1))) for y in range(height)])
    mask = ImageChops.lighter(xs.resize(image.size), ys.resize(image.size))
    return Image.composite(Image.new("RGB", image.size, "#090e1c"), image, mask)
