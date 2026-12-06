from __future__ import annotations

import hashlib
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from launcher import DATA, read_json
from store_details import NATIVE_STORES, StoreDetails, steam, title_key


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
    details: StoreDetails = StoreDetails()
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
    native = read_json(metadata.with_suffix(".store.json"), {})
    if native.get("genres"):
        return tuple(native["genres"])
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
            "cdn1.epicgames.com", "cdn2.epicgames.com", "cdn2.unrealengine.com",
            "cdn1.unrealengine.com", "static-assets-prod.epicgames.com",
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


def save_json(path, data):
    pending = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def native_details(game, metadata):
    provider = NATIVE_STORES.get(game.platform)
    if not provider:
        return StoreDetails()
    path = metadata.with_suffix(".store.json")
    record = read_json(path, {})
    saved = StoreDetails(**record) if record else StoreDetails()
    if record and time.time() - path.stat().st_mtime < 7*24*60*60:
        return saved
    try:
        details = provider(game)
        if details.source:
            save_json(path, asdict(details))
            return details
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return saved


def steam_record(game, metadata):
    saved = read_json(metadata, {})
    try:
        appid = saved.get("appid") or appid_for(game)
    except (OSError, ValueError, KeyError, TypeError):
        return "", {}
    if not appid.isdecimal():
        return "", {}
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
            save_json(metadata, {"appid": appid, "data": data})
    return appid, data


def load(game, publish=None):
    ART_CACHE.mkdir(parents=True, exist_ok=True)
    metadata = metadata_file(game)
    native = native_details(game, metadata)
    if publish and native.source:
        publish(Artwork(details=native, genres=tuple(native.genres)))
    appid, data = steam_record(game, metadata)
    details = native if native.source else steam(appid, data)
    genres = tuple(native.genres) or genre_names(data)
    if publish and not native.source and details.source:
        publish(Artwork(appid=appid, details=details, genres=genres))

    if not appid:
        cover = fetch_image([native.cover], ART_CACHE / f"{metadata.stem}-magaza-kapak.jpg")
        hero = fetch_image([native.hero], ART_CACHE / f"{metadata.stem}-magaza-arka.jpg")
        return Artwork(cover=cover, hero=hero or cover, details=details, genres=genres)

    base = f"{STEAM_IMAGES}/{appid}"
    screenshots = [item.get("path_full", "") for item in data.get("screenshots", [])]
    cover = fetch_image([base + "/library_600x900.jpg", native.cover, data.get("header_image"), base + "/header.jpg"],
                        ART_CACHE / (appid + "-kapak.jpg"))
    hero = fetch_image([base + "/library_hero.jpg", *screenshots[:2], data.get("background_raw"),
                        native.hero, data.get("header_image")], ART_CACHE / (appid + "-arka.jpg"))
    gallery = []
    for index, url in enumerate(screenshots[:3]):
        screenshot = fetch_image([url], ART_CACHE / f"{appid}-ekran-{index}.jpg")
        if screenshot:
            gallery.append(screenshot)
    return Artwork(appid, cover, hero or cover, details, genres, tuple(gallery))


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
