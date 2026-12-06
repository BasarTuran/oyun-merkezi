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
SECTIONS = ("Kütüphane", "Kurulabilir", "Mağaza")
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
            held.add("prev_group")
        if pad.rt >= 100:
            held.add("next_group")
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
        self.focus_keys = {"toolbar": "close", "sections": "section:Kütüphane",
                           "filters": "platform:Tümü", "games": ""}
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
        root.bind("<Control-f>", lambda _: self.search_entry.focus_set())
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
        self.view = ConsoleView(self, PLATFORMS, SECTIONS)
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
        if "prev_group" in events:
            self.shift_group(-1)
        if "next_group" in events:
            self.shift_group(1)
        if "status" in events:
            self.cycle_status()

    def apply_filter(self, keep=None):
        term = folded(self.search.get().strip())
        favorites = self.settings.get("favorites", [])
        if self.section == "Mağaza":
            known = {(game.platform, folded(game.title)) for game in self.games.values()}
            pool = (game for game in self.discover_games.values()
                    if game.key not in self.games and (game.platform, folded(game.title)) not in known)
        elif self.section == "Kurulabilir":
            pool = (game for game in self.games.values() if not game.installed and game.install)
        else:
            pool = (game for game in self.games.values()
                    if game.installed or (game.key.startswith("manual:") and not game.install))
        games = [game for game in pool
                 if (self.platform == "Tümü" or game.platform == self.platform)
                 and (self.status == "Hepsi" or game.key in favorites)
                 and term in folded(game.title)]
        if self.section != "Mağaza":
            games.sort(key=lambda game: (not game.installed, folded(game.title), game.platform))
        self.build_groups(games)
        if self.group not in self.groups:
            self.group = next((name for name, members in self.groups.items()
                               if any(game.key == keep for game in members)), next(iter(self.groups), ""))
        self.visible = self.groups.get(self.group, [])
        self.index = next((index for index, game in enumerate(self.visible) if game.key == keep), 0)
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
            self.view.first = 0
            self.view.draw()

    def shift_group(self, step):
        names = list(self.groups)
        if len(names) > 1:
            self.focus_row = "games"
            self.select_group(names[(names.index(self.group)+step) % len(names)])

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

    def move(self, step):
        self.choose(self.index + step)

    def navigate(self, direction):
        if direction in ("up", "down"):
            row = FOCUS_ROWS.index(self.focus_row)
            self.focus_row = FOCUS_ROWS[max(0, min(len(FOCUS_ROWS)-1, row+(-1 if direction == "up" else 1)))]
            self.view.draw()
            return
        step = -1 if direction == "left" else 1
        if self.focus_row == "games" and self.visible:
            self.move(step)
            return
        keys = self.view.focus_options.get(self.focus_row, [])
        if keys:
            current = self.focus_keys[self.focus_row]
            index = keys.index(current) if current in keys else 0
            self.focus_keys[self.focus_row] = keys[(index+step) % len(keys)]
            self.view.draw()

    def activate_focus(self):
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

    def quick_menu(self):
        created = self.new_dialog("Oyun Merkezi · Menü")
        if not created:
            return
        dialog, close = created
        frame = tk.Frame(dialog, bg=BG, padx=22, pady=15)
        frame.pack(fill="both")
        label(frame, "Menü", 22, bold=True).pack(fill="x", pady=(0, 9))
        choices = [
            ("Kütüphane", lambda: self.select_section("Kütüphane")),
            ("Kurulabilir oyunlar", lambda: self.select_section("Kurulabilir")),
            ("Mağaza", lambda: self.select_section("Mağaza")),
            (f"Gruplama   ·   {self.group_mode}", self.toggle_group_mode),
            (f"Kütüphane filtresi   ·   {self.status}", self.cycle_status),
            ("Kütüphaneyi yenile", self.refresh),
            ("Pencere moduna geç" if self.fullscreen else "Tam ekrana geç", self.toggle_fullscreen),
            ("Küçült", self.minimize),
            ("Tuş simgeleri   ·   " + self.settings.get("pad_icons", "Xbox"), self.toggle_pad_icons),
            ("Oyun Merkezi’ni kapat", self.root.destroy),
        ]
        active = 0
        rows = []

        def run(command):
            close()
            command()

        def focus(step=0):
            nonlocal active
            active = (active + step) % len(rows)
            for index, row in enumerate(rows):
                row.configure(bg=ACCENT if index == active else PANEL,
                              fg=BG if index == active else TEXT)

        def handle(events):
            if "up" in events:
                focus(-1)
            elif "down" in events:
                focus(1)
            if "select" in events:
                rows[active].invoke()
            elif "menu" in events:
                close()

        for caption, command in choices:
            row = button(frame, caption, lambda command=command: run(command))
            row.configure(anchor="w", width=31, pady=9)
            row.pack(fill="x", pady=(0, 5))
            rows.append(row)
        label(frame, "↑ ↓  Gezin     A  Seç     B  Geri", 10, MUTED).pack(fill="x", pady=(8, 0))
        focus()
        self.dialog_controller = handle
        for key, event in (("Up", "up"), ("Down", "down"), ("Return", "select")):
            dialog.bind(f"<{key}>", lambda _, event=event: (handle({event}), "break")[1])
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width()-dialog.winfo_reqwidth())//2
        y = self.root.winfo_rooty() + (self.root.winfo_height()-dialog.winfo_reqheight())//2
        dialog.geometry(f"+{max(0,x)}+{max(0,y)}")
        dialog.focus_set()

    def escape(self):
        if self.search.get():
            self.search.set("")
            self.root.focus_set()
        elif self.platform != "Tümü" or self.status != "Hepsi":
            self.platform, self.status = "Tümü", "Hepsi"
            self.focus_keys["filters"] = "platform:Tümü"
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
            self.focus_keys["sections"] = "section:" + section
            self.focus_keys["filters"] = "platform:Tümü"
            self.focus_keys["games"] = ""
            if section == "Mağaza" and not self.catalog_loaded:
                self.refresh_catalog()
            self.apply_filter()

    def shift_section(self, step):
        self.focus_row = "games"
        self.select_section(SECTIONS[(SECTIONS.index(self.section)+step) % len(SECTIONS)])

    def select_platform(self, platform):
        self.platform = platform
        self.focus_keys["filters"] = "platform:" + platform
        self.apply_filter()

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
        if game is None:
            return
        action = game.play if game.installed else game.install
        if action:
            self.open(action, f"{game.title} · {self.game_action_label(game)}")

    def game_action_label(self, game):
        if game.installed:
            return "Oyna"
        return "Epic’te al" if game.key.startswith("catalog:epic:") else "Kur"

    def open_store(self, platform):
        self.open(platform_actions()[platform], f"{platform} açılıyor…")

    def details(self):
        game = self.selected()
        if not game:
            return
        created = self.new_dialog(game.title)
        if not created:
            return
        dialog, close = created
        width = min(720, self.root.winfo_screenwidth()-72)
        height = min(645, self.root.winfo_screenheight()-60)
        dialog.geometry(f"{width}x{height}")
        body = tk.Frame(dialog, bg=BG, padx=21, pady=14)
        body.pack(fill="both", expand=True)
        heading = label(body, game.title, 23, bold=True)
        heading.configure(wraplength=width-45, justify="left")
        heading.pack(anchor="w", fill="x")
        label(body, f"{game.platform}   ·   {'Yüklü' if game.installed else 'Yüklü değil'}", 11, ACCENT).pack(anchor="w")
        action_row = tk.Frame(body, bg=BG)
        action_row.pack(side="bottom", fill="x", pady=(8, 0))
        button(action_row, "Geri", close).pack(side="right")
        game_action = game.play if game.installed else game.install
        move_gallery = None

        def handle(events):
            if "select" in events and game_action:
                self.activate()
            elif move_gallery and ("left" in events or "right" in events):
                move_gallery(-1 if "left" in events else 1)

        self.dialog_controller = handle
        if game_action:
            name = self.game_action_label(game)
            button(action_row, name, lambda: self.open(game_action, game.title + " · " + name),
                   primary=True).pack(side="left")
        if game.folder:
            button(action_row, "Klasörü aç", lambda: self.open(Action(game.folder), "Oyun klasörü açıldı.")).pack(side="left", padx=7)
        if any(item["key"] == game.key for item in self.settings.get("manual", [])):
            button(action_row, "Kaydı kaldır", lambda: (self.remove_manual(), close())).pack(side="left", padx=7)
        description_frame = tk.Frame(body, bg=BG)
        description_frame.pack(fill="both", expand=True, pady=(11, 0))
        self.view.request(game)

        def fill():
            nonlocal move_gallery
            if self.dialog is not dialog:
                return
            info = self.view.art.get(game.key)
            for child in description_frame.winfo_children():
                child.destroy()
            if info is None:
                label(description_frame, "Oyun bilgileri yükleniyor…", 11, MUTED).pack(anchor="w")
                dialog.after(200, fill)
                return
            gallery = info.screenshots or ((info.hero,) if info.hero else ())
            if gallery:
                picture = tk.Label(description_frame, bg=BG, borderwidth=0)
                picture.pack(fill="x", pady=(0, 5))
                controls = tk.Frame(description_frame, bg=BG)
                controls.pack(fill="x", pady=(0, 6))
                image_count = label(controls, "", 10, MUTED)
                image_count.pack(side="left")
                position = 0

                def show(step=0):
                    nonlocal position
                    position = (position + step) % len(gallery)
                    image = self.view.photo(gallery[position], width-42, min(248, int(height*.39)), "detail")
                    picture.configure(image=image or "")
                    picture.image = image
                    image_count.configure(text=f"Ekran görüntüsü   {position+1} / {len(gallery)}"
                                          if info.screenshots else "Oyun görseli")

                if len(gallery) > 1:
                    button(controls, "›", lambda: show(1)).pack(side="right", padx=(4, 0))
                    button(controls, "‹", lambda: show(-1)).pack(side="right")
                    dialog.bind("<Left>", lambda _: show(-1))
                    dialog.bind("<Right>", lambda _: show(1))
                    move_gallery = show
                show()
            lines = [("Tür", " / ".join(info.genres)), ("Geliştirici", ", ".join(info.developers)),
                     ("Steam’deki tarih", info.release)]
            for title, value in lines:
                if value:
                    label(description_frame, f"{title}   {value}", 10, MUTED).pack(anchor="w")
            words = info.description or "Bu oyun için mağaza açıklaması bulunamadı."
            text = label(description_frame, words, 11)
            text.configure(wraplength=width-48, justify="left")
            text.pack(anchor="w", fill="x", pady=(10, 2))
            if info.appid:
                button(action_row, "Steam mağazası",
                       lambda: webbrowser.open("https://store.steampowered.com/app/" + info.appid)).pack(side="left", padx=7)
            if game.platform == "Epic":
                button(action_row, "Epic’te ara",
                       lambda: webbrowser.open("https://store.epicgames.com/browse?q="+quote(game.title))).pack(side="left", padx=7)

        fill()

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
