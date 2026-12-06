from __future__ import annotations

import queue
import time
import tkinter as tk
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import font as tkfont

import artwork
from PIL import ImageDraw, ImageFilter


NIGHT = "#090e1c"
ICE = "#edf6ff"
MUTED = "#a6b4cf"
BLUE = "#8ed8ff"
PANEL = "#172439"
PLATFORM_COLORS = {
    "Steam": "#72c9ff", "Epic": "#ceb3ff", "Xbox": "#8ce2af",
    "GOG": "#f4a8dc", "Ubisoft": "#a9b7ff", "Yerel": "#ffcf99",
}


def font(size, weight="normal"):
    return "Segoe UI", -int(size), weight


def trim(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


class ConsoleView:
    def __init__(self, app, platforms, sections):
        self.app, self.platforms, self.sections = app, platforms, sections
        self.canvas = tk.Canvas(app.root, bg=NIGHT, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<MouseWheel>", lambda event: app.move(-1 if event.delta > 0 else 1))
        self.canvas.bind("<Motion>", self.hover)
        self.search = tk.Entry(self.canvas, textvariable=app.search, bg="#14233a", fg=ICE,
                               insertbackground=ICE, relief="flat", bd=0, font=font(15))
        self.card_font = tkfont.Font(root=app.root, font=font(14, "bold"))
        self.note_text = ""
        self.hud = None
        self.hud_limit = 0
        self.resize_job = None
        self.actions = {}
        self.focus_options = {}
        self.card_glows = {}
        self.hovered = None
        self.art = {}
        self.photos = OrderedDict()
        self.requested = set()
        self.results = queue.SimpleQueue()
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="oyun-gorseli")
        self.first = 0
        self.last_click = ("", 0.0)

    def resize(self, _):
        if self.resize_job is not None:
            self.canvas.after_cancel(self.resize_job)
        self.resize_job = self.canvas.after(50, self.draw)

    def set_note(self, text):
        self.note_text = text
        if self.hud:
            self.canvas.itemconfigure(self.hud, text=trim(text, self.hud_limit))

    def request(self, game):
        if game.key not in self.requested:
            self.requested.add(game.key)
            self.pool.submit(self.fetch, game)

    def fetch(self, game):
        try:
            info = artwork.load(game)
        except (OSError, ValueError, KeyError, TypeError):
            info = artwork.Artwork()
        self.results.put((game.key, info))

    def tick(self):
        changed = False
        while True:
            try:
                key, info = self.results.get_nowait()
            except queue.Empty:
                break
            self.art[key] = info
            changed = True
        if changed:
            self.draw()

    def photo(self, path, width, height, kind):
        if not path or not Path(path).is_file():
            return None
        key = (path, int(width), int(height), kind)
        if key not in self.photos:
            try:
                focus = (0.57, 0.43) if kind == "hero" else (0.5, 0.28)
                image = (self.poster_image(path, key[1:3]) if kind == "card"
                         else artwork.fitted(path, key[1:3], focus))
                if kind == "hero":
                    image = artwork.dim(image, lambda x: max(0.10, .93 - .88*x),
                                        lambda y: max(0.22, (y-.38)*1.48))
                self.photos[key] = artwork.ImageTk.PhotoImage(image, master=self.canvas)
            except (OSError, ValueError):
                return None
            if len(self.photos) > 44:
                self.photos.popitem(last=False)
        self.photos.move_to_end(key)
        return self.photos[key]

    def poster_image(self, path, size):
        width, height = size
        with artwork.Image.open(path) as source:
            cover = source.convert("RGB")
            image = artwork.ImageOps.fit(cover, size, artwork.Image.Resampling.LANCZOS,
                                         centering=(0.5, 0.20))
            if cover.width > cover.height:
                image = image.filter(ImageFilter.GaussianBlur(radius=max(8, width//7)))
                image = artwork.dim(image, lambda _: .43, lambda y: abs(y-.5)*1.05)
                cover.thumbnail((width, height), artwork.Image.Resampling.LANCZOS)
                image.paste(cover, ((width-cover.width)//2, (height-cover.height)//2))
        mask = artwork.Image.new("L", (2*width, 2*height))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, 2*width-1, 2*height-1), radius=21, fill=255)
        image.putalpha(mask.resize(size, artwork.Image.Resampling.LANCZOS))
        return image

    def register(self, key, command):
        self.actions[key] = command
        return (key,)

    def hit(self, event):
        for item in reversed(self.canvas.find_overlapping(event.x, event.y, event.x, event.y)):
            for tag in self.canvas.gettags(item):
                if tag in self.actions:
                    return tag
        return None

    def click(self, event):
        key = self.hit(event)
        self.canvas.focus_set()
        if key:
            self.actions[key]()

    def launch_card(self, index):
        game = self.app.visible[index]
        previous, when = self.last_click
        now = time.monotonic()
        if previous == game.key and now-when < .6:
            return
        self.last_click = game.key, now
        self.app.focus_row = "games"
        self.app.choose(index)
        self.app.activate()

    def hover(self, event):
        key = self.hit(event)
        if self.hovered in self.card_glows:
            self.canvas.itemconfigure(self.card_glows[self.hovered], state="hidden")
        self.hovered = key
        if key in self.card_glows:
            self.canvas.itemconfigure(self.card_glows[key], state="normal")
        self.canvas.configure(cursor="hand2" if key else "")

    def text(self, x, y, value, size, color=ICE, weight="normal", anchor="w", **kw):
        return self.canvas.create_text(x, y, text=value, fill=color, font=font(size, weight),
                                       anchor=anchor, **kw)

    def pill(self, key, x, y, w, h, caption, command, selected=False, bright=False):
        tags = self.register(key, command) if command else ()
        focused = self.focused(key)
        color = ICE if bright else "#223550" if selected else "#101c30"
        edge = ICE if bright else "#64b5ea" if selected else "#293953"
        self.round_box(x, y, w, h, min(10, h//2), color, ICE if focused else edge,
                       width=3 if focused else 1, tags=tags)
        self.text(x+w/2, y+h/2, caption, 15 if h >= 37 else 13,
                  NIGHT if bright else ICE if command else MUTED, "bold", "center", tags=tags)

    def round_box(self, x, y, w, h, r, fill, outline="", width=1, tags=()):
        coords = (x+r, y, x+w-r, y, x+w, y, x+w, y+r, x+w, y+h-r, x+w,
                  y+h, x+w-r, y+h, x+r, y+h, x, y+h, x, y+h-r, x, y+r, x, y)
        return self.canvas.create_polygon(coords, smooth=True, splinesteps=12, fill=fill,
                                          outline=outline, width=width, tags=tags)

    def icon(self, name, x, y, color, tags):
        canvas = self.canvas

        def line(*coords):
            canvas.create_line(*(coord+(x if i % 2 == 0 else y) for i, coord in enumerate(coords)),
                               fill=color, width=1.7, capstyle="round", joinstyle="round", tags=tags)

        if name == "close":
            line(-5, -5, 5, 5)
            line(5, -5, -5, 5)
        elif name == "minimize":
            line(-6, 3, 6, 3)
        elif name == "screen":
            line(-7, -2, -7, -6, -3, -6)
            line(3, -6, 7, -6, 7, -2)
            line(7, 2, 7, 6, 3, 6)
            line(-3, 6, -7, 6, -7, 2)
        elif name == "add":
            line(-6, 0, 6, 0)
            line(0, -6, 0, 6)
        elif name == "refresh":
            canvas.create_arc(x-6, y-6, x+6, y+6, start=38, extent=295, style="arc",
                              outline=color, width=1.7, tags=tags)
            line(7, -6, 7, -1, 2, -1)
        elif name == "settings":
            for offset, marker in ((-5, -2), (0, 3), (5, -1)):
                line(-6, offset, 6, offset)
                line(marker, offset-2, marker, offset+2)
        elif name == "search":
            canvas.create_oval(x-6, y-6, x+3, y+3, outline=color, width=1.7, tags=tags)
            line(2, 2, 6, 6)
        else:
            direction = -1 if name == "previous" else 1
            line(-6*direction, 0, 6*direction, 0)
            line(1*direction, -5, 6*direction, 0, 1*direction, 5)

    def icon_button(self, name, x, y, width, command, caption="", *,
                    height=34, round_shape=False, icon_name=None):
        tags = self.register(name, command) if command else ()
        focused = self.focused(name)
        edge = "#526582" if command else "#27364c"
        color = NIGHT if focused else ICE if command else "#6b7b97"
        if round_shape:
            self.canvas.create_oval(x, y, x+width, y+height,
                                    fill=ICE if focused else "#142137", outline=edge, width=1, tags=tags)
        else:
            fill = ICE if focused else "#302639" if name == "close" else "#142137"
            self.round_box(x, y, width, height, 9, fill, ICE if focused else edge,
                           width=3 if focused else 1, tags=tags)
        self.icon(icon_name or name, x+(17 if caption else width/2), y+height/2, color, tags)
        if caption:
            self.text(x+31, y+height/2, caption, 13, color, "bold", tags=tags)

    def focused(self, key):
        row = self.app.focus_row
        options = self.focus_options.get(row, [])
        if not options:
            return False
        preferred = self.app.focus_keys[row]
        return key == (preferred if preferred in options else options[0])

    def draw(self):
        if self.resize_job is not None:
            self.canvas.after_cancel(self.resize_job)
            self.resize_job = None
        c = self.canvas
        width, height = c.winfo_width(), c.winfo_height()
        if width < 100 or height < 100:
            return
        c.delete("all")
        self.actions.clear()
        self.focus_options.clear()
        self.card_glows.clear()
        game = self.app.selected()
        info = self.art.get(game.key) if game else None
        margin = min(82, max(26, round(width*.055)))
        rail_bottom = height-57
        card_height = int(min(272, max(125, height*.278)))
        rail_y = rail_bottom-card_height-33
        base = artwork.ASSETS / "gece.png"
        backdrop = self.photo((info.hero if info else None) or base, width, height, "hero")
        if backdrop:
            c.create_image(0, 0, image=backdrop, anchor="nw")
        c.create_rectangle(0, height-40, width, height, fill=NIGHT, outline="")
        c.create_line(margin, height-40, width-margin, height-40, fill="#28384e")
        self.draw_header(width, margin)
        self.draw_feature(game, margin, width, rail_y)
        self.draw_rail(margin, width, rail_y, card_height)
        self.draw_controls(margin, height-20, width, game)

    def draw_header(self, width, margin):
        c = self.canvas
        c.create_polygon(margin, 39, margin+12, 27, margin+25, 27, margin+13, 39, fill=BLUE)
        c.create_polygon(margin+9, 46, margin+21, 34, margin+33, 34, margin+21, 46, fill=ICE)
        self.text(margin+45, 37, "OYUN MERKEZİ", 19, ICE, "bold")
        compact = width < 985
        search_width = 102 if compact else 156
        end = width-margin
        slots = [("close", "Kapat", self.app.root.destroy, 78),
                 ("screen", "", self.app.toggle_fullscreen, 34),
                 ("minimize", "", self.app.minimize, 34),
                 ("settings", "" if compact else "Ayarlar", self.app.settings_dialog, 34 if compact else 78),
                 ("add", "" if compact else "Oyun ekle", self.app.add_dialog, 34 if compact else 94),
                 ("refresh", "", self.app.refresh, 34)]
        self.focus_options["toolbar"] = [slot[0] for slot in reversed(slots)]
        for key, caption, action, box in slots:
            end -= box
            self.icon_button(key, end, 20, box, action, caption)
            end -= 8
        end -= search_width
        self.round_box(end, 20, search_width, 34, 9, "#14233a", "#344765")
        self.icon("search", end+15, 37, MUTED, ())
        c.create_window(end+29, 37, window=self.search, width=search_width-38, height=26, anchor="w")
        self.focus_options["sections"] = ["section:"+section for section in self.sections] + ["group-mode"]
        x = margin
        for section, box in zip(self.sections, (112, 105, 79)):
            self.pill("section:"+section, x, 71, box, 35, section,
                      lambda section=section: self.app.select_section(section),
                      selected=section == self.app.section)
            x += box+8
        mode = "Platforma göre" if self.app.group_mode == "Platform" else "Türe göre"
        self.pill("group-mode", width-margin-140, 71, 140, 35, mode,
                  self.app.toggle_group_mode, selected=True)
        self.focus_options["filters"] = ["platform:"+name for name in self.platforms] + ["status"]
        x = margin
        for platform in self.platforms:
            box = len(platform)*7 + (17 if compact else 23)
            self.pill("platform:"+platform, x, 115, box, 27, platform,
                      lambda platform=platform: self.app.select_platform(platform),
                      selected=platform == self.app.platform)
            x += box + (4 if compact else 7)
        self.pill("status", width-margin-112, 115, 112, 27, self.app.status,
                  self.app.cycle_status, selected=self.app.status != "Hepsi")

    def draw_controls(self, x, y, width, game):
        active_label = "Seç"
        if self.app.focus_row == "games" and game:
            active_label = self.app.game_action_label(game)
        compact = width < 950
        hints = [("up", "Üst menü"), ("A", active_label), ("B", "Geri"), ("Y", "Ayrıntılar")]
        if width >= 795:
            hints.append(("X", "Favori"))
        hints.extend((("LB", ""), ("RB", "Sekme"), ("LT", ""), ("RT", "Grup"), ("menu", "Menü")))
        for key, label in hints:
            span = self.pad_icon(key, x, y)
            x += span+5
            if label:
                self.text(x, y, label, 11 if compact else 13, MUTED)
                x += round(len(label)*(5.4 if compact else 6.3))+14
        self.hud = None
        if width >= 950:
            self.hud_limit = max(16, min(58, (width-82-x)//7))
            self.hud = self.text(width-min(82, max(26, round(width*.055))), y,
                                 trim(self.note_text, self.hud_limit), 13, MUTED, anchor="e")

    def pad_icon(self, key, x, y):
        c = self.canvas
        ps = self.app.settings.get("pad_icons") == "PlayStation"
        if key in ("A", "B", "X", "Y"):
            legends = {"A": ("×", "#93c5ff"), "B": ("○", "#ffa3bb"),
                       "X": ("□", "#e8acff"), "Y": ("△", "#96ebd4")} if ps else {
                       "A": ("A", "#92efac"), "B": ("B", "#ffa5ae"),
                       "X": ("X", "#9ad5ff"), "Y": ("Y", "#ffe2a1")}
            glyph, tone = legends[key]
            c.create_oval(x, y-10, x+20, y+10, fill="#16243a", outline=tone, width=1)
            self.text(x+10, y, glyph, 14 if ps else 12, tone, "bold", "center")
            return 20
        if key == "up":
            c.create_polygon(x+5,y-9,x+13,y-9,x+13,y-4,x+18,y-4,x+18,y+4,x+13,y+4,
                             x+13,y+9,x+5,y+9,x+5,y+4,x,y+4,x,y-4,x+5,y-4,
                             fill="#20324b", outline="#7891b4")
            c.create_polygon(x+6,y-4,x+9,y-7,x+12,y-4, fill=ICE, outline="")
            return 18
        w = 23 if key == "menu" else 26
        self.round_box(x, y-9, w, 18, 5, "#20324b", "#7891b4")
        if key == "menu":
            for offset in (-3, 0, 3):
                c.create_line(x+7, y+offset, x+w-7, y+offset, fill=ICE)
        else:
            glyph = {"LB": "L1", "RB": "R1", "LT": "L2", "RT": "R2"}[key] if ps else key
            self.text(x+w/2, y, glyph, 10, ICE, "bold", "center")
        return w

    def draw_feature(self, game, x, width, rail_y):
        if not game:
            self.draw_empty(x, rail_y)
            return
        color = PLATFORM_COLORS[game.platform]
        space = max(130, rail_y - 148)
        tight = rail_y < 360
        top = 153 if tight else max(158, 118 + int(space*.17))
        self.text(x+1, top, game.platform.upper(), 14, color, "bold")
        self.canvas.create_oval(x+111, top-3, x+117, top+3, fill="#90e7ba" if game.installed else MUTED, outline="")
        state = "Yüklü" if game.installed else "Ücretsiz" if self.app.section == "Mağaza" else "Yüklü değil"
        self.text(x+125, top, state, 14, ICE)
        title_size = int(min(67, max(31, space*.22, width*.032)))
        if len(game.title) > (34 if tight else 43):
            title_size = int(title_size*.76)
        title = self.text(x-2, top+(16 if tight else 20), trim(game.title, 46 if tight else 76),
                          title_size, ICE, "bold", "nw",
                          width=min(int(width*(.86 if tight else .71)), int(width-x-42)))
        title_end = self.canvas.bbox(title)[3]
        info = self.art.get(game.key)
        y = min(max(top+48, title_end+8), rail_y-101)
        if info and info.genres and y+22 <= rail_y-101:
            self.text(x+1, y+5, "   ·   ".join(info.genres[:2]),
                      15, "#c3cee3")
            y += 22
        action = game.play if game.installed else game.install
        primary = self.app.game_action_label(game)
        self.pill("play", x, y+7, 116, 41, ("▶  " if game.installed else "↓  ") + primary,
                  self.app.activate if action else None, bright=bool(action))
        self.pill("details", x+128, y+7, 122, 41, "Ayrıntılar", self.app.details)
        self.pill("favorite", x+262, y+7, 44, 41,
                  "★" if self.app.is_favorite(game) else "☆", self.app.favorite,
                  selected=self.app.is_favorite(game))

    def draw_empty(self, x, rail_y):
        section = self.app.section
        options = []
        if section == "Kurulabilir":
            title = "Kurulabilir oyun yok"
            description = "Yüklü olmayan hesap oyunları burada görünür."
            options = [("connect", "Hesap bağla", self.app.settings_dialog),
                       ("discover", "Mağazaya git", lambda: self.app.select_section("Mağaza"))]
        elif section == "Mağaza":
            title = "Ücretsiz oyunlar"
            if self.app.catalog_loading:
                description = "Mağazalar yükleniyor…"
            elif self.app.catalog_errors:
                description = "Mağaza listesi alınamadı. Yenileyebilir veya mağazayı açabilirsin."
            else:
                description = "Bu görünümde ücretsiz oyun bulunamadı."
            platform = self.app.platform
            if platform == "Xbox":
                options = [("xbox-store", "Xbox uygulaması", lambda: self.app.open_store("Xbox")),
                           ("ms-store", "Microsoft Store", lambda: self.app.open_store("Microsoft Store"))]
            elif platform == "Epic":
                options = [("epic-store", "Epic Games", lambda: self.app.open_store("Epic"))]
            else:
                options = [("reload-catalog", "Yenile", self.app.refresh),
                           ("xbox-store", "Xbox uygulaması", lambda: self.app.open_store("Xbox"))]
        else:
            title = "Oyun bulunamadı" if self.app.games else "Kütüphanen"
            description = ("Filtreyi değiştir veya yeni bir oyun ekle." if self.app.games
                           else "Oyunların taramadan sonra burada görünecek.")
            options = [("manual-add", "Oyun ekle", self.app.add_dialog)]
        y = min(178+max(0, (rail_y-340)*.27), rail_y-123)
        self.text(x, y, title, 34, weight="bold")
        self.text(x+1, y+36, description, 15, MUTED)
        self.focus_options["games"] = [key for key, _, _ in options]
        for index, (key, caption, action) in enumerate(options):
            self.pill(key, x+index*155, y+57, 145, 36, caption, action)

    def draw_rail(self, margin, width, y, height):
        games, selected = self.app.visible, self.app.index
        if not games:
            return
        self.draw_groups(margin, width, y-47)
        self.text(width-margin-93, y-31, f"{selected+1} / {len(games)}", 14,
                  MUTED, "bold", anchor="e")
        self.icon_button("previous", width-margin-80, y-49, 36,
                         (lambda: self.app.move(-1)) if selected else None, height=36, round_shape=True)
        self.icon_button("next", width-margin-36, y-49, 36,
                         (lambda: self.app.move(1)) if selected+1 < len(games) else None,
                         height=36, round_shape=True)
        gap = 19
        base_width = round(height*2/3)
        usable = width-2*margin-16
        count = min(9, max(3, (usable+gap)//(base_width+gap)))
        if selected < self.first or selected >= self.first + count:
            self.first = max(0, selected - count//2)
        self.first = min(self.first, max(0, len(games)-count))
        card_width = min(base_width, (usable-(count-1)*gap)//count)
        for index in range(self.first, min(len(games), self.first+count)):
            game = games[index]
            self.request(game)
            x = margin+8+(index-self.first)*(card_width+gap)
            self.draw_poster(game, index, index == selected, x, y, card_width, height)

    def draw_groups(self, margin, width, y):
        groups = self.app.groups
        names = list(groups)
        active = names.index(self.app.group)
        x = margin
        gap = 6
        chip = 120 if width < 985 else 152
        shown = max(1, min(len(names), (width-2*margin-212)//(chip+gap)))
        start = max(0, min(active-shown//2, len(names)-shown))
        focus = self.focus_options["filters"]
        if len(names) > 1:
            focus.append("group-prev")
            self.icon_button("group-prev", x, y, 31, lambda: self.app.shift_group(-1),
                             height=31, icon_name="previous")
            x += 37
        for name in names[start:start+shown]:
            key = "group:" + name
            focus.append(key)
            count = str(len(groups[name]))
            caption = trim(name, (chip-17)//7-len(count)) + "  ·  " + count
            self.pill(key, x, y, chip, 31, caption, lambda name=name: self.app.select_group(name),
                      selected=name == self.app.group)
            x += chip+gap
        if len(names) > 1:
            focus.append("group-next")
            self.icon_button("group-next", x, y, 31, lambda: self.app.shift_group(1),
                             height=31, icon_name="next")

    def draw_poster(self, game, index, selected, x, y, width, height):
        c = self.canvas
        key = f"card:{index}"
        tags = self.register(key, lambda: self.launch_card(index))
        edge = PLATFORM_COLORS[game.platform]
        info = self.art.get(game.key)
        lift = 10 if selected else 0
        left, top = x-4*bool(lift), y-lift
        poster_width, poster_height = width+8*bool(lift), height+lift
        self.round_box(left-2, top+2, poster_width+4, poster_height+4, 12,
                       "#080d19", tags=tags)
        photo = self.photo(info.cover if info else None, poster_width, poster_height, "card")
        if photo:
            c.create_image(left, top, image=photo, anchor="nw", tags=tags)
        else:
            self.round_box(left, top, poster_width, poster_height, 10, PANEL, "#3c506e", tags=tags)
            initials = "".join(word[0] for word in game.title.split()[:2]).upper()
            c.create_line(left+12, top+poster_height-26, left+poster_width-12, top+22,
                          fill="#334c6b", width=2, tags=tags)
            self.text(left+poster_width/2, top+poster_height/2, initials, 30, edge, "bold", "center", tags=tags)
        if selected:
            focused = self.app.focus_row == "games"
            self.round_box(left-3, top-3, poster_width+6, poster_height+6, 13,
                           "", "#5c9ed2" if focused else "#435a75", 4, tags)
            self.round_box(left-1, top-1, poster_width+2, poster_height+2, 11,
                           "", "#e1f2ff" if focused else "#7f94ae", 2, tags)
            if game.play or game.install:
                bx, by = left+poster_width-25, top+24
                c.create_oval(bx-14, by-14, bx+14, by+14, fill="#eaf5ff", outline="", tags=tags)
                if game.installed:
                    c.create_polygon(bx-4, by-5, bx+6, by, bx-4, by+5, fill=NIGHT, outline="", tags=tags)
                else:
                    c.create_line(bx, by-5, bx, by+5, fill=NIGHT, width=2, tags=tags)
                    c.create_line(bx-4, by+1, bx, by+5, bx+4, by+1, fill=NIGHT, width=2, tags=tags)
        else:
            glow = self.round_box(left-1, top-1, poster_width+2, poster_height+2, 11,
                                  "", BLUE, 2, tags)
            self.card_glows[key] = glow
            c.itemconfigure(glow, state="hidden")
        title = game.title
        if self.card_font.measure(title) > width:
            while title and self.card_font.measure(title.rstrip() + "…") > width:
                title = title[:-1]
            title = title.rstrip() + "…"
        self.text(x, y+height+15, title, 14, ICE if selected else "#dce7f8", "bold", tags=tags)
        sub = "★  " if self.app.is_favorite(game) else ""
        sub += game.platform if game.installed else (
            game.platform + " · Ücretsiz" if self.app.section == "Mağaza" else game.platform + " · Kur")
        self.text(x, y+height+32, sub, 11, edge if selected else MUTED, tags=tags)
