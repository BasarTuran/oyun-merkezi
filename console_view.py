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
ICE = "#f3f7ff"
MUTED = "#a5afc2"
BLUE = "#a6edff"
PANEL = "#152034"
EDGE_SCALE = 4
PLATFORM_COLORS = {
    "Steam": "#72c9ff", "Epic": "#ceb3ff", "Xbox": "#8ce2af",
    "GOG": "#f4a8dc", "Ubisoft": "#a9b7ff", "Yerel": "#ffcf99",
}


def font(size, weight="normal"):
    return "Segoe UI", -int(size), weight


def trim(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def rounded_surface(size, radius, fill="", outline="", line_width=1):
    width, height = (value * EDGE_SCALE for value in size)
    surface = artwork.Image.new("RGBA", (width, height))
    ImageDraw.Draw(surface).rounded_rectangle(
        (0, 0, width-1, height-1), radius=round(radius * EDGE_SCALE),
        fill=fill or None, outline=outline or None, width=max(1, round(line_width * EDGE_SCALE)),
    )
    return surface.resize(size, artwork.Image.Resampling.LANCZOS)


class ConsoleView:
    def __init__(self, app, sections):
        self.app, self.sections = app, sections
        self.canvas = tk.Canvas(app.root, bg=NIGHT, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<MouseWheel>", lambda event: app.move(-1 if event.delta > 0 else 1))
        self.canvas.bind("<Motion>", self.hover)
        self.search = tk.Entry(self.canvas, textvariable=app.search, bg="#14233a", fg=ICE,
                               insertbackground=ICE, relief="flat", bd=0, font=font(15))
        self.card_font = tkfont.Font(root=app.root, font=font(14, "bold"))
        self.text_fonts = {}
        self.note_text = ""
        self.hud = None
        self.hud_limit = 0
        self.scrim = None
        self.scrim_size = None
        self.resize_job = None
        self.actions = {}
        self.focus_options = {}
        self.card_glows = {}
        self.hovered = None
        self.art = {}
        self.photos = OrderedDict()
        self.shapes = OrderedDict()
        self.frame_shapes = []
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
            info = artwork.load(game, publish=lambda summary: self.results.put((game.key, summary)))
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
                    image = artwork.dim(
                        image,
                        lambda x: max(.04, .97 - .98*x**1.15),
                        lambda y: max(.92*max(0, 1-y/.18)**1.5, min(1, max(0, (y-.37)/.41)**1.34)),
                    )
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
        image.putalpha(rounded_surface(size, 14, fill=ICE).getchannel("A"))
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

    def readable_lines(self, text, width, size, limit):
        if size not in self.text_fonts:
            self.text_fonts[size] = tkfont.Font(root=self.app.root, font=font(size))
        measure = self.text_fonts[size].measure
        lines, line = [], ""
        for word in text.split():
            candidate = (line + " " + word).strip()
            if line and measure(candidate) > width:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        if len(lines) > limit or (lines and measure(lines[min(limit, len(lines))-1]) > width):
            lines = lines[:limit]
            end = lines[-1]
            while end and measure(end.rstrip() + "…") > width:
                end = end[:-1]
            lines[-1] = end.rstrip() + "…"
        return lines[:limit]

    def round_box(self, x, y, w, h, r, fill, outline="", width=1, tags=()):
        size = round(w), round(h)
        key = size, r, fill, outline, width
        photo = self.shapes.get(key)
        if photo is None:
            shape = rounded_surface(size, r, fill, outline, width)
            photo = artwork.ImageTk.PhotoImage(shape, master=self.canvas)
            self.shapes[key] = photo
            if len(self.shapes) > 96:
                self.shapes.popitem(last=False)
        self.shapes.move_to_end(key)
        self.frame_shapes.append(photo)
        return self.canvas.create_image(round(x), round(y), image=photo, anchor="nw", tags=tags)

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
        elif name == "menu":
            for offset in (-5, 0, 5):
                line(-7, offset, 7, offset)
        elif name == "groups":
            line(-6, -5, -6, 5)
            line(0, -7, 0, 7)
            line(6, -5, 6, 5)
        elif name == "info":
            canvas.create_oval(x-7, y-7, x+7, y+7, outline=color, width=1.6, tags=tags)
            line(0, 0, 0, 4)
            line(0, -3, 0, -3)
        elif name == "play":
            canvas.create_polygon(x-3, y-5, x+6, y, x-3, y+5, fill=color, outline="", tags=tags)
        elif name == "install":
            line(0, -6, 0, 6)
            line(-5, 1, 0, 6, 5, 1)
        elif name == "caret":
            line(-4, -2, 0, 2, 4, -2)
        else:
            direction = -1 if name == "previous" else 1
            line(-6*direction, 0, 6*direction, 0)
            line(1*direction, -5, 6*direction, 0, 1*direction, 5)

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
        canvas = self.canvas
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 100 or height < 100:
            return
        searching = canvas.focus_displayof() is self.search
        canvas.delete("all")
        self.frame_shapes.clear()
        self.actions.clear()
        self.focus_options.clear()
        self.card_glows.clear()
        margin = min(100, max(31, round(width*.052)))
        dock = 55 if height >= 650 else 46
        self.hud = None
        game = self.app.selected()
        if self.app.overlay == "details" and self.app.detail_game:
            self.draw_backdrop(self.app.detail_game, width, height)
            self.draw_details(width, height, margin, dock)
            self.draw_dock(margin, height, width, dock,
                           (("A", "Seç"), ("B", "Geri"), ("direction", "Ekran görüntüsü")))
            return

        self.draw_backdrop(game, width, height)
        card_height = int(min(296, max(109, height*(.22 if height < 650 else .257))))
        rail_y = height-dock-42-card_height
        self.draw_header(width, height, margin)
        if searching and self.app.search_shown and not self.app.overlay:
            self.search.focus_set()
        if game:
            self.draw_feature(game, margin, width, rail_y)
            self.draw_shelf(margin, width, rail_y, card_height)
        else:
            self.draw_empty(margin, width, height)
        if self.app.overlay:
            self.draw_panel(width, height, dock)
            self.draw_dock(margin, height, width, dock,
                           (("A", "Seç"), ("B", "Geri"), ("direction", "Gezin")))
        else:
            self.draw_controls(margin, height, width, dock, game)

    def draw_backdrop(self, game, width, height):
        info = self.art.get(game.key) if game else None
        path = (info.hero if info else None) or artwork.ASSETS / "gece.png"
        backdrop = self.photo(path, width, height, "hero")
        if backdrop:
            self.canvas.create_image(0, 0, image=backdrop, anchor="nw")

    def draw_header(self, width, height, margin):
        c = self.canvas
        compact = width < 960
        y = 40 if height < 650 else 52
        c.create_polygon(margin, y+1, margin+11, y-10, margin+23, y-10, margin+12, y+1, fill=BLUE)
        c.create_polygon(margin+8, y+10, margin+19, y-1, margin+31, y-1, margin+20, y+10, fill=ICE)
        self.text(margin+42, y, "OYUN MERKEZİ", 15 if compact else 18, ICE, "bold")

        tab_widths = (110, 108, 75) if compact else (131, 130, 98)
        start = (width-sum(tab_widths))/2
        self.focus_options["sections"] = ["section:" + section for section in self.sections]
        for section, tab_width in zip(self.sections, tab_widths):
            key = "section:"+section
            center = start+tab_width/2
            tags = self.register(key, lambda section=section: self.app.select_section(section))
            active = section == self.app.section
            focused = self.focused(key)
            if focused:
                self.round_box(start+3, y-19, tab_width-6, 37, 15, "#203047", "#9edcff", tags=tags)
            self.text(center, y, section, 16 if compact else 18, ICE if active or focused else MUTED,
                      "bold" if active else "normal", "center", tags=tags)
            if active:
                c.create_line(center-13, y+22, center+13, y+22, fill=BLUE, width=3,
                              capstyle="round", tags=tags)
            start += tab_width

        self.focus_options["toolbar"] = ["search", "menu", "close"]
        for index, (key, command) in enumerate((("search", self.app.open_search),
                                                 ("menu", self.app.quick_menu),
                                                 ("close", self.app.root.destroy))):
            self.circle_control(key, width-margin-16-40*(2-index), y, command, radius=16)
        if self.app.search_shown and not self.app.overlay:
            search_w = min(330, width-2*margin)
            self.round_box(margin, y+35, search_w, 39, 12, "#14233a", "#668ca9")
            self.icon("search", margin+18, y+54, MUTED, ())
            c.create_window(margin+35, y+54, window=self.search,
                            width=search_w-48, height=29, anchor="w")

    def circle_control(self, key, x, y, command, *, glyph=None, radius=20, mark=""):
        tags = self.register(key, command)
        focused = self.focused(key)
        fill, color = (ICE, NIGHT) if focused else ("#142034", ICE)
        self.round_box(x-radius, y-radius, radius*2, radius*2, radius, fill,
                       ICE if focused else "#5c7089", width=2 if focused else 1, tags=tags)
        if mark:
            self.text(x, y, mark, 20, color, anchor="center", tags=tags)
        else:
            self.icon(glyph or key, x, y, color, tags)

    def draw_dock(self, margin, height, width, dock, hints, status=False):
        canvas = self.canvas
        dock_top = height-dock
        canvas.create_rectangle(0, dock_top, width, height, fill="#080c16", outline="")
        canvas.create_line(margin, dock_top, width-margin, dock_top, fill="#29354b")
        x, y = margin, dock_top+dock/2
        compact = width < 940
        for key, caption in hints:
            x += self.pad_icon(key, x, y)+6
            if caption:
                self.text(x, y, caption, 11 if compact else 14, MUTED)
                x += round(len(caption)*(5.5 if compact else 7.5)) + (10 if compact else 17)
        if status and width-x-margin > 155:
            self.hud_limit = min(50, (width-x-margin-14)//7)
            self.hud = self.text(width-margin, y, trim(self.note_text, self.hud_limit),
                                 13, MUTED, anchor="e")

    def draw_controls(self, margin, height, width, dock, game):
        active_label = "Seç"
        if self.app.focus_row == "games" and game:
            active_label = self.app.game_action_label(game)
        elif self.app.focus_row == "toolbar":
            active_label = {"search": "Ara", "menu": "Menü", "close": "Kapat"}.get(
                self.app.focus_keys["toolbar"], active_label,
            )
        hints = [("A", active_label), ("B", "Geri"), ("Y", "Ayrıntılar")]
        if width >= 900:
            hints.append(("X", "Favori"))
        hints.extend((("LB", ""), ("RB", "Sekme"), ("LT", ""), ("RT", "Platform"), ("menu", "Menü")))
        self.draw_dock(margin, height, width, dock, hints, status=True)


    def pad_icon(self, key, x, y):
        c = self.canvas
        ps = self.app.settings.get("pad_icons") == "PlayStation"
        if key in ("A", "B", "X", "Y"):
            legends = {"A": ("×", "#93c5ff"), "B": ("○", "#ffa3bb"),
                       "X": ("□", "#e8acff"), "Y": ("△", "#96ebd4")} if ps else {
                       "A": ("A", "#92efac"), "B": ("B", "#ffa5ae"),
                       "X": ("X", "#9ad5ff"), "Y": ("Y", "#ffe2a1")}
            glyph, tone = legends[key]
            self.round_box(x, y-10, 20, 20, 10, "#16243a", tone)
            self.text(x+10, y, glyph, 14 if ps else 12, tone, "bold", "center")
            return 20
        if key in ("up", "direction"):
            c.create_polygon(x+5,y-9,x+13,y-9,x+13,y-4,x+18,y-4,x+18,y+4,x+13,y+4,
                             x+13,y+9,x+5,y+9,x+5,y+4,x,y+4,x,y-4,x+5,y-4,
                             fill="#20324b", outline="#7891b4")
            c.create_polygon(x+6,y-4,x+9,y-7,x+12,y-4, fill=ICE, outline="")
            if key == "direction":
                c.create_polygon(x+6,y+4,x+9,y+7,x+12,y+4, fill=ICE, outline="")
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

    def play_control(self, key, x, top, caption, command, *, installed=True, active=True, height=50):
        width = max(122, len(caption)*10+58)
        tags = self.register(key, command) if command else ()
        light = active or self.focused(key)
        fill, color = (ICE, NIGHT) if light and command else ("#172437", ICE if command else MUTED)
        self.round_box(x, top, width, height, height/2, fill, "#91dfff" if self.focused(key) else fill,
                       width=2, tags=tags)
        self.icon("play" if installed else "install", x+25, top+height/2, color, tags)
        self.text(x+45, top+height/2, caption, 16 if height < 45 else 18, color, "bold", tags=tags)
        return width

    def draw_feature(self, game, x, width, rail_y):
        narrow = width < 960 or rail_y < 350
        height = self.canvas.winfo_height()
        kicker_y = max(99, min(round(height*.167), rail_y-167))
        if self.app.search_shown:
            kicker_y = max(kicker_y, (40 if height < 650 else 52)+88)
        color = PLATFORM_COLORS[game.platform]
        state = "Yüklü" if game.installed else "Ücretsiz" if self.app.section == "Mağaza" else "Yüklü değil"
        self.text(x, kicker_y, game.platform.upper(), 14 if narrow else 17, color, "bold")
        offset = x+round(len(game.platform)*(8.2 if narrow else 10))+18
        self.round_box(offset-2, kicker_y-2, 4, 4, 2, MUTED)
        self.text(offset+12, kicker_y, state, 14 if narrow else 16, MUTED)

        bottom = rail_y-(53 if narrow else 73)
        control_height = 39 if narrow else 50
        title_y = kicker_y+15
        title_size = min(91, max(32, round(width*.061)), max(29, round((bottom-title_y)*.51)))
        if height < 650:
            title_size = min(title_size, 40)
        title_width = round(width*(.68 if narrow else .57))
        item = self.text(x-2, title_y, trim(game.title, 77), title_size, ICE, "bold", "nw",
                         width=title_width)
        while self.canvas.bbox(item)[3] > bottom-control_height-5 and title_size > 28:
            title_size -= 3
            self.canvas.itemconfigure(item, font=font(title_size, "bold"))
        title_end = self.canvas.bbox(item)[3]
        y = title_end+9
        info = self.art.get(game.key)
        details = info.details if info else None
        meta_size, body_size = (13, 14) if narrow else (15, 18)
        step = 18 if narrow else 25
        action_limit = bottom-control_height
        text_width = min(title_width, round(width*(.59 if narrow else .49)))
        summary = details.summary if details and details.summary else ""
        if details and action_limit-y >= step*2:
            expected = {"Steam": "Steam", "Epic": "Epic Games Store", "Xbox": "Microsoft Store", "GOG": "GOG"}
            source = f"Kaynak: {details.source}" if details.source and details.source != expected.get(game.platform) else ""
            tags = (*details.genres[:1], *details.developers[:1], details.release, source)
            facts = "  ·  ".join(value for value in tags if value)
            if facts:
                line = self.readable_lines(facts, text_width, meta_size, 1)[0]
                self.text(x, y, line, meta_size, "#abd0e9", anchor="nw")
                y += step
        remaining = min(3, max(0, (action_limit-y-8)//step))
        if remaining and (summary or info is None):
            summary = summary or "Mağaza bilgileri yükleniyor…"
            lines = self.readable_lines(summary, text_width, body_size, remaining)
            for line in lines:
                self.text(x, y, line, body_size, "#dce6f5", anchor="nw")
                y += step
        y = min(max(y+9, kicker_y+59), action_limit)

        action = game.play if game.installed else game.install
        focus = []
        if action:
            focus.append("play")
        focus.extend(("details", "favorite"))
        self.focus_options["filters"] = focus
        size = self.play_control("play", x, y, self.app.game_action_label(game),
                                 self.app.activate if action else None, installed=game.installed,
                                 height=control_height)
        center_y = y+control_height/2
        radius = control_height/2
        self.circle_control("details", x+size+radius+12, center_y, self.app.details, glyph="info", radius=radius)
        mark = "★" if self.app.is_favorite(game) else "☆"
        self.circle_control("favorite", x+size+3*radius+22, center_y, self.app.favorite, radius=radius, mark=mark)

    def draw_empty(self, x, width, height):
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
                description = "Mağaza listesi alınamadı."
            else:
                description = "Bu filtreyle eşleşen ücretsiz oyun bulunamadı."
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
            description = ("Filtreyi değiştir veya oyun ekle." if self.app.games
                           else "Tarama tamamlandığında oyunların burada görünür.")
            options = [("manual-add", "Oyun ekle", self.app.add_dialog)]
        options.append(("empty-filters", "Filtreler", lambda: self.app.show_overlay("filters")))
        y = height*.37
        self.text(x, y, title, min(55, width*.063), weight="bold")
        self.text(x, y+49, description, 17, MUTED, width=width-x*2)
        self.focus_options["games"] = [key for key, _, _ in options]
        self.focus_options["filters"] = ["empty-filters"]
        item_x = x
        for index, (key, caption, action) in enumerate(options):
            box = self.play_control(key, item_x, y+83, caption, action, active=index == 0, height=40)
            item_x += box+12
        self.draw_platforms(width, x, y+165)

    def draw_shelf(self, margin, width, y, height):
        games, selected = self.app.visible, self.app.index
        heading_y = y-46
        heading = self.app.group
        tags = self.register("browse-groups", lambda: self.app.show_overlay("groups"))
        focus = self.focus_options["filters"]
        focus.extend(("browse-groups", "shelf-filters"))
        title = self.text(margin, heading_y, heading, 26 if width < 960 else 33,
                          BLUE if self.focused("browse-groups") else ICE, "bold", tags=tags)
        end = self.canvas.bbox(title)[2]
        self.icon("caret", end+12, heading_y+3, BLUE, tags)
        self.text(end+28, heading_y+2, f"{len(games)} oyun", 14, MUTED)

        gap = 16 if width < 960 else 24
        base_width = round(height*2/3)
        usable = width-2*margin-12
        count = max(3, min(9, (usable+gap)//(base_width+gap)))
        controls = width-margin
        self.circle_control("shelf-filters", controls-17, heading_y, lambda: self.app.show_overlay("filters"),
                            glyph="settings", radius=17)
        nav_left = self.draw_platforms(width, margin, heading_y, right=controls-49)
        if len(games) > count and width >= 1050 and nav_left-end > 125:
            if selected+1 < len(games):
                self.circle_control("next", nav_left-30, heading_y, lambda: self.app.move(1), radius=15)
            if selected:
                self.circle_control("previous", nav_left-68, heading_y, lambda: self.app.move(-1), radius=15)
        if selected < self.first or selected >= self.first+count:
            self.first = max(0, selected-count//2)
        self.first = min(self.first, max(0, len(games)-count))
        card_width = min(base_width, (usable-(count-1)*gap)//count)
        for index in range(self.first, min(len(games), self.first+count)):
            game = games[index]
            self.request(game)
            x = margin+6+(index-self.first)*(card_width+gap)
            self.draw_poster(game, index, index == selected, x, y, card_width, height)

    def draw_platforms(self, width, margin, y, *, right=None):
        right = width-margin if right is None else right
        names = self.app.quick_platforms()
        active = self.app.active_platform()
        shown = min(len(names), 2 if width < 940 else 3)
        selected = names.index(active) if active in names else 0
        first = max(0, min(selected - shown//2, len(names)-shown))
        names = names[first:first+shown]
        slot = 69 if width < 940 else 90
        left = right-39-slot*shown
        focus = self.focus_options["filters"]
        for index, name in enumerate(names):
            key = "quick-platform:"+name
            focus.append(key)
            x = left + index*slot
            tags = self.register(key, lambda name=name: self.app.switch_platform(name))
            current = name == active
            focused = self.focused(key)
            if focused:
                self.round_box(x+2, y-15, slot-4, 30, 10, "#203047", "#9edcff", tags=tags)
            self.text(x+slot/2, y-1, name, 14 if width < 940 else 16,
                      ICE if current or focused else MUTED, "bold" if current else "normal", "center", tags=tags)
            if current:
                self.canvas.create_line(x+slot/2-10, y+12, x+slot/2+10, y+12, fill=BLUE,
                                        width=2, capstyle="round", tags=tags)
        focus.append("platform-switch")
        self.circle_control("platform-switch", right-17, y,
                            lambda: self.app.show_overlay("platform-switch"), glyph="groups", radius=16)
        return left

    def draw_panel(self, width, height, dock):
        c = self.canvas
        self.actions.clear()
        self.card_glows.clear()
        if self.scrim_size != (width, height):
            self.scrim_size = (width, height)
            self.scrim = artwork.ImageTk.PhotoImage(
                artwork.Image.new("RGBA", self.scrim_size, (2, 5, 12, 145)), master=c,
            )
        c.create_image(0, 0, image=self.scrim, anchor="nw",
                       tags=self.register("panel-dismiss", self.app.back_overlay))
        panel_width = min(520, max(365, round(width*.42)))
        left = width-panel_width
        c.create_rectangle(left, 0, width, height, fill="#101827", outline="")
        c.create_line(left, 0, left, height-dock, fill="#35486a")
        inset = 38 if width >= 960 else 25
        x = left+inset
        heading = {"menu": "Kontrol merkezi", "filters": "Filtreler",
                   "platforms": "Platformlar", "platform-switch": "Platform değiştir",
                   "groups": "Gruplar"}[self.app.overlay]
        self.text(x, 67, heading, 35 if width >= 960 else 29, ICE, "bold")
        self.circle_control("panel-back", width-inset-16, 67, self.app.back_overlay, glyph="close", radius=16)
        c.create_line(x, 104, width-inset, 104, fill="#27354b")

        items = self.app.overlay_items()
        row_height = 43 if height < 675 else 54
        top = 121
        visible = max(1, (height-dock-top-14)//row_height)
        selected = min(self.app.overlay_index, max(0, len(items)-1))
        start = max(0, min(selected-visible//2, len(items)-visible))
        for index, (title, value, _) in enumerate(items[start:start+visible], start):
            y = top+(index-start)*row_height
            tags = self.register(f"overlay:{index}", lambda index=index: self.app.use_overlay_item(index))
            active = index == selected
            if active:
                self.round_box(x-11, y, panel_width-2*inset+17, row_height-4, 11, "#26364d", "#526e92", tags=tags)
                c.create_line(x-4, y+10, x-4, y+row_height-14, fill=BLUE, width=3, capstyle="round", tags=tags)
            else:
                c.create_rectangle(x-11, y, width-inset+6, y+row_height-4, fill="#101827", outline="", tags=tags)
            self.text(x+9, y+(row_height-4)/2, title, 16 if width < 960 else 18,
                      ICE if active else "#d4dcef", "bold" if active else "normal", tags=tags)
            if value:
                self.text(width-inset-9, y+(row_height-4)/2, value, 13, BLUE if active else MUTED,
                          anchor="e", tags=tags)

    def draw_details(self, width, height, margin, dock):
        app, c = self.app, self.canvas
        game = app.detail_game
        info = self.art.get(game.key)
        narrow = width < 950
        y = 42 if height < 650 else 53
        self.circle_control("detail-back", margin+20, y, app.back_overlay, glyph="previous")
        self.text(margin+48, y, "Ayrıntılar", 16, MUTED)

        content_y = max(99, round(height*.18))
        split = round(width*.52)
        text_width = split-margin-26
        self.text(margin, content_y, game.platform.upper() + ("  ·  Yüklü" if game.installed else "  ·  Yüklü değil"),
                  14, PLATFORM_COLORS[game.platform], "bold")
        title_size = min(66, max(30, round(width*.044)))
        title = self.text(margin-2, content_y+23, trim(game.title, 74), title_size,
                          ICE, "bold", "nw", width=text_width)
        while c.bbox(title)[3] > content_y+145 and title_size > 30:
            title_size -= 3
            c.itemconfigure(title, font=font(title_size, "bold"))
        next_y = c.bbox(title)[3]+18
        details = info.details if info else None
        if details and details.source:
            facts = (
                ("Tür", ", ".join(details.genres[:3])),
                ("Geliştirici", ", ".join(details.developers)),
                ("Yayıncı", ", ".join(details.publishers)),
                ("Mağaza tarihi", details.release),
                ("Oyun biçimi", ", ".join(details.features[:3])),
            )
            for label, value in facts:
                if value:
                    line = self.readable_lines(label + "  ·  " + value, text_width, 13 if narrow else 16, 1)[0]
                    self.text(margin, next_y, line, 13 if narrow else 16, "#bad7f2", anchor="nw")
                    next_y += 19 if narrow else 24
        source = details.source if details else ""
        description = (details.description or details.summary) if details else ""
        if not description:
            description = "Mağaza açıklaması bulunamadı." if info else "Oyun bilgileri yükleniyor…"
        next_y += 7
        body_size = 14 if narrow else 17
        step = 19 if narrow else 24
        room = max(1, (height-dock-108-next_y)//step)
        for line in self.readable_lines(description, text_width, body_size, room):
            self.text(margin, next_y, line, body_size, "#d1dbea", anchor="nw")
            next_y += step
        if source:
            self.text(margin, next_y+13, "Kaynak  ·  " + source, 12 if narrow else 14, MUTED, anchor="nw")

        gallery = app.screenshots()
        if gallery:
            thumb_width = width-margin-split
            thumb_height = min(round(thumb_width*.56), round(height*.41))
            number = app.screenshot_index % len(gallery)
            picture = self.photo(gallery[number], thumb_width, thumb_height, "detail")
            if picture:
                c.create_image(split, content_y, image=picture, anchor="nw")
                c.create_rectangle(split, content_y, split+thumb_width, content_y+thumb_height,
                                   outline="#57718e")
                line = content_y+thumb_height+31
                self.text(split, line, f"Ekran görüntüsü  {number+1} / {len(gallery)}" if info and info.screenshots
                          else "Oyun görseli", 13, MUTED)
                if len(gallery) > 1:
                    self.circle_control("detail-prev", width-margin-57, line, lambda: app.step_screenshot(-1),
                                        glyph="previous", radius=15)
                    self.circle_control("detail-next", width-margin-15, line, lambda: app.step_screenshot(1),
                                        glyph="next", radius=15)

        shelf_y = height-dock-(64 if narrow else 80)
        choices = app.overlay_items()
        self.canvas.create_line(margin, shelf_y-15, width-margin, shelf_y-15, fill="#354460")
        if choices:
            available = width-2*margin
            ideal = [max(94, self.card_font.measure(caption)+33) for caption, _, _ in choices]
            ratio = min(1, available/sum(ideal))
            x = margin
            for index, ((caption, _, _), wanted) in enumerate(zip(choices, ideal)):
                size = int(wanted*ratio)
                tags = self.register(f"detail-action:{index}", lambda index=index: app.use_overlay_item(index))
                active = index == app.overlay_index
                if active:
                    self.round_box(x, shelf_y, size-8, 41, 19, ICE, tags=tags)
                else:
                    c.create_rectangle(x, shelf_y, x+size-8, shelf_y+41, fill=NIGHT, outline="", tags=tags)
                text = caption if ratio == 1 else trim(caption, max(8, (size-12)//7))
                self.text(x+(size-8)/2, shelf_y+20, text,
                          13 if narrow else 15, NIGHT if active else ICE, "bold", "center", tags=tags)
                x += size


    def draw_poster(self, game, index, selected, x, y, width, height):
        c = self.canvas
        key = f"card:{index}"
        tags = self.register(key, lambda: self.launch_card(index))
        edge = PLATFORM_COLORS[game.platform]
        info = self.art.get(game.key)
        lift = 14 if selected else 0
        left, top = x-4*bool(lift), y-lift
        poster_width, poster_height = width+8*bool(lift), height+lift
        self.round_box(left-2, top+2, poster_width+4, poster_height+4, 15,
                       "#080d19", tags=tags)
        photo = self.photo(info.cover if info else None, poster_width, poster_height, "card")
        if photo:
            c.create_image(left, top, image=photo, anchor="nw", tags=tags)
        else:
            self.round_box(left, top, poster_width, poster_height, 14, PANEL, "#3c506e", tags=tags)
            initials = "".join(word[0] for word in game.title.split()[:2]).upper()
            c.create_line(left+12, top+poster_height-26, left+poster_width-12, top+22,
                          fill="#334c6b", width=2, tags=tags)
            self.text(left+poster_width/2, top+poster_height/2, initials, 30, edge, "bold", "center", tags=tags)
        if selected:
            focused = self.app.focus_row == "games"
            self.round_box(left-4, top-4, poster_width+8, poster_height+8, 17,
                           "", "#5888a5" if focused else "#435a75", 3, tags)
            self.round_box(left-1, top-1, poster_width+2, poster_height+2, 14,
                           "", "#dcfaff" if focused else "#7f94ae", 2, tags)
        else:
            glow = self.round_box(left-1, top-1, poster_width+2, poster_height+2, 14,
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
