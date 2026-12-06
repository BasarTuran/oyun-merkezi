from __future__ import annotations

import argparse
import ctypes
import queue
import re
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import quote, urlsplit
from uuid import uuid4

import artwork
import catalog
from console_view import ConsoleView
from launcher import (Action, DATA, discover, legendary_path, platform_actions,
                      product_id, read_json, write_settings)


BG, PANEL, TEXT = "#0c1424", "#172439", "#edf6ff"
MUTED, ACCENT = "#a6b4cf", "#8ed8ff"
PLATFORMS = ("Tümü", "Steam", "Epic", "Xbox", "GOG", "Ubisoft", "Yerel")
STATUSES = ("Hepsi", "Favoriler")
HOME = "Ana ekran"
SECTIONS = (HOME, "Kütüphane", "Kurulabilir", "Mağaza")
HOME_LIMIT = 4
FOCUS_ROWS = ("toolbar", "sections", "filters", "games")
UNCATEGORIZED = "Tür bilgisi yok"
PENDING_GENRE = "Tür aranıyor"
GENRE_LABELS = {
    "action": "Aksiyon", "adventure": "Macera", "casual": "Basit Eğlence",
    "indie": "Bağımsız", "bagimsiz yapim": "Bağımsız", "massively multiplayer": "Çok Oyunculu",
    "racing": "Yarış", "simulation": "Simülasyon", "sports": "Spor", "strategy": "Strateji",
    "role-playing": "Rol Yapma", "rpg": "Rol Yapma", "ryo": "Rol Yapma",
}
STORE_LABELS = {"free to play", "oynamasi ucretsiz", "early access", "erken erisim"}


def short(text, count):
    return text if len(text) <= count else text[:count-1].rstrip() + "…"


def folded(text):
    return text.translate(str.maketrans({"I": "ı", "İ": "i"})).casefold().replace("ı", "i")


def group_genres(genres):
    labels = {}
    for genre in genres:
        name = genre.strip()
        key = folded(name).translate(str.maketrans("çğöşü", "cgosu"))
        if name and key not in STORE_LABELS:
            labels[key] = GENRE_LABELS.get(key, name)
    return tuple(dict.fromkeys(labels.values())) or (UNCATEGORIZED,)


def label(parent, text, size=11, fg=TEXT, bg=BG, bold=False):
    return tk.Label(parent, text=text, fg=fg, bg=bg, anchor="w",
                    font=("Segoe UI", size, "bold" if bold else "normal"))


def button(parent, text, command, *, primary=False):
    return tk.Button(
        parent, text=text, command=command, cursor="hand2", relief="flat",
        background=ACCENT if primary else PANEL, foreground=BG if primary else TEXT,
        activebackground="#ffe0aa" if primary else "#353a50",
        activeforeground=BG if primary else TEXT, disabledforeground=MUTED,
        padx=13, pady=6, font=("Segoe UI", 10, "bold"), borderwidth=0,
        highlightthickness=0,
    )


class XGamepad(ctypes.Structure):
    _fields_ = [("buttons", ctypes.c_ushort), ("lt", ctypes.c_ubyte),
                ("rt", ctypes.c_ubyte), ("x", ctypes.c_short), ("y", ctypes.c_short),
                ("rx", ctypes.c_short), ("ry", ctypes.c_short)]


class XState(ctypes.Structure):
    _fields_ = [("packet", ctypes.c_ulong), ("pad", XGamepad)]


class Controller:
    def __init__(self):
        self.read = None
        for library in ("xinput1_4.dll", "xinput9_1_0.dll"):
            try:
                self.read = ctypes.WinDLL(library).XInputGetState
                self.read.argtypes = [ctypes.c_uint, ctypes.POINTER(XState)]
                self.read.restype = ctypes.c_uint
                break
            except OSError:
                continue
        self.held = set()
        self.motion = ""
        self.next_move = 0

    def poll(self):
        if self.read is None:
            return set()
        state = XState()
        for index in range(4):
            if self.read(index, ctypes.byref(state)) == 0:
                break
        else:
            state = XState()
        pad = state.pad
        masks = {0x1000: "select", 0x2000: "back", 0x4000: "favorite", 0x8000: "details",
                 0x0100: "prev_section", 0x0200: "next_section", 0x0010: "menu", 0x0020: "status",
                 0x0001: "up", 0x0002: "down", 0x0004: "left", 0x0008: "right"}
        held = {name for mask, name in masks.items() if mask & pad.buttons}
        if pad.lt >= 100:
            held.add("prev_platform")
        if pad.rt >= 100:
            held.add("next_platform")
        if max(abs(pad.x), abs(pad.y)) > 17500:
            if abs(pad.x) > abs(pad.y):
                held.add("right" if pad.x > 0 else "left")
            else:
                held.add("up" if pad.y > 0 else "down")
        events = held - self.held
        self.held = held
        move = next((name for name in ("left", "right", "up", "down") if name in held), "")
        now = time.monotonic()
        if move != self.motion:
            self.motion, self.next_move = move, now + 0.36
        elif move and now >= self.next_move:
            events.add(move)
            self.next_move = now + 0.13
        return events


