from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from catalog import public_json
from launcher import product_id


@dataclass(frozen=True)
class StoreDetails:
    source: str = ""
    summary: str = ""
    description: str = ""
    release: str = ""
    developers: tuple[str, ...] = ()
    publishers: tuple[str, ...] = ()
    genres: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    url: str = ""
    cover: str = ""
    hero: str = ""


def plain(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def title_key(title):
    return re.sub(r"[^\w]+", "", title.replace("™", "").replace("®", "").casefold())


def release_date(value):
    date = re.match(r"(\d{4})-(\d{2})-(\d{2})", value) if isinstance(value, str) else None
    if date and date[1] not in {"0001", "9999"}:
        return f"{date[3]}.{date[2]}.{date[1]}"
    return ""


def values(items):
    return tuple(dict.fromkeys(text for value in items if (text := plain(value))))


def steam(appid, data):
    feature_labels = {2: "Tek oyunculu", 1: "Çok oyunculu", 9: "Eşli oyun", 36: "Çevrimiçi PvP",
                      38: "Çevrimiçi eşli oyun", 28: "Tam kumanda desteği", 18: "Kısmi kumanda desteği"}
    feature_ids = {item.get("id") for item in data.get("categories") or []}
    summary = plain(data.get("short_description"))
    return StoreDetails(
        source="Steam" if data else "",
        summary=summary,
        description=plain(data.get("about_the_game") or data.get("detailed_description")) or summary,
        release=plain(data.get("release_date", {}).get("date")),
        developers=values(data.get("developers") or []),
        publishers=values(data.get("publishers") or []),
        genres=values(item.get("description") for item in data.get("genres") or []),
        features=tuple(name for key, name in feature_labels.items() if key in feature_ids),
        url=f"https://store.steampowered.com/app/{appid}/" if appid else "",
    )


def epic(game):
    namespace = game.store_namespace
    argument = "namespace:" + json.dumps(namespace) if namespace else "keywords:" + json.dumps(game.title)
    fields = ("title description seller { name } releaseDate productSlug offerType "
              "keyImages { type url } catalogNs { mappings { pageSlug pageType } } "
              "customAttributes { key value }")
    query = ('query { Catalog { searchStore(' + argument + ', country:"TR", locale:"tr", count:12)'
             ' { elements { ' + fields + ' } } } }')
    response = public_json("https://store.epicgames.com/graphql", {"query": query})
    offers = response["data"]["Catalog"]["searchStore"]["elements"]
    candidates = [offer for offer in offers if offer.get("offerType") in {"BASE_GAME", "EDITION"}]
    wanted = title_key(game.title)
    exact = next((offer for offer in candidates if title_key(offer.get("title", "")) == wanted), None)
    base = next((offer for offer in candidates if offer.get("offerType") == "BASE_GAME"), None)
    item = exact or (base if namespace else None)
    if not item:
        return StoreDetails()
    attrs = {entry.get("key"): entry.get("value") for entry in item.get("customAttributes") or []}
    mappings = (item.get("catalogNs") or {}).get("mappings") or []
    slug = next((entry["pageSlug"] for entry in mappings
                 if entry.get("pageType") == "productHome" and entry.get("pageSlug")),
                (item.get("productSlug") or "").split("/")[0])
    if not re.fullmatch(r"[A-Za-z0-9_-]+", slug):
        slug = ""
    images = {entry.get("type"): entry.get("url") for entry in reversed(item.get("keyImages") or [])}
    summary = plain(item.get("description"))
    return StoreDetails(
        "Epic Games Store", summary, summary, release_date(item.get("releaseDate")),
        developers=values([attrs.get("developerName")]),
        publishers=values([attrs.get("publisherName") or (item.get("seller") or {}).get("name")]),
        url="https://store.epicgames.com/tr/p/" + slug if slug else "",
        cover=images.get("OfferImageTall") or "",
        hero=images.get("OfferImageWide") or images.get("GalleryImage") or images.get("featuredMedia") or "",
    )


def xbox(game):
    target = game.install.target if game.install else ""
    ids = parse_qs(urlsplit(target).query)
    store_id = ids.get("ProductId", [""])[0]
    if not product_id(store_id):
        return StoreDetails()
    data = public_json("https://displaycatalog.mp.microsoft.com/v7.0/products", {
        "bigIds": store_id, "market": "TR", "languages": "tr-tr",
    })
    item = next((product for product in data["Products"] if product.get("ProductId") == store_id), None)
    if item is None:
        return StoreDetails()
    properties = item.get("Properties") or {}
    market = next(iter(item.get("MarketProperties") or []), {})
    local = next(iter(item.get("LocalizedProperties") or []), {})
    summary = plain(local.get("ShortDescription"))
    description = plain(local.get("ProductDescription")) or summary
    return StoreDetails(
        "Microsoft Store", summary or description, description, release_date(market.get("OriginalReleaseDate")),
        developers=values([local.get("DeveloperName")]), publishers=values([local.get("PublisherName")]),
        genres=values(properties.get("Categories") or [properties.get("Category")]),
        url="https://apps.microsoft.com/detail/" + store_id,
    )


def gog(game):
    ident = game.key.removeprefix("gog:")
    if not ident.isdecimal():
        return StoreDetails()
    data = public_json("https://api.gog.com/products/" + ident, {"expand": "description"})
    description = data.get("description") or {}
    summary = plain(description.get("lead"))
    full = plain(description.get("full")) or summary
    url = (data.get("links") or {}).get("product_card", "")
    return StoreDetails("GOG", summary or full, full, release_date(data.get("release_date")),
                        url=url if url.startswith("https://www.gog.com/game/") else "")


NATIVE_STORES = {"Epic": epic, "Xbox": xbox, "GOG": gog}
