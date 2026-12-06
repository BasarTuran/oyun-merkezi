from __future__ import annotations

import queue
import time
import tkinter as tk
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import font as tkfont

import artwork
from PIL import ImageColor, ImageDraw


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
    if fill or outline:
        ImageDraw.Draw(surface).rounded_rectangle(
            (0, 0, width-1, height-1), radius=round(radius * EDGE_SCALE),
            fill=fill or None, outline=outline or None, width=max(1, round(line_width * EDGE_SCALE)),
        )
    return surface.resize(size, artwork.Image.Resampling.LANCZOS)


def tint(base, accent, amount):
    rgb = tuple(round(start+(end-start)*amount)
                for start, end in zip(ImageColor.getrgb(base), ImageColor.getrgb(accent)))
    return "#%02x%02x%02x" % rgb


def platform_mark(name, size, color):
    scale = size*EDGE_SCALE/24
    surface = artwork.Image.new("RGBA", (size*EDGE_SCALE, size*EDGE_SCALE))
    draw = ImageDraw.Draw(surface)
    stroke = max(1, round(1.55*scale))

    def points(*coords):
        return tuple(round(value*scale) for value in coords)

    def line(*coords):
        draw.line(points(*coords), fill=color, width=stroke, joint="curve")

    def ring(left, top, right, bottom):
        draw.ellipse(points(left, top, right, bottom), outline=color, width=stroke)

    if name == "Steam":
        line(5, 13, 9, 15, 14, 10)
        ring(13, 5, 20, 12)
        ring(5, 13, 11, 19)
    elif name == "Epic":
        line(6, 5, 18, 5, 18, 15, 12, 19, 6, 15, 6, 5)
        line(14, 8, 10, 8, 10, 14, 14, 14)
        line(10, 11, 13, 11)
    elif name == "Xbox":
        ring(5, 5, 19, 19)
        line(8, 8, 16, 16)
        line(16, 8, 8, 16)
    elif name == "GOG":
        draw.arc(points(5, 5, 19, 19), start=33, end=322, fill=color, width=stroke)
        line(12, 12, 19, 12, 19, 15)
    elif name == "Ubisoft":
        draw.arc(points(4, 4, 20, 20), start=28, end=340, fill=color, width=stroke)
        draw.arc(points(8, 7, 17, 16), start=128, end=425, fill=color, width=stroke)
    elif name == "Yerel":
        draw.rounded_rectangle(points(5, 6, 19, 15), radius=round(scale), outline=color, width=stroke)
        line(12, 15, 12, 18)
        line(8, 18, 16, 18)
    else:
        for x, y in ((7, 7), (14, 7), (7, 14), (14, 14)):
            draw.rounded_rectangle(points(x, y, x+4, y+4), radius=round(scale), fill=color)
    return surface.resize((size, size), artwork.Image.Resampling.LANCZOS)