class Library:
    def __init__(self, root, fullscreen):
        self.root = root
        self.fullscreen = fullscreen
        self.settings = read_json(DATA / "ayarlar.json", {})
        self.games, self.visible = {}, []
        self.index = 0
        self.accounts = {}
        self.platform, self.status = "Tümü", "Hepsi"
        self.platform_counts = {}
        self.section = SECTIONS[0]
        self.group_mode = "Tür" if self.settings.get("group_mode") == "Tür" else "Platform"
        self.groups = {}
        self.group = ""
        self.genres = {}
        self.checked_genre_cache = set()
        self.genre_queue = []
        self.genre_results = queue.SimpleQueue()
        self.genre_busy = False
        self.next_genre_lookup = 0
        self.focus_row = "games"
        self.focus_keys = {"toolbar": "close", "sections": "section:" + HOME,
                           "filters": "browse-groups", "platforms": "sidebar:Steam", "games": ""}
        self.overlay = ""
        self.overlay_index = 0
        self.overlay_stack = []
        self.detail_game = None
        self.screenshot_index = 0
        self.search_shown = False
        self.discover_games = {}
        self.catalog_results = queue.SimpleQueue()
        self.catalog_loading = False
        self.catalog_loaded = False
        self.catalog_errors = []
        self.controller = Controller()
        self.results = queue.SimpleQueue()
        self.scanning = False
        self.pending_refresh = False
        self.dialog = None
        self.dialog_back = None
        self.dialog_controller = None

        root.title("Oyun Merkezi")
        root.configure(bg=BG)
        root.minsize(720, 545)
        root.geometry("1180x820")
        root.attributes("-fullscreen", fullscreen)
        self.build()
        root.bind("<F5>", lambda _: self.refresh())
        root.bind("<F2>", lambda _: self.details())
        root.bind("<F10>", lambda _: self.quick_menu())
        root.bind("<F11>", lambda _: self.toggle_fullscreen())
        root.bind("<Prior>", lambda _: self.shift_group(-1))
        root.bind("<Next>", lambda _: self.shift_group(1))
        root.bind("<Escape>", lambda _: self.escape())
        root.bind("<Control-f>", lambda _: self.open_search())
        for direction in ("left", "right", "up", "down"):
            root.bind(f"<{direction.title()}>",
                      lambda event, direction=direction: self.keyboard_move(event, direction))
        root.bind("<Return>", self.keyboard_activate)
        root.bind("<Destroy>", self.on_destroy)
        root.after(75, self.poll)
        root.after(120, self.initial_refresh)
        root.after(35000, self.periodic_refresh)

    def build(self):
        self.search = tk.StringVar()
        self.view = ConsoleView(self, SECTIONS)
        self.search_entry = self.view.search
        self.search.trace_add("write", lambda *_: self.apply_filter())
        self.view.set_note("Kütüphane hazırlanıyor…")
        self.apply_filter()

    def selected(self):
        return self.visible[self.index] if self.visible else None

    def on_destroy(self, event):
        if event.widget is self.root:
            self.view.pool.shutdown(wait=False, cancel_futures=True)

    def save(self):
        try:
            write_settings(self.settings)
            return True
        except OSError as error:
            messagebox.showerror("Ayarlar kaydedilemedi", str(error), parent=self.dialog or self.root)
            return False

    def initial_refresh(self):
        self.refresh(False)
        self.pending_refresh = bool(self.settings.get("steam_key") or self.settings.get("legendary_online"))

    def refresh(self, online=True):
        if online and self.section == "Mağaza":
            self.refresh_catalog()
        if self.scanning:
            self.pending_refresh |= online
            return
        self.scanning = True
        if online or not self.games:
            self.view.set_note("Oyunlar taranıyor…")
        settings = dict(self.settings)
        accounts = self.accounts

        def run():
            try:
                self.results.put(discover(settings, online, accounts))
            except Exception:
                self.results.put((None, ["Kütüphane okunamadı. Ayarları kontrol et."], accounts))

        threading.Thread(target=run, daemon=True).start()

    def periodic_refresh(self):
        if not self.scanning:
            self.refresh(False)
        self.root.after(35000, self.periodic_refresh)

    def refresh_catalog(self):
        if self.catalog_loading:
            return
        self.catalog_loading = True

        def run():
            self.catalog_results.put(catalog.available())

        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        self.view.tick()
        self.poll_genres()
        try:
            items, errors = self.catalog_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.catalog_loading = False
            self.catalog_loaded = True
            self.catalog_errors = errors
            if "Steam" in errors or "Epic" in errors:
                items.update((key, game) for key, game in self.discover_games.items()
                             if game.platform in errors)
            self.discover_games = items
            if self.section == "Mağaza":
                selected = self.selected()
                self.apply_filter(selected.key if selected else None)
        try:
            games, errors, accounts = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.scanning = False
            if games is not None:
                selected = self.selected()
                self.accounts = accounts
                self.games = games
                self.apply_filter(selected.key if selected else None)
            status = "  ·  ".join(errors) if errors else f"{sum(g.installed for g in self.games.values())} yüklü oyun"
            self.view.set_note(short(status, max(80, self.root.winfo_width() // 7)))
            if self.pending_refresh:
                self.pending_refresh = False
                self.refresh()
        events = self.controller.poll()
        if events and self.root.focus_displayof() is not None:
            self.handle_controller(events)
        self.root.after(75, self.poll)

    def poll_genres(self):
        try:
            key, genres = self.genre_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.genres[key] = genres
            self.genre_busy = False
            if self.group_mode == "Tür":
                selected = self.selected()
                self.apply_filter(selected.key if selected else None)
        if (self.group_mode != "Tür" or self.genre_busy or not self.genre_queue
                or time.monotonic() < self.next_genre_lookup):
            return
        game = self.genre_queue.pop(0)
        self.genre_busy = True
        self.next_genre_lookup = time.monotonic() + 1.5

        def lookup():
            try:
                names = artwork.lookup_genres(game)
            except (OSError, ValueError, KeyError, TypeError):
                names = ()
            self.genre_results.put((game.key, names))

        threading.Thread(target=lookup, daemon=True).start()

    def handle_controller(self, events):
        if self.dialog:
            if "back" in events and self.dialog_back:
                self.dialog_back()
            elif self.dialog_controller:
                self.dialog_controller(events)
            return
        if "menu" in events:
            self.quick_menu()
            return
        if self.overlay:
            if "back" in events:
                self.back_overlay()
                return
            for direction in ("up", "down", "left", "right"):
                if direction in events:
                    self.navigate(direction)
                    break
            if "select" in events:
                self.activate_focus()
            return
        for direction in ("up", "down", "left", "right"):
            if direction in events:
                self.navigate(direction)
                break
        if "select" in events:
            self.activate_focus()
        if "favorite" in events and self.focus_row == "games":
            self.favorite()
        if "details" in events and self.focus_row == "games":
            self.details()
        if "back" in events:
            if self.focus_row == "games":
                self.escape()
            else:
                self.focus_row = "games"
                self.view.draw()
        if "prev_section" in events:
            self.shift_section(-1)
        if "next_section" in events:
            self.shift_section(1)
        if "prev_platform" in events:
            self.shift_platform(-1)
        if "next_platform" in events:
            self.shift_platform(1)
        if "status" in events:
            self.show_overlay("filters")

    def apply_filter(self, keep=None):
        term = folded(self.search.get().strip())
        favorites = self.settings.get("favorites", [])
        if self.section == HOME:
            self.update_home(keep, favorites)
            return
        if self.section == "Mağaza":
            known = {(game.platform, folded(game.title)) for game in self.games.values()}
            pool = (game for game in self.discover_games.values()
                    if game.key not in self.games and (game.platform, folded(game.title)) not in known)
        elif self.section == "Kurulabilir":
            pool = (game for game in self.games.values() if not game.installed and game.install)
        else:
            pool = (game for game in self.games.values()
                    if game.installed or (game.key.startswith("manual:") and not game.install))
        self.platform_counts = {}
        games = []
        for game in pool:
            if not ((self.status == "Hepsi" or game.key in favorites) and term in folded(game.title)):
                continue
            self.platform_counts[game.platform] = self.platform_counts.get(game.platform, 0) + 1
            if self.platform == "Tümü" or game.platform == self.platform:
                games.append(game)
        if self.section != "Mağaza":
            games.sort(key=lambda game: (not game.installed, folded(game.title), game.platform))
        self.build_groups(games)
        if self.group not in self.groups:
            self.group = next((name for name, members in self.groups.items()
                               if any(game.key == keep for game in members)), next(iter(self.groups), ""))
        self.visible = self.groups.get(self.group, [])
        self.index = next((index for index, game in enumerate(self.visible) if game.key == keep), 0)
        self.view.draw()

    def update_home(self, keep, favorites):
        installed = [game for game in self.games.values() if game.installed]
        self.platform_counts = {}
        for game in installed:
            self.platform_counts[game.platform] = self.platform_counts.get(game.platform, 0)+1
        recent = {key: rank for rank, key in enumerate(self.settings.get("recent_games", []))}
        available = (game for game in installed if self.status == "Hepsi" or game.key in favorites)
        self.visible = sorted(available, key=lambda game: (
            recent.get(game.key, HOME_LIMIT+8), game.key not in favorites, folded(game.title),
        ))[:HOME_LIMIT]
        self.groups = {}
        self.genre_queue = []
        self.group = ""
        self.index = next((i for i, game in enumerate(self.visible) if game.key == keep), 0)
        self.view.draw()

    def build_groups(self, games):
        groups = {}
        self.genre_queue = []
        for game in games:
            if self.group_mode == "Platform":
                names = (game.platform,)
            else:
                if game.key not in self.checked_genre_cache:
                    self.checked_genre_cache.add(game.key)
                    cached = artwork.cached_genres(game)
                    if cached is not None:
                        self.genres[game.key] = cached
                if game.key not in self.genres:
                    info = self.view.art.get(game.key)
                    if info and info.genres:
                        self.genres[game.key] = info.genres
                    else:
                        self.genre_queue.append(game)
                names = (group_genres(self.genres[game.key]) if game.key in self.genres
                         else (PENDING_GENRE,))
            for name in names:
                groups.setdefault(name, []).append(game)
        if self.group_mode == "Platform":
            self.groups = {name: groups[name] for name in PLATFORMS if name in groups}
        else:
            order = sorted(groups, key=lambda name: (name in {UNCATEGORIZED, PENDING_GENRE}, folded(name)))
            self.groups = {name: groups[name] for name in order}

    def select_group(self, name):
        if name in self.groups and name != self.group:
            self.group = name
            self.visible = self.groups[name]
            self.index = 0
            self.view.grid_top_row = 0
            self.view.draw()

    def shift_group(self, step):
        names = list(self.groups)
        if len(names) > 1:
            self.focus_row = "games"
            self.select_group(names[(names.index(self.group)+step) % len(names)])

    def active_platform(self):
        if self.section == HOME:
            game = self.selected()
            return game.platform if game else "Tümü"
        if self.platform != "Tümü":
            return self.platform
        if self.group_mode == "Platform" and self.group:
            return self.group
        return self.platform

    def sidebar_platforms(self):
        return PLATFORMS if self.group_mode == "Tür" else PLATFORMS[1:]

    def quick_platforms(self):
        current = self.active_platform()
        return [name for name in PLATFORMS
                if (self.platform_counts.get(name) or (name == current and name != "Tümü")
                    or (name == "Tümü" and self.group_mode == "Tür"))]

    def switch_platform(self, platform):
        if self.section == HOME:
            self.select_section("Kütüphane")
        if self.platform != platform or self.active_platform() != platform:
            self.platform = platform
            self.group = ""
            self.view.grid_top_row = 0
            self.focus_keys["platforms"] = "sidebar:" + platform
            self.apply_filter()

    def shift_platform(self, step):
        names = self.quick_platforms()
        if len(names) > 1:
            current = self.active_platform()
            index = names.index(current) if current in names else -1
            self.focus_row = "games"
            self.switch_platform(names[(index+step) % len(names)])

    def toggle_group_mode(self):
        selected = self.selected()
        self.group_mode = "Tür" if self.group_mode == "Platform" else "Platform"
        self.settings["group_mode"] = self.group_mode
        self.group = ""
        self.save()
        self.apply_filter(selected.key if selected else None)

    def choose(self, index):
        if not self.visible:
            return
        index = min(len(self.visible)-1, max(0, index))
        if index != self.index:
            self.index = index
            self.view.draw()

    def scroll_games(self, step):
        if not self.visible or self.overlay:
            return
        cols = self.view.grid_columns
        row = self.index // cols
        last_row = (len(self.visible)-1) // cols
        next_row = min(last_row, max(0, row+step))
        if next_row != row:
            self.focus_row = "games"
            self.choose(next_row*cols + self.index % cols)

    def focus_platforms(self):
        if self.section == HOME:
            self.show_overlay("platform-switch")
            return
        self.focus_row = "platforms"
        self.focus_keys["platforms"] = "sidebar:" + self.active_platform()
        self.view.draw()

    def navigate(self, direction):
        if self.overlay:
            if self.overlay == "details" and direction in ("left", "right"):
                self.step_screenshot(-1 if direction == "left" else 1)
                return
            items = self.overlay_items()
            if items:
                step = -1 if direction in ("up", "left") else 1
                if self.overlay == "menu" and direction in ("up", "down"):
                    cols = self.view.menu_columns
                    index = self.overlay_index+step*cols
                    if 0 <= index < len(items):
                        self.overlay_index = index
                    elif step > 0 and index//cols == (len(items)-1)//cols:
                        self.overlay_index = len(items)-1
                else:
                    self.overlay_index = (self.overlay_index+step) % len(items)
                self.view.draw()
            return
        if self.focus_row == "platforms":
            if direction == "right":
                self.focus_row = "games"
            elif direction in ("up", "down"):
                options = self.view.focus_options.get("platforms", ())
                if not options:
                    return
                current = self.focus_keys["platforms"]
                index = options.index(current) if current in options else 0
                if direction == "up" and index == 0:
                    self.focus_row = "sections"
                else:
                    step = -1 if direction == "up" else 1
                    self.focus_keys["platforms"] = options[min(len(options)-1, index+step)]
            self.view.draw()
            return
        if self.focus_row == "games":
            cols = self.view.grid_columns
            if direction == "left" and (not self.visible or self.index % cols == 0):
                self.focus_platforms()
                return
            if self.visible:
                if direction == "down" or (direction == "up" and self.index >= cols):
                    self.scroll_games(1 if direction == "down" else -1)
                    return
                if direction in ("left", "right"):
                    if direction == "left" or self.index % cols < cols-1:
                        self.choose(self.index + (-1 if direction == "left" else 1))
                    return
        if direction in ("up", "down"):
            row = FOCUS_ROWS.index(self.focus_row)
            self.focus_row = FOCUS_ROWS[max(0, min(len(FOCUS_ROWS)-1, row+(-1 if direction == "up" else 1)))]
            self.view.draw()
            return
        step = -1 if direction == "left" else 1
        keys = self.view.focus_options.get(self.focus_row, [])
        if keys:
            current = self.focus_keys[self.focus_row]
            index = keys.index(current) if current in keys else 0
            self.focus_keys[self.focus_row] = keys[(index+step) % len(keys)]
            self.view.draw()

    def activate_focus(self):
        if self.overlay:
            self.use_overlay_item(self.overlay_index)
            return
        if self.focus_row == "games" and self.visible:
            self.activate()
            return
        keys = self.view.focus_options.get(self.focus_row, [])
        if keys:
            key = self.focus_keys[self.focus_row]
            action = self.view.actions.get(key if key in keys else keys[0])
            if action:
                action()

    def keyboard_move(self, event, direction):
        if not isinstance(event.widget, (tk.Entry, tk.Button)):
            self.navigate(direction)
            return "break"

    def keyboard_activate(self, event):
        if not isinstance(event.widget, (tk.Entry, tk.Button)):
            self.activate_focus()
            return "break"

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)

    def minimize(self):
        self.root.iconify()

    def open_search(self):
        if self.section == HOME:
            self.select_section("Kütüphane")
        self.search_shown = True
        self.view.draw()
        self.search_entry.focus_set()

    def show_overlay(self, name):
        if self.overlay and self.overlay != name:
            self.overlay_stack.append((self.overlay, self.overlay_index))
        self.overlay = name
        self.overlay_index = 0
        if name == "platforms":
            self.overlay_index = PLATFORMS.index(self.platform)
        elif name == "platform-switch":
            self.overlay_index = PLATFORMS.index(self.active_platform())
        elif name == "groups" and self.group in self.groups:
            self.overlay_index = list(self.groups).index(self.group)
        self.view.canvas.focus_set()
        self.view.draw()

    def back_overlay(self):
        if self.overlay_stack:
            self.overlay, self.overlay_index = self.overlay_stack.pop()
        else:
            self.overlay = ""
            self.overlay_index = 0
        self.view.draw()

    def quick_menu(self):
        if self.overlay == "menu":
            self.back_overlay()
        else:
            self.show_overlay("menu")

    def leave_overlay(self, action):
        self.overlay = ""
        self.overlay_stack.clear()
        self.view.draw()
        action()

    def use_overlay_item(self, index):
        items = self.overlay_items()
        if 0 <= index < len(items):
            self.overlay_index = index
            items[index][2]()

    def pick_platform(self, platform):
        self.select_platform(platform)
        self.back_overlay()

    def overlay_items(self):
        if self.overlay == "menu":
            return (
                ("Kütüphane", "", lambda: self.leave_overlay(lambda: self.select_section("Kütüphane"))),
                ("Platform değiştir", self.active_platform(), lambda: self.show_overlay("platform-switch")),
                ("Filtreler ve gruplama", "", lambda: self.show_overlay("filters")),
                ("Platform ayarları", "", lambda: self.leave_overlay(self.settings_dialog)),
                ("Oyun ekle", "", lambda: self.leave_overlay(self.add_dialog)),
                ("Kütüphaneyi yenile", "", lambda: self.leave_overlay(self.refresh)),
                ("Ekran modu", "Tam ekran" if self.fullscreen else "Pencere", self.toggle_fullscreen),
                ("Tuş simgeleri", self.settings.get("pad_icons", "Xbox"), self.toggle_pad_icons),
                ("Küçült", "", lambda: self.leave_overlay(self.minimize)),
                ("Oyun Merkezi’ni kapat", "", self.root.destroy),
            )
        if self.overlay == "filters":
            return (
                ("Gruplama", "Platforma göre" if self.group_mode == "Platform" else "Türe göre",
                 self.toggle_group_mode),
                ("Platform", self.platform, lambda: self.show_overlay("platforms")),
                ("Oyunlar", self.status, self.cycle_status),
            )
        if self.overlay == "platforms":
            return tuple((name, "Seçili" if name == self.platform else "",
                          lambda name=name: self.pick_platform(name))
                         for name in PLATFORMS)
        if self.overlay == "platform-switch":
            return tuple((name, f"{self.platform_counts[name]} oyun" if name in self.platform_counts else "",
                          lambda name=name: self.leave_overlay(lambda: self.switch_platform(name)))
                         for name in PLATFORMS)
        if self.overlay == "groups":
            return tuple((name, f"{len(games)} oyun",
                          lambda name=name: self.leave_overlay(lambda: self.select_group(name)))
                         for name, games in self.groups.items())
        if self.overlay == "details":
            game = self.detail_game
            if not game:
                return ()
            action = game.play if game.installed else game.install
            info = self.view.art.get(game.key)
            choices = []
            if action:
                choices.append((self.game_action_label(game), "", lambda: self.run_game(game)))
            if game.folder:
                choices.append(("Klasörü aç", "", lambda: self.open(Action(game.folder), "Oyun klasörü açıldı.")))
            details = info.details if info else None
            if details and details.url:
                name = {"Steam": "Steam mağazası", "Epic Games Store": "Epic mağazası",
                        "Microsoft Store": "Microsoft Store", "GOG": "GOG mağazası"}.get(details.source, "Mağaza")
                choices.append((name, "", lambda: webbrowser.open(details.url)))
            if game.platform == "Epic" and (not details or details.source != "Epic Games Store" or not details.url):
                choices.append(("Epic’te ara", "",
                                lambda: webbrowser.open("https://store.epicgames.com/browse?q="+quote(game.title))))
            if any(item["key"] == game.key for item in self.settings.get("manual", [])):
                choices.append(("Kaydı kaldır", "", lambda: self.leave_overlay(self.remove_manual)))
            return choices
        return ()

    def details(self):
        game = self.selected()
        if game:
            self.detail_game = game
            self.screenshot_index = 0
            self.view.request(game)
            self.show_overlay("details")

    def screenshots(self):
        info = self.view.art.get(self.detail_game.key) if self.detail_game else None
        if not info:
            return ()
        return info.screenshots or ((info.hero,) if info.hero else ())

    def step_screenshot(self, step):
        gallery = self.screenshots()
        if gallery:
            self.screenshot_index = (self.screenshot_index+step) % len(gallery)
            self.view.draw()

    def escape(self):
        if self.overlay:
            self.back_overlay()
        elif self.search_shown or self.search.get():
            self.search_shown = False
            self.search.set("")
            self.view.canvas.focus_set()
        elif self.platform != "Tümü" or self.status != "Hepsi":
            self.platform, self.status = "Tümü", "Hepsi"
            self.focus_keys["filters"] = "browse-groups"
            self.apply_filter()
        elif self.section != SECTIONS[0]:
            self.select_section(SECTIONS[0])
        elif self.fullscreen:
            self.toggle_fullscreen()

    def select_section(self, section):
        if section != self.section:
            self.section = section
            self.platform, self.status = "Tümü", "Hepsi"
            self.group = ""
            self.view.grid_top_row = 0
            self.focus_keys["sections"] = "section:" + section
            self.focus_keys["filters"] = "browse-groups"
            self.focus_keys["games"] = ""
            if section == "Mağaza" and not self.catalog_loaded:
                self.refresh_catalog()
            self.apply_filter()

    def shift_section(self, step):
        self.focus_row = "games"
        self.select_section(SECTIONS[(SECTIONS.index(self.section)+step) % len(SECTIONS)])

    def select_platform(self, platform):
        self.switch_platform(platform)

    def cycle_status(self):
        self.status = STATUSES[(STATUSES.index(self.status)+1) % len(STATUSES)]
        self.apply_filter()

    def toggle_pad_icons(self):
        current = self.settings.get("pad_icons", "Xbox")
        self.settings["pad_icons"] = "PlayStation" if current == "Xbox" else "Xbox"
        self.save()
        self.view.draw()

    def is_favorite(self, game):
        return game.key in self.settings.get("favorites", [])

    def favorite(self):
        game = self.selected()
        if game is None:
            return
        favorites = self.settings.setdefault("favorites", [])
        if game.key in favorites:
            favorites.remove(game.key)
        else:
            favorites.append(game.key)
        self.save()
        self.apply_filter(game.key)

    def open(self, action, message):
        try:
            action.open()
            self.view.set_note(message)
            return True
        except OSError as error:
            messagebox.showerror("Açılamadı", f"İlgili başlatıcıyı veya dosya yolunu kontrol et.\n\n{error}",
                                 parent=self.dialog or self.root)
            return False

    def activate(self):
        game = self.selected()
        if game:
            self.run_game(game)

    def run_game(self, game):
        action = game.play if game.installed else game.install
        if action and self.open(action, f"{game.title} · {self.game_action_label(game)}") and game.installed:
            recent = self.settings.get("recent_games", [])
            if not recent or recent[0] != game.key:
                self.settings["recent_games"] = [game.key, *(key for key in recent if key != game.key)][:12]
                self.save()
                if self.section == HOME:
                    self.view.draw()

    def game_action_label(self, game):
        if game.installed:
            return "Oyna"
        return "Epic’te al" if game.key.startswith("catalog:epic:") else "Kur"

    def open_store(self, platform):
        self.open(platform_actions()[platform], f"{platform} açılıyor…")

    def remove_manual(self):
        game = self.selected()
        if game is None:
            return
        manual = self.settings.get("manual", [])
        if any(item["key"] == game.key for item in manual):
            self.settings["manual"] = [item for item in manual if item["key"] != game.key]
            if self.save():
                self.refresh()

    def new_dialog(self, title):
        if self.dialog:
            self.dialog.lift()
            return None
        dialog = tk.Toplevel(self.root, bg=BG)
        self.dialog = dialog
        dialog.title(title)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        def close():
            self.dialog = None
            self.dialog_back = None
            self.dialog_controller = None
            dialog.destroy()
            self.root.focus_set()

        self.dialog_back = close
        dialog.protocol("WM_DELETE_WINDOW", close)
        dialog.bind("<Escape>", lambda _: close())
        return dialog, close

    def field(self, parent, title, value="", *, folder=False, exe=False, secret=False):
        label(parent, title, 10, MUTED).pack(fill="x", pady=(9, 1))
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x")
        var = tk.StringVar(value=value)
        entry = tk.Entry(row, textvariable=var, width=54, bg=PANEL, fg=TEXT, relief="flat",
                         insertbackground=TEXT, show="●" if secret else "", font=("Segoe UI", 11))
        entry.pack(side="left", fill="x", expand=True, ipady=6)
        if folder or exe:
            def browse():
                filename = (filedialog.askdirectory(parent=self.dialog) if folder else
                            filedialog.askopenfilename(parent=self.dialog, filetypes=[("Program", "*.exe")]))
                if filename:
                    var.set(filename)
            button(row, "Gözat", browse).pack(side="right", padx=(6, 0))
        return var, entry

    def settings_dialog(self):
        created = self.new_dialog("Platform ayarları")
        if not created:
            return
        dialog, close = created
        frame = tk.Frame(dialog, bg=BG, padx=20, pady=14)
        frame.pack(fill="both")
        label(frame, "Platform ayarları", 17, bold=True).pack(anchor="w")
        launchers = tk.Frame(frame, bg=BG)
        launchers.pack(anchor="w", pady=(7, 2))
        for platform, action in platform_actions().items():
            button(launchers, platform, lambda action=action: self.open(action, "Platform açılıyor…")).pack(side="left", padx=(0, 4))
        steam_id, _ = self.field(frame, "SteamID64", self.settings.get("steam_id", ""))
        tk.Button(frame, text="SteamID64’ümü bul", bg=BG, fg=ACCENT, relief="flat",
                  activebackground=PANEL, activeforeground=TEXT, cursor="hand2",
                  command=lambda: webbrowser.open("https://store.steampowered.com/account/")).pack(anchor="w")
        steam_key, _ = self.field(frame, "Steam Web API anahtarı", self.settings.get("steam_key", ""), secret=True)
        tk.Button(frame, text="Steam API anahtarı sayfası", bg=BG, fg=ACCENT, relief="flat",
                  activebackground=PANEL, activeforeground=TEXT, cursor="hand2",
                  command=lambda: webbrowser.open("https://steamcommunity.com/dev/apikey")).pack(anchor="w")
        steam_path, _ = self.field(frame, "Ek Steam klasörü (isteğe bağlı)", self.settings.get("steam_path", ""), folder=True)
        xbox_path, _ = self.field(frame, "Özel Xbox kurulum klasörü (isteğe bağlı)", self.settings.get("xbox_path", ""), folder=True)
        legendary, _ = self.field(frame, "Epic hesabı için legendary.exe (isteğe bağlı)", self.settings.get("legendary", ""), exe=True)
        online = tk.BooleanVar(value=self.settings.get("legendary_online", False))
        tk.Checkbutton(frame, text="Epic hesap kütüphanesini getir", variable=online, bg=BG, fg=TEXT,
                       activebackground=BG, activeforeground=TEXT, selectcolor=PANEL,
                       font=("Segoe UI", 10)).pack(anchor="w", pady=(5, 0))
        foot = tk.Frame(frame, bg=BG)
        foot.pack(fill="x", pady=(12, 0))

        def authenticate():
            exe = legendary_path(legendary.get().strip())
            if exe:
                self.open(Action(exe, ("auth",), command=True), "Epic oturumu açılıyor…")
            else:
                messagebox.showinfo("Legendary", "Legendary'yi kurup legendary.exe dosyasını seç.", parent=dialog)

        def save():
            sid, key = steam_id.get().strip(), steam_key.get().strip()
            if (sid or key) and not (re.fullmatch(r"[0-9]{17}", sid) and re.fullmatch(r"[0-9a-fA-F]{32}", key)):
                messagebox.showinfo("Steam", "17 haneli SteamID64 ve 32 karakterli API anahtarını birlikte gir.", parent=dialog)
                return
            exe = legendary.get().strip()
            if online.get() and not legendary_path(exe):
                messagebox.showinfo("Legendary", "Epic hesabını bağlamak için legendary.exe dosyasını seç.", parent=dialog)
                return
            self.settings.update(steam_id=sid, steam_key=key, steam_path=steam_path.get().strip(),
                                 xbox_path=xbox_path.get().strip(), legendary=exe, legendary_online=online.get())
            if self.save():
                close()
                self.refresh()

        button(foot, "Epic oturumu aç", authenticate).pack(side="left")
        button(foot, "Legendary", lambda: webbrowser.open("https://github.com/legendary-gl/legendary/releases")).pack(side="left", padx=6)
        button(foot, "Kaydet ve tara", save, primary=True).pack(side="right")

    def add_dialog(self):
        created = self.new_dialog("Oyun ekle")
        if not created:
            return
        dialog, close = created
        frame = tk.Frame(dialog, bg=BG, padx=20, pady=14)
        frame.pack(fill="both")
        label(frame, "Oyun ekle", 17, bold=True).pack(anchor="w")
        title, entry = self.field(frame, "Oyun adı")
        kinds = {"Yerel oyun / kısayol": "local", "Xbox / Microsoft Store": "xbox", "Steam": "steam"}
        kind = tk.StringVar(value=next(iter(kinds)))
        label(frame, "Tür", 10, MUTED).pack(anchor="w", pady=(9, 1))
        ttk.Combobox(frame, textvariable=kind, values=list(kinds), state="readonly").pack(fill="x")
        value, _ = self.field(frame, "Dosya yolu, ürün kimliği veya mağaza bağlantısı")

        def browse():
            path = filedialog.askopenfilename(parent=dialog,
                                              filetypes=[("Oyun veya kısayol", "*.exe *.lnk *.url")])
            if path:
                kind.set(next(iter(kinds)))
                value.set(path)
                if not title.get().strip():
                    title.set(Path(path).stem)

        def add():
            name, target = title.get().strip(), value.get().strip().strip('"')
            category = kinds[kind.get()]
            if category == "xbox":
                target = urlsplit(target).path.rstrip("/").split("/")[-1].upper() if target.startswith(("http://", "https://")) else target.upper()
                valid = product_id(target)
            elif category == "steam":
                match = re.search(r"store\.steampowered\.com/app/([0-9]+)(?:[/?#]|$)", target)
                target = match[1] if match else target
                valid = bool(re.fullmatch(r"[0-9]{1,10}", target))
            else:
                path = Path(target)
                valid = path.is_file() and path.suffix.lower() in (".exe", ".lnk", ".url")
                if valid:
                    target = str(path.resolve())
            if not name or not valid:
                messagebox.showinfo("Oyun ekle", "Bir oyun adı ve geçerli bir dosya, mağaza bağlantısı veya ürün kimliği gir.", parent=dialog)
                return
            key = "steam:" + target if category == "steam" else "manual:" + str(uuid4())
            manual = self.settings.setdefault("manual", [])
            if not any(item["kind"] == category and item["value"].casefold() == target.casefold() for item in manual):
                manual.append(dict(key=key, title=name, kind=category, value=target))
            if self.save():
                close()
                self.refresh()

        row = tk.Frame(frame, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        button(row, "Dosya seç", browse).pack(side="left")
        button(row, "Kütüphaneye ekle", add, primary=True).pack(side="right")
        entry.focus_set()


def main():
    parser = argparse.ArgumentParser(description="Windows için oyun kütüphanesi.")
    parser.add_argument("--pencere", action="store_true", help="Uygulamayı pencere modunda aç.")
    args = parser.parse_args()
    root = tk.Tk()
    app = Library(root, not args.pencere)
    root.bind("<Delete>", lambda event: app.remove_manual() if not isinstance(event.widget, tk.Entry) else None)
    root.mainloop()


if __name__ == "__main__":
    main()
