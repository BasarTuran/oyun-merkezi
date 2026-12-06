from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from launcher import Action, Game, steam_game


def public_json(url, params):
    request = urllib.request.Request(url + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": "OyunMerkezi/3.0", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=7) as response:
        return json.load(response)


def steam_free_games():
    data = public_json("https://store.steampowered.com/search/results/", {
        "start": 0, "count": 32, "infinite": 1, "category1": 998,
        "maxprice": "free", "l": "turkish", "cc": "TR",
    })
    games = []
    for row in re.findall(r"<a\b(.*?)</a>", data.get("results_html", ""), re.S | re.I):
        app = re.search(r'data-ds-appid="([0-9]+)"', row)
        title = re.search(r'<span class="title">(.*?)</span>', row, re.S)
        if app and title and 'platform_img win' in row and 'data-price-final="0"' in row:
            games.append(steam_game(app[1], html.unescape(title[1].strip())))
    if not games:
        raise ValueError("Steam ücretsiz oyun kaydı gelmedi")
    return games


def epic_offers():
    data = public_json("https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions",
                       {"locale": "tr-TR", "country": "TR", "allowCountries": "TR"})
    games = []
    for offer in data["data"]["Catalog"]["searchStore"]["elements"]:
        promotions = offer.get("promotions") or {}
        price = offer.get("price", {}).get("totalPrice", {})
        if (offer.get("offerType") not in {"BASE_GAME", "EDITION"}
                or not promotions.get("promotionalOffers") or price.get("discountPrice") != 0):
            continue
        title = offer.get("title", "").strip()
        mappings = (offer.get("catalogNs") or {}).get("mappings") or []
        slug = next((item.get("pageSlug") for item in mappings if item.get("pageSlug")), "")
        slug = slug or (offer.get("productSlug") or "").split("/")[0]
        if not title or not slug or not re.fullmatch(r"[a-zA-Z0-9_-]+", slug):
            continue
        link = "https://store.epicgames.com/tr/p/" + slug
        games.append(Game("catalog:epic:" + slug, title, "Epic", False, install=Action(link),
                          store_namespace=offer.get("namespace") or ""))
    return games


def available():
    games = {}
    unavailable = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [(name, pool.submit(provider))
                   for name, provider in (("Steam", steam_free_games), ("Epic", epic_offers))]
        for name, result in results:
            try:
                games.update((game.key, game) for game in result.result())
            except (OSError, ValueError, KeyError, TypeError):
                unavailable.append(name)
    return games, unavailable