class ConsoleView:
    def __init__(self, app, sections):
        self.app, self.sections = app, sections
        self.canvas = tk.Canvas(app.root, bg=NIGHT, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<MouseWheel>", lambda event: app.scroll_games(-1 if event.delta > 0 else 1))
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
        self.hover_rings = {}
        self.hovered = None
        self.art = {}
        self.photos = OrderedDict()
        self.shapes = OrderedDict()
        self.frame_shapes = []
        self.requested = set()
        self.results = queue.SimpleQueue()
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="oyun-gorseli")
        self.grid_columns = 1
        self.grid_top_row = 0
        self.grid_rows_visible = 1
        self.menu_columns = 5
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
                focus = (0.57, 0.43) if kind in ("hero", "home-hero") else (0.5, 0.34)
                image = artwork.fitted(path, key[1:3], focus)
                if kind in ("hero", "home-hero"):
                    home = kind == "home-hero"
                    image = artwork.dim(
                        image,
                        lambda x: (max(.18, .99 - .81*x**.88) if home
                                   else max(.04, .98 - .99*x**1.31)),
                        lambda y: max(.92*max(0, 1-y/.18)**1.5,
                                      min(1, max(0, (y-(.42 if home else .37))/.41)**1.34)),
                    )
                elif kind in ("tile", "spotlight"):
                    radius = 19 if kind == "spotlight" else 11
                    image.putalpha(rounded_surface(key[1:3], radius, fill=ICE).getchannel("A"))
                self.photos[key] = artwork.ImageTk.PhotoImage(image, master=self.canvas)
            except (OSError, ValueError):
                return None
            if len(self.photos) > 44:
                self.photos.popitem(last=False)
        self.photos.move_to_end(key)
        return self.photos[key]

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
        if self.hovered in self.hover_rings:
            self.canvas.itemconfigure(self.hover_rings[self.hovered], state="hidden")
        self.hovered = key
        if key in self.hover_rings:
            self.canvas.itemconfigure(self.hover_rings[key], state="normal")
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
        return self.place_shape(key, x, y, lambda: rounded_surface(size, r, fill, outline, width), tags)

    def place_shape(self, key, x, y, render, tags=()):
        photo = self.shapes.get(key)
        if photo is None:
            photo = artwork.ImageTk.PhotoImage(render(), master=self.canvas)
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
        elif name == "power":
            line(0, -8, 0, -1)
            canvas.create_arc(x-7, y-6, x+7, y+8, start=130, extent=280, style="arc",
                              outline=color, width=1.7, tags=tags)
        elif name == "library":
            for left, top in ((-7, -7), (1, -7), (-7, 1), (1, 1)):
                self.round_box(x+left, y+top, 6, 6, 1.3, "", color, tags=tags)
        elif name == "controller":
            self.round_box(x-10, y-5, 20, 11, 4, "", color, width=1.5, tags=tags)
            line(-6, -2, -6, 2)
            line(-8, 0, -4, 0)
            self.round_box(x+3, y-1, 2, 2, 1, color, tags=tags)
            self.round_box(x+6, y+1, 2, 2, 1, color, tags=tags)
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
        self.hover_rings.clear()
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

        home = self.app.section == self.sections[0]
        self.draw_backdrop(game, width, height, home=home)
        if home:
            self.draw_header(width, height, margin, margin)
            self.draw_home(width, height, margin, dock, game)
        else:
            sidebar_width = min(218, max(146, round(width*.151)))
            content_left = margin+sidebar_width+(22 if width < 960 else 39)
            content_right = width-margin
            content_bottom = height-dock-15
            grid_top = min(content_bottom-124, max(273, round(height*(.50 if height < 650 else .465))))
            self.draw_header(width, height, margin, content_left)
            self.draw_sidebar(margin, sidebar_width, height, dock)
            if searching and self.app.search_shown and not self.app.overlay:
                self.search.focus_set()
            if game:
                self.draw_feature(game, content_left, content_right, grid_top)
                self.draw_library(content_left, content_right, grid_top, content_bottom)
            else:
                self.draw_empty(content_left, content_right, height)
        if self.app.overlay:
            if self.app.overlay == "menu":
                self.draw_menu(width, height, margin, dock)
            else:
                self.draw_panel(width, height, dock)
            self.draw_dock(margin, height, width, dock,
                           (("A", "Seç"), ("B", "Geri"), ("direction", "Gezin")))
        else:
            self.draw_controls(margin, height, width, dock, game)

    def draw_backdrop(self, game, width, height, *, home=False):
        info = self.art.get(game.key) if game else None
        path = (info.hero if info else None) or artwork.ASSETS / "gece.png"
        backdrop = self.photo(path, width, height, "home-hero" if home else "hero")
        if backdrop:
            self.canvas.create_image(0, 0, image=backdrop, anchor="nw")

    def draw_home(self, width, height, margin, dock, game):
        if not game:
            self.draw_empty(margin, width-margin, height)
            return

        compact = width < 980 or height < 640
        cols = 2 if compact else 4
        rows = (len(self.app.visible)+cols-1)//cols
        self.grid_columns = cols
        self.grid_rows_visible = rows
        self.grid_top_row = 0
        gap = 12 if compact else 23
        tile_height = min(132, round(height*.154)) if not compact else min(96, max(66, round(height*.12)))
        tile_y = height-dock-16-rows*(tile_height+gap)+gap
        stage_bottom = tile_y-65
        left_width = width-2*margin
        accent = PLATFORM_COLORS[game.platform]
        info = self.art.get(game.key)
        if not compact and info and (info.cover or info.hero):
            portrait_height = min(460, round(height*.47), stage_bottom-102)
            portrait_width = round(portrait_height*.668)
            portrait_x = width-margin-31-portrait_width
            portrait_y = max(102, (stage_bottom-portrait_height+91)//2)
            self.draw_spotlight(info, portrait_x, portrait_y, portrait_width, portrait_height, accent)
            left_width = portrait_x-margin-43
        elif not compact:
            left_width = round(left_width*.65)

        kicker_y = max(100, min(round(height*(.195 if compact else .23)), stage_bottom-133))
        label = game.platform.upper()
        if self.app.settings.get("recent_games", [])[:1] == [game.key]:
            label += "   /   SON AÇILAN"
        elif self.app.is_favorite(game):
            label += "   /   FAVORİ"
        self.round_box(margin, kicker_y-10, 3, 20, 1.5, accent)
        self.text(margin+13, kicker_y, label, 14 if compact else 16, accent, "bold")
        title_y = kicker_y+20
        title_size = min(104, round(width*(.057 if compact else .071)),
                         max(30, round((stage_bottom-title_y)*.54)))
        title = self.text(margin-2, title_y, trim(game.title, 78), title_size, ICE, "bold", "nw",
                          width=left_width)
        button_h = 38 if compact else 53
        button_limit = stage_bottom-button_h
        while self.canvas.bbox(title)[3] > button_limit-3 and title_size > 27:
            title_size -= 3
            self.canvas.itemconfigure(title, font=font(title_size, "bold"))
        text_y = self.canvas.bbox(title)[3]+13
        if info and info.details.summary and button_limit-text_y >= 23:
            summary_limit = min(3, (button_limit-text_y-5)//(19 if compact else 24))
            if summary_limit:
                lines = self.readable_lines(info.details.summary, left_width, 14 if compact else 18,
                                            summary_limit)
                if len(lines) > 1 and len(lines[-1]) <= 6:
                    before, split, last = lines[-2].rpartition(" ")
                    if split:
                        lines[-2] = before
                        lines[-1] = last+" "+lines[-1]
                for text in lines:
                    self.text(margin, text_y, text, 14 if compact else 18, "#dae6f8", anchor="nw")
                    text_y += 19 if compact else 24

        action_y = min(button_limit, text_y+12)
        actions = ["play"] if game.play else []
        self.focus_options["filters"] = actions + ["details", "favorite", "home-library"]
        play_width = self.play_control("play", margin, action_y, "Oyna",
                                       self.app.activate if game.play else None, height=button_h)
        center = action_y+button_h/2
        self.circle_control("details", margin+play_width+29, center, self.app.details, glyph="info",
                            radius=16 if compact else 20)
        mark = "★" if self.app.is_favorite(game) else "☆"
        self.circle_control("favorite", margin+play_width+(68 if compact else 75), center,
                            self.app.favorite, radius=16 if compact else 20, mark=mark)

        banner_y = tile_y-31
        self.text(margin, banner_y, "Hızlı erişim", 23 if compact else 28, ICE, "bold")
        right = width-margin
        jump = self.register("home-library", lambda: self.app.select_section("Kütüphane"))
        focused = self.focused("home-library")
        if focused:
            self.round_box(right-178, banner_y-17, 178, 34, 12, "#203047", BLUE, tags=jump)
        self.text(right-29, banner_y, "Kütüphaneye git", 14 if compact else 16, BLUE,
                  "bold" if focused else "normal", anchor="e", tags=jump)
        self.icon("next", right-13, banner_y, BLUE, jump)
        tile_width = (width-2*margin-(cols-1)*gap)//cols
        for index, shortcut in enumerate(self.app.visible):
            row, col = divmod(index, cols)
            self.request(shortcut)
            x, y = margin+col*(tile_width+gap), tile_y+row*(tile_height+gap)
            if compact:
                self.draw_quick_tile(shortcut, index, x, y, tile_width, tile_height)
            else:
                self.draw_tile(shortcut, index, index == self.app.index, x, y, tile_width, tile_height)

    def draw_quick_tile(self, game, index, x, y, width, height):
        tags = self.register(f"card:{index}", lambda: self.launch_card(index))
        selected = index == self.app.index and self.app.focus_row == "games"
        color = PLATFORM_COLORS[game.platform]
        self.round_box(x, y, width, height, 12, "#17253a" if selected else "#101b2b",
                       ICE if selected else "#304059", width=2 if selected else 1, tags=tags)
        thumb_width = min(116, round((height-10)*1.7))
        info = self.art.get(game.key)
        if info:
            thumb = self.photo(info.hero or info.cover, thumb_width, height-10, "tile")
            if thumb:
                self.canvas.create_image(x+5, y+5, image=thumb, anchor="nw", tags=tags)
        label_x = x+thumb_width+15
        label_width = width-thumb_width-24
        title = self.readable_lines(game.title, label_width, 13, 1)[0]
        self.text(label_x, y+height/2-8, title, 13, ICE, "bold", tags=tags)
        self.text(label_x, y+height/2+11, game.platform, 11, color, tags=tags)

    def draw_spotlight(self, info, x, y, width, height, accent):
        cover = info.cover
        if cover and info.hero:
            try:
                with artwork.Image.open(cover) as image:
                    if image.width > image.height:
                        cover = info.hero
            except OSError:
                cover = info.hero
        photo = self.photo(cover or info.hero, width, height, "spotlight")
        if not photo:
            return
        self.round_box(x+13, y+18, width+10, height+9, 23, "#060c16")
        self.round_box(x-8, y-8, width+16, height+16, 24, "", tint("#152038", accent, .36), 1)
        self.canvas.create_image(x, y, image=photo, anchor="nw")
        self.round_box(x-1, y-1, width+2, height+2, 20, "", tint("#546884", accent, .38), 1)

    def draw_header(self, width, height, margin, content_left):
        c = self.canvas
        compact = width < 960
        y = 40 if height < 650 else 52
        c.create_polygon(margin, y+1, margin+11, y-10, margin+23, y-10, margin+12, y+1, fill=BLUE)
        c.create_polygon(margin+8, y+10, margin+19, y-1, margin+31, y-1, margin+20, y+10, fill=ICE)
        if width >= 850:
            self.text(margin+42, y, "OYUN MERKEZİ", 15 if compact else 18, ICE, "bold")

        tab_widths = (84, 96, 94, 69) if compact else (123, 131, 130, 98)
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
            self.circle_control(key, width-margin-16-40*(2-index), y, command, radius=16,
                                glyph="power" if key == "close" else key)
        if self.app.search_shown and not self.app.overlay:
            search_w = min(330, width-content_left-margin)
            self.round_box(content_left, y+35, search_w, 39, 12, "#14233a", "#668ca9")
            self.icon("search", content_left+18, y+54, MUTED, ())
            c.create_window(content_left+35, y+54, window=self.search,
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
        hints = [("A", active_label), ("B", "Geri"), ("direction", "Gezin"), ("Y", "Ayrıntılar")]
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

    def draw_feature(self, game, x, right, rail_y):
        width = right-x
        narrow = width < 680 or rail_y < 350
        height = self.canvas.winfo_height()
        kicker_y = max(94 if narrow else 103, min(round(height*.12), rail_y-167))
        if self.app.search_shown:
            kicker_y = max(kicker_y, (40 if height < 650 else 52)+88)
        color = PLATFORM_COLORS[game.platform]
        state = "Yüklü" if game.installed else "Ücretsiz" if self.app.section == "Mağaza" else "Yüklü değil"
        self.text(x, kicker_y, game.platform.upper(), 14 if narrow else 17, color, "bold")
        offset = x+round(len(game.platform)*(8.2 if narrow else 10))+18
        self.round_box(offset-2, kicker_y-2, 4, 4, 2, MUTED)
        self.text(offset+12, kicker_y, state, 14 if narrow else 16, MUTED)

        bottom = rail_y-(48 if narrow else 54)
        control_height = 36 if narrow else 48
        title_y = kicker_y+15
        title_size = min(77, max(32, round(width*.068)), max(28, round((bottom-title_y)*.51)))
        if height < 650:
            title_size = min(title_size, 40)
        title_width = round(width*(.96 if narrow else .72))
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
        text_width = round(title_width*(.98 if narrow else .94))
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

    def draw_empty(self, x, right, height):
        width = right-x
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
        self.text(x, y, title, min(55, width*.077), weight="bold")
        self.text(x, y+49, description, 17, MUTED, width=width)
        self.focus_options["games"] = [key for key, _, _ in options]
        self.focus_options["filters"] = ["empty-filters"]
        item_x, item_y = x, y+83
        for index, (key, caption, action) in enumerate(options):
            if item_x + max(122, len(caption)*10+58) > right:
                item_x, item_y = x, item_y+49
            box = self.play_control(key, item_x, item_y, caption, action, active=index == 0, height=40)
            item_x += box+12

    def draw_sidebar(self, x, width, height, dock):
        top = 80 if height < 650 else 96
        bottom = height-dock-15
        active = self.app.active_platform()
        accent = PLATFORM_COLORS.get(active, BLUE)
        self.canvas.create_line(x+width+9, top+10, x+width+9, bottom, fill="#31435b")

        inset = 14 if width < 170 else 18
        self.icon("groups", x+inset+7, top+26, accent, ())
        self.text(x+inset+22, top+26, "PLATFORMLAR", 11 if width < 170 else 13, "#cfddf2", "bold")
        self.canvas.create_line(x+inset, top+47, x+width-inset, top+47, fill="#31435f")
        platforms = self.app.sidebar_platforms()
        self.focus_options["platforms"] = ["sidebar:" + platform for platform in platforms] + ["sidebar-filters"]
        gap = 39 if height < 650 else 49
        for index, platform in enumerate(platforms):
            self.draw_platform_row(platform, x, top+58+index*gap, width, gap-6, platform == active)

        footer_y = bottom-27
        self.canvas.create_line(x+inset, footer_y-23, x+width-inset, footer_y-23, fill="#26364e")
        key = "sidebar-filters"
        tags = self.register(key, lambda: self.app.show_overlay("filters"))
        self.round_box(x+7, footer_y-16, width-14, 32, 9, "", tags=tags)
        if self.focused(key):
            self.round_box(x+7, footer_y-16, width-14, 32, 9, "#263752", BLUE, tags=tags)
        self.icon("settings", x+inset+8, footer_y, "#a6c1e1", tags)
        self.text(x+inset+25, footer_y, "Filtreler", 14, "#cfddf2", tags=tags)

    def draw_platform_row(self, platform, x, y, width, height, selected):
        compact = width < 170
        key = "sidebar:" + platform
        tags = self.register(key, lambda: self.app.switch_platform(platform))
        focused = self.focused(key)
        color = PLATFORM_COLORS.get(platform, BLUE)
        center = y+height/2
        if selected or focused:
            fill = tint("#182338", color, .16 if selected else .08)
            self.round_box(x+7, y, width-14, height, 11, fill,
                           ICE if focused else tint(fill, color, .28), width=1.7 if focused else 1, tags=tags)
            if selected:
                self.round_box(x+7, y+8, 3, height-16, 1.5, color, tags=tags)
        else:
            self.round_box(x+7, y, width-14, height, 11, "", tags=tags)
            hover = self.round_box(x+7, y, width-14, height, 11, "", "#496585", tags=tags)
            self.hover_rings[key] = hover
            if key != self.hovered:
                self.canvas.itemconfigure(hover, state="hidden")

        badge = 25 if compact else 31
        badge_x = x+(14 if compact else 16)
        badge_y = center-badge/2
        badge_fill = tint("#132036", color, .28 if selected else .11)
        self.round_box(badge_x, badge_y, badge, badge, 7, badge_fill,
                       tint(badge_fill, color, .31 if selected else .11), tags=tags)
        mark = badge-2
        self.place_shape(("platform-mark", platform, mark, color), badge_x+1, badge_y+1,
                         lambda: platform_mark(platform, mark, color), tags)
        name = platform if compact else {"Epic": "Epic Games", "Yerel": "Yerel oyunlar"}.get(platform, platform)
        self.text(badge_x+badge+9, center, name, 13 if compact else 16,
                  ICE if selected or focused else "#b8c7dd", "bold" if selected else "normal", tags=tags)

        counts = self.app.platform_counts
        count = sum(counts.values()) if platform == "Tümü" else counts.get(platform, 0)
        if count:
            label = str(count)
            if selected:
                badge_width = 16 + 6*len(label)
                self.round_box(x+width-12-badge_width, center-9, badge_width, 18, 9,
                               tint("#223049", color, .26), tags=tags)
                self.text(x+width-12-badge_width/2, center, label, 11 if compact else 12, ICE,
                          "bold", "center", tags=tags)
            else:
                self.text(x+width-12, center, label, 11 if compact else 12,
                          "#94a8c4", anchor="e", tags=tags)

    def draw_library(self, x, right, y, bottom):
        games, selected = self.app.visible, self.app.index
        width, area = right-x, bottom-y
        heading_y = y-30
        focus = self.focus_options["filters"]
        focus.append("browse-groups")
        tags = self.register("browse-groups", lambda: self.app.show_overlay("groups"))
        heading = "Epic Games" if self.app.group == "Epic" else self.app.group
        title = self.text(x, heading_y, heading, 23 if width < 760 else 28,
                          BLUE if self.focused("browse-groups") else ICE, "bold", tags=tags)
        end = self.canvas.bbox(title)[2]
        self.icon("caret", end+12, heading_y+3, BLUE, tags)
        self.text(end+27, heading_y+1, f"{len(games)} oyun", 13, MUTED)

        gap = 12 if width < 700 else 21
        cols = max(2, min(5, width//(235 if width >= 700 else 215)))
        if 3 <= len(games) <= 8:
            cols = min(cols, (len(games)+1)//2)
        self.grid_columns = cols
        total_rows = (len(games)+cols-1)//cols
        desired_height = 90 if self.canvas.winfo_height() < 650 else 152
        rows = max(1, min(4, area//desired_height, total_rows))
        self.grid_rows_visible = rows
        tile_height = min(198, (area-(rows-1)*gap)//rows)
        pitch = tile_height+gap
        selected_row = selected//cols
        if selected_row < self.grid_top_row:
            self.grid_top_row = selected_row
        elif selected_row >= self.grid_top_row+rows:
            self.grid_top_row = selected_row-rows+1
        self.grid_top_row = min(self.grid_top_row, max(0, total_rows-rows))

        track = 14 if total_rows > rows else 0
        tile_width = min(412, (width-track-(cols-1)*gap)//cols)
        if total_rows > rows:
            bar_x = right-4
            bar_h = rows*pitch-gap
            self.round_box(bar_x, y, 4, bar_h, 2, "#293750")
            thumb_h = max(15, round(bar_h*rows/total_rows))
            pos = round((bar_h-thumb_h)*self.grid_top_row/(total_rows-rows))
            self.round_box(bar_x, y+pos, 4, thumb_h, 2, BLUE)
            self.text(right, heading_y, f"{selected+1} / {len(games)}", 13, MUTED, anchor="e")
        first = self.grid_top_row*cols
        stop = min(len(games), first+rows*cols)
        for index in range(first, stop):
            row, column = divmod(index-first, cols)
            game = games[index]
            self.request(game)
            self.draw_tile(game, index, index == selected, x+column*(tile_width+gap),
                           y+row*pitch, tile_width, tile_height)


    def draw_dimmer(self, width, height):
        self.actions.clear()
        self.hover_rings.clear()
        if self.scrim_size != (width, height):
            self.scrim_size = (width, height)
            self.scrim = artwork.ImageTk.PhotoImage(
                artwork.Image.new("RGBA", self.scrim_size, (2, 5, 12, 153)), master=self.canvas,
            )
        self.canvas.create_image(0, 0, image=self.scrim, anchor="nw",
                                 tags=self.register("panel-dismiss", self.app.back_overlay))

    def draw_menu(self, width, height, margin, dock):
        self.draw_dimmer(width, height)
        self.menu_columns = 4 if width < 980 else 5
        entries = self.app.overlay_items()
        icons = ("library", "groups", "settings", "settings", "add", "refresh",
                 "screen", "controller", "minimize", "power")
        panel_width = min(1010, width-2*margin)
        left = (width-panel_width)//2
        cols = self.menu_columns
        rows = (len(entries)+cols-1)//cols
        compact = height < 650 or width < 980
        step_y = 76 if compact else 105
        panel_h = 72+rows*step_y+12
        top = height-dock-panel_h-16
        self.round_box(left, top, panel_width, panel_h, 26, "#111d31", "#435974")
        self.text(left+27, top+33, "Kontrol merkezi", 23 if compact else 31, ICE, "bold")
        self.circle_control("menu-back", left+panel_width-30, top+32, self.app.back_overlay,
                            glyph="close", radius=15)
        self.canvas.create_line(left+26, top+59, left+panel_width-27, top+59, fill="#293e58")
        step_x = (panel_width-32)/cols
        for index, (label, value, _) in enumerate(entries):
            row, col = divmod(index, cols)
            cell_x = left+16+col*step_x
            cell_y = top+72+row*step_y
            center = cell_x+step_x/2
            tags = self.register(f"overlay:{index}", lambda index=index: self.app.use_overlay_item(index))
            focused = index == self.app.overlay_index
            if focused:
                self.round_box(cell_x+6, cell_y-3, step_x-12, step_y-9, 15, "#263b56", BLUE, tags=tags)
            else:
                self.round_box(cell_x+6, cell_y-3, step_x-12, step_y-9, 15, "", tags=tags)
            radius = 15 if compact else 20
            icon_y = cell_y+(18 if compact else 23)
            self.round_box(center-radius, icon_y-radius, radius*2, radius*2, radius,
                           ICE if focused else "#1e2f47", tags=tags)
            self.icon(icons[index], center, icon_y, NIGHT if focused else BLUE, tags)
            name = "Kapat" if icons[index] == "power" else label
            self.text(center, cell_y+(47 if compact else 58), name, 12 if compact else 15,
                      ICE, "bold" if focused else "normal", "center", tags=tags, width=step_x-14)
            if value and not compact:
                self.text(center, cell_y+80, value, 12, MUTED, anchor="center", tags=tags)

    def draw_panel(self, width, height, dock):
        self.draw_dimmer(width, height)
        c = self.canvas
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


    def draw_tile(self, game, index, selected, x, y, width, height):
        c = self.canvas
        key = f"card:{index}"
        tags = self.register(key, lambda: self.launch_card(index))
        edge = PLATFORM_COLORS[game.platform]
        info = self.art.get(game.key)
        compact = height < 124
        picture_height = height-(29 if compact else 36)
        self.round_box(x, y, width, height, 13, "#142034", "#2c3c58", tags=tags)
        photo = self.photo((info.hero or info.cover) if info else None, width-4, picture_height-2, "tile")
        if photo:
            c.create_image(x+2, y+2, image=photo, anchor="nw", tags=tags)
        else:
            self.round_box(x+2, y+2, width-4, picture_height-2, 11, PANEL, tags=tags)
            initials = "".join(word[0] for word in game.title.split()[:2]).upper()
            c.create_line(x+22, y+picture_height-15, x+width-25, y+17, fill="#364f74", width=2, tags=tags)
            self.text(x+width/2, y+picture_height/2, initials, 23 if compact else 29, edge,
                      "bold", "center", tags=tags)
        if selected:
            focused = self.app.focus_row == "games"
            self.round_box(x-3, y-3, width+6, height+6, 16, "",
                           "#dcfaff" if focused else "#6484a7", 2, tags)
        else:
            glow = self.round_box(x-1, y-1, width+2, height+2, 14, "", BLUE, 2, tags)
            self.hover_rings[key] = glow
            c.itemconfigure(glow, state="hidden")

        status = ""
        if not game.installed:
            status = "Ücretsiz" if self.app.section == "Mağaza" else "Kur"
        elif self.app.is_favorite(game):
            status = "★"
        text_width = width-20-(54 if status else 0)
        title = game.title
        if self.card_font.measure(title) > text_width:
            while title and self.card_font.measure(title.rstrip() + "…") > text_width:
                title = title[:-1]
            title = title.rstrip() + "…"
        line_y = y+picture_height+(height-picture_height)/2
        self.text(x+10, line_y, title, 13 if compact else 16, ICE, "bold", tags=tags)
        if status:
            self.text(x+width-11, line_y, status, 11 if compact else 13, edge, anchor="e", tags=tags)
