#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ColorSpeck Dock — floating script launcher for DaVinci Resolve
ColorSpeck · by LAB. x SUNN. (Trithaset Chaimongkol)

A small always-on-top bar with one dot-matrix icon per script in your
Scripts/Utility folder (and its subfolders). New scripts get a button on the
next rescan — click the sun on the left to rescan.

Install : put this file in the same Utility folder as your other scripts.
Run     : Workspace > Scripts > ColorSpeck > ColorSpeck Dock   (bind a shortcut to it if you like)
Move    : drag it where you want — the position is remembered.

Icons are drawn by this script at launch (pure Python, no extra packages) and
cached in your temp folder. Files starting with "_" or "." are ignored, which
keeps helper cores like _SpeedCore.pyinc out of the bar.
"""

import json
import os
import re
import struct
import sys
import tempfile
import zlib

# ============================== CONFIG ==============================
ALWAYS_ON_TOP   = True
FRAMELESS       = True      # no Windows title bar — drag the dotted grip on the left to move
OPACITY_IDLE    = 0.55      # transparency when the mouse is away (0.1 – 1.0)
OPACITY_HOVER   = 1.0       # when the mouse is over the dock
DEFAULT_POS     = [980, 34] # first-run position (x, y) — after that the last position is used
BUTTON          = 34        # button size in px
ICON            = 24        # icon size in px
EXCLUDE         = []        # file stems to hide, e.g. ["Open FCPXML Conform Assistant"]
ORDER           = []        # stems to pin first, in this order, e.g. ["Grab Stills", "Batch Start TC"]
# ====================================================================

TITLE = "ColorSpeck Dock"
SELF_STEM = "ColorSpeck Dock"

# --- Nothing-style palette ---------------------------------------------------
BG     = "#000000"
CHIP   = "#0e0e0e"
EDGE   = "#262626"
HOVER  = "#e8e8e8"
WHITE  = (242, 242, 242)
RED    = (215, 25, 33)
PURPLE = (139, 92, 246)
GREY   = (90, 90, 90)


# =============================================================================
# Dot-matrix icons (11 x 11).  # = white   r = red   p = purple   g = grey
# =============================================================================
GLYPHS = {
    "still": [   # viewfinder + rec dot
        "###.....###",
        "#.........#",
        "#.........#",
        "...........",
        "....###....",
        "....#r#....",
        "....###....",
        "...........",
        "#.........#",
        "#.........#",
        "###.....###",
    ],
    "clock": [
        "...#####...",
        "..#.....#..",
        ".#...#...#.",
        "#....#....#",
        "#....#....#",
        "#....r##..#",
        "#.........#",
        "#.........#",
        ".#.......#.",
        "..#.....#..",
        "...#####...",
    ],
    "folder": [
        "...........",
        "####.......",
        "#...#######",
        "#.........#",
        "###########",
        "#.........#",
        "#....r....#",
        "#.........#",
        "#.........#",
        "###########",
        "...........",
    ],
    "speed": [
        "...........",
        "#...#......",
        ".#...#.....",
        "..#...#....",
        "...#...#...",
        "....#...#.r",
        "...#...#...",
        "..#...#....",
        ".#...#.....",
        "#...#......",
        "...........",
    ],
    "grade": [   # colour wheel with puck
        "...#####...",
        "..#.....#..",
        ".#.....r.#.",
        "#.........#",
        "#....#....#",
        "#...#.#...#",
        "#....#....#",
        "#.........#",
        ".#.......#.",
        "..#.....#..",
        "...#####...",
    ],
    "balance": [  # sliders
        "...........",
        ".#...#...#.",
        ".#...#...#.",
        ".#...#..###",
        "###..#...#.",
        ".#...#...#.",
        ".#..rrr..#.",
        ".#...#...#.",
        ".#...#...#.",
        ".#...#...#.",
        "...........",
    ],
    "xml": [      # < . >
        "...........",
        "...........",
        "...#...#...",
        "..#.....#..",
        ".#.......#.",
        "#....r....#",
        ".#.......#.",
        "..#.....#..",
        "...#...#...",
        "...........",
        "...........",
    ],
    "close": [
        "...........",
        "...........",
        "..#.....#..",
        "...#...#...",
        "....#.#....",
        ".....r.....",
        "....#.#....",
        "...#...#...",
        "..#.....#..",
        "...........",
        "...........",
    ],

    "cs": [       # ColorSpeck mark: ring + red speck
        "...#####...",
        "..#.....#..",
        ".#.......#.",
        "#.........#",
        "#....r....#",
        "#...rrr...#",
        "#....r....#",
        "#.........#",
        ".#.......#.",
        "..#.....#..",
        "...#####...",
    ],
    "mgr": [      # ColorSpeck Manager: download arrow into tray
        ".....#.....",
        ".....#.....",
        ".....#.....",
        "..#..#..#..",
        "...#.#.#...",
        "....###....",
        ".....#.....",
        "...........",
        "#.........#",
        "#.........#",
        "###########",
    ],
    "mgr_new": [  # same, red arrow = update waiting
        ".....r.....",
        ".....r.....",
        ".....r.....",
        "..r..r..r..",
        "...r.r.r...",
        "....rrr....",
        ".....r.....",
        "...........",
        "#.........#",
        "#.........#",
        "###########",
    ],
    "sun": [      # SUNN. mark
        ".....p.....",
        ".p...p...p.",
        "..p.....p..",
        "....rrr....",
        "...rrrrr...",
        "pp.rrrrr.pp",
        "...rrrrr...",
        "....rrr....",
        "..p.....p..",
        ".p...p...p.",
        ".....p.....",
    ],
}

# frames that can hold two initials (used when several scripts share one icon)
FRAMES = {
    "circle": [
        "...#####...",
        "..#.....#..",
        ".#.......#.",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        ".#.......#.",
        "..#.....#..",
        "...#####...",
    ],
    "square": [
        ".#########.",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        "#.........#",
        ".#########.",
    ],
}

FONT3x5 = {
    "A": ["###", "#.#", "###", "#.#", "#.#"], "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": ["###", "#..", "#..", "#..", "###"], "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"], "F": ["###", "#..", "##.", "#..", "#.."],
    "G": ["###", "#..", "#.#", "#.#", "###"], "H": ["#.#", "#.#", "###", "#.#", "#.#"],
    "I": ["###", ".#.", ".#.", ".#.", "###"], "J": ["..#", "..#", "..#", "#.#", "###"],
    "K": ["#.#", "#.#", "##.", "#.#", "#.#"], "L": ["#..", "#..", "#..", "#..", "###"],
    "M": ["#.#", "###", "###", "#.#", "#.#"], "N": ["##.", "#.#", "#.#", "#.#", "#.#"],
    "O": ["###", "#.#", "#.#", "#.#", "###"], "P": ["###", "#.#", "###", "#..", "#.."],
    "Q": ["###", "#.#", "#.#", "###", "..#"], "R": ["##.", "#.#", "##.", "#.#", "#.#"],
    "S": ["###", "#..", "###", "..#", "###"], "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "U": ["#.#", "#.#", "#.#", "#.#", "###"], "V": ["#.#", "#.#", "#.#", "#.#", ".#."],
    "W": ["#.#", "#.#", "###", "###", "#.#"], "X": ["#.#", "#.#", ".#.", "#.#", "#.#"],
    "Y": ["#.#", "#.#", ".#.", ".#.", ".#."], "Z": ["###", "..#", ".#.", "#..", "###"],
    "0": ["###", "#.#", "#.#", "#.#", "###"], "1": [".#.", "##.", ".#.", ".#.", "###"],
    "2": ["###", "..#", "###", "#..", "###"], "3": ["###", "..#", "###", "..#", "###"],
    "4": ["#.#", "#.#", "###", "..#", "..#"], "5": ["###", "#..", "###", "..#", "###"],
    "6": ["###", "#..", "###", "#.#", "###"], "7": ["###", "..#", "..#", "..#", "..#"],
    "8": ["###", "#.#", "###", "#.#", "###"], "9": ["###", "#.#", "###", "..#", "###"],
}

# keyword -> icon, first match wins (balance before grade: "Auto Balance Pregrade")
RULES = [
    (r"grab|still", "still", "square"),
    (r"start.?tc|timecode|(^|[^a-z])tc([^a-z]|$)", "clock", "circle"),
    (r"bin|folder", "folder", "square"),
    (r"speed", "speed", "square"),
    (r"balance|pregrade", "balance", "square"),
    (r"grade|color|colour", "grade", "circle"),
    (r"fcpxml|xml|conform", "xml", "square"),
]


def glyph_with_initials(frame, text):
    rows = [list(r) for r in FRAMES[frame]]
    letters = [c for c in text.upper() if c in FONT3x5][:2] or ["?"]
    width = len(letters) * 3 + (len(letters) - 1)
    x0 = (11 - width) // 2
    y0 = 3
    for i, ch in enumerate(letters):
        bitmap = FONT3x5.get(ch, FONT3x5["0"])
        for dy, line in enumerate(bitmap):
            for dx, bit in enumerate(line):
                if bit == "#":
                    rows[y0 + dy][x0 + i * 4 + dx] = "r" if i == 1 else "#"
    return ["".join(r) for r in rows]


def render_png(glyph, path, cell=4, margin=0.5):
    """Write the glyph as an RGBA PNG with anti-aliased round dots."""
    n = len(glyph)
    size = int(round((n + margin * 2) * cell))
    radius = cell * 0.40
    colours = {"#": WHITE, "r": RED, "p": PURPLE, "g": GREY}
    px = bytearray(size * size * 4)
    ss = 4  # supersampling
    offs = [(i + 0.5) / ss for i in range(ss)]
    for gy, line in enumerate(glyph):
        for gx, ch in enumerate(line):
            col = colours.get(ch)
            if not col:
                continue
            cx = (gx + margin + 0.5) * cell
            cy = (gy + margin + 0.5) * cell
            for y in range(int(cy - radius) - 1, int(cy + radius) + 2):
                for x in range(int(cx - radius) - 1, int(cx + radius) + 2):
                    if not (0 <= x < size and 0 <= y < size):
                        continue
                    hit = 0
                    for oy in offs:
                        for ox in offs:
                            if (x + ox - cx) ** 2 + (y + oy - cy) ** 2 <= radius * radius:
                                hit += 1
                    if hit:
                        i = (y * size + x) * 4
                        a = int(255 * hit / (ss * ss))
                        if a > px[i + 3]:
                            px[i:i + 4] = bytes((col[0], col[1], col[2], a))
    raw = b"".join(b"\x00" + bytes(px[y * size * 4:(y + 1) * size * 4]) for y in range(size))

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(png)


# =============================================================================
# Script discovery
# =============================================================================
def utility_dirs():
    dirs = []
    try:
        dirs.append(os.path.dirname(os.path.abspath(__file__)))
    except Exception:
        pass
    sub = os.path.join("Blackmagic Design", "DaVinci Resolve")
    appdata = os.environ.get("APPDATA")
    programdata = os.environ.get("PROGRAMDATA")
    home = os.path.expanduser("~")
    if appdata:
        dirs.append(os.path.join(appdata, sub, "Support", "Fusion", "Scripts", "Utility"))
    if programdata:
        dirs.append(os.path.join(programdata, sub, "Fusion", "Scripts", "Utility"))
    dirs.append(os.path.join(home, "Library", "Application Support", sub, "Fusion", "Scripts", "Utility"))
    dirs.append(os.path.join("/Library", "Application Support", sub, "Fusion", "Scripts", "Utility"))
    out, seen = [], set()
    for d in dirs:
        key = os.path.normcase(os.path.normpath(d))
        if os.path.isdir(d) and key not in seen:
            seen.add(key)
            out.append(d)
    return out


def find_scripts():
    """[(group, stem, path)] — group "" for the Utility root, else the subfolder name."""
    found, seen = [], set()
    for root_dir in utility_dirs():
        for cur, dirnames, files in os.walk(root_dir):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "_")))
            rel = os.path.relpath(cur, root_dir)
            group = "" if rel == "." else rel.replace("\\", "/")
            for f in sorted(files, key=str.lower):
                stem, ext = os.path.splitext(f)
                if ext.lower() not in (".py", ".lua"):
                    continue
                if f.startswith((".", "_")) or stem == SELF_STEM or stem in EXCLUDE:
                    continue
                key = (group.lower(), stem.lower())
                if key in seen:
                    continue
                seen.add(key)
                found.append((group, stem, os.path.join(cur, f)))

    def sort_key(item):
        group, stem, _ = item
        pin = ORDER.index(stem) if stem in ORDER else len(ORDER)
        return (pin, group != "", group.lower(), stem.lower())

    return sorted(found, key=sort_key)


def pretty(stem):
    return re.sub(r"\s+", " ", stem.replace("_", " ")).strip()


def initials_for(stem, group):
    name = pretty(stem)
    if " - " in name:
        name = name.split(" - ", 1)[1]
    words = [w for w in re.split(r"[^A-Za-z0-9]+", name) if w]
    if group:
        gw = {w.lower() for w in re.split(r"[^A-Za-z0-9]+", group) if w}
        rest = [w for w in words if w.lower() not in gw]
        words = rest or words
    if len(words) >= 2:
        return words[0][0] + words[1][0]
    return (words[0][:2] if words else "?")


def build_icons(scripts):
    """Return {path: icon_png} plus the sun logo path."""
    cache = os.path.join(tempfile.gettempdir(), "colorspeck_dock_icons")
    os.makedirs(cache, exist_ok=True)

    picks = []
    for group, stem, path in scripts:
        hay = (group + " " + stem).lower()
        icon, frame = None, "square"
        for pattern, name, fr in RULES:
            if re.search(pattern, hay):
                icon, frame = name, fr
                break
        picks.append((group, stem, path, icon, frame))

    counts = {}
    for p in picks:
        if p[3]:
            counts[p[3]] = counts.get(p[3], 0) + 1

    result = {}
    for group, stem, path, icon, frame in picks:
        if icon and counts[icon] == 1:
            glyph, key = GLYPHS[icon], icon
        else:
            ini = initials_for(stem, group)
            glyph = glyph_with_initials(frame, ini)
            key = "%s_%s" % (frame, re.sub(r"[^A-Za-z0-9]", "", ini.upper()) or "X")
        out = os.path.join(cache, key + ".png")
        render_png(glyph, out)
        result[path] = out

    extras = {}
    for name in ("cs", "mgr", "mgr_new", "close"):
        extras[name] = os.path.join(cache, name + ".png")
        render_png(GLYPHS[name], extras[name])
    return result, extras


# =============================================================================
# ColorSpeck updates — compare the installed version with the latest GitHub release
# =============================================================================
REPO = "mutesonix/ColorSpeck"
CHECK_EVERY = 6 * 3600


def _vt(v):
    try:
        return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3])
    except Exception:
        return (0,)


def installed_version():
    for d in utility_dirs():
        for p in (os.path.join(d, "colorspeck.json"), os.path.join(d, "ColorSpeck", "colorspeck.json")):
            try:
                with open(p, encoding="utf-8") as fh:
                    return json.load(fh).get("version", "")
            except Exception:
                pass
    return ""


def latest_version():
    """Latest release tag, cached for CHECK_EVERY seconds; never blocks long."""
    import time
    cache = os.path.join(tempfile.gettempdir(), "colorspeck_update.json")
    try:
        with open(cache, encoding="utf-8") as fh:
            c = json.load(fh)
        if time.time() - c.get("t", 0) < CHECK_EVERY:
            return c.get("v", "")
    except Exception:
        pass
    v = ""
    try:
        import urllib.request
        req = urllib.request.Request("https://api.github.com/repos/%s/releases/latest" % REPO,
                                     headers={"User-Agent": "ColorSpeck-Dock", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=2.5) as r:
            v = json.loads(r.read().decode("utf-8")).get("tag_name", "").lstrip("v")
    except Exception:
        v = ""
    try:
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"t": time.time(), "v": v}, fh)
    except Exception:
        pass
    return v


def manager_exe():
    cands = []
    la = os.environ.get("LOCALAPPDATA")
    if la:
        cands.append(os.path.join(la, "Programs", "ColorSpeck", "ColorSpeck.exe"))
    cands.append("/Applications/ColorSpeck.app")
    for c in cands:
        if os.path.exists(c):
            return c
    return ""


def update_state():
    have, want = installed_version(), latest_version()
    newer = bool(have and want and _vt(want) > _vt(have))
    return have, want, newer


# =============================================================================
# Position memory
# =============================================================================
def prefs_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "colorspeck_dock.json")


def load_pos():
    try:
        with open(prefs_path(), encoding="utf-8") as fh:
            pos = json.load(fh).get("pos")
            if isinstance(pos, list) and len(pos) == 2:
                return [int(pos[0]), int(pos[1])]
    except Exception:
        pass
    return list(DEFAULT_POS)


def save_pos(pos):
    try:
        with open(prefs_path(), "w", encoding="utf-8") as fh:
            json.dump({"pos": [int(pos[0]), int(pos[1])]}, fh)
    except Exception:
        pass


# =============================================================================
# Dock window
# =============================================================================
QSS = """
QWidget {{ background-color: {bg}; }}
QPushButton {{
    background-color: {chip}; border: 1px solid {edge}; border-radius: 9px;
}}
QPushButton:hover {{ border: 1px solid {hover}; }}
QPushButton:pressed {{ background-color: #d71921; border: 1px solid #d71921; }}
QToolTip {{ background-color: #111; color: #eee; border: 1px solid {edge}; padding: 4px; }}
""".format(bg=BG, chip=CHIP, edge=EDGE, hover=HOVER)


class Dock(object):
    def __init__(self):
        g = globals()
        self.resolve = g.get("resolve")
        self.fusion = g.get("fusion") or g.get("fu")
        self.bmd = g.get("bmd")
        if self.fusion is None and self.resolve is not None:
            self.fusion = self.resolve.Fusion()
        if self.bmd is None or self.fusion is None:
            raise RuntimeError("Run this from Workspace > Scripts inside Resolve.")
        self.ui = self.fusion.UIManager
        self.dispatcher = self.bmd.UIDispatcher(self.ui)
        self.build_no = 0
        self.rescan = False
        self.quit = False

    # ---------------------------------------------------------------- build
    def build(self):
        self.build_no += 1
        self.win_id = "ColorSpeckDock%d" % self.build_no
        self.title = "%s %d" % (TITLE, self.build_no)
        ui = self.ui

        scripts = find_scripts()
        icons, extra = build_icons(scripts)
        self.targets = {}
        self.drag = None
        self.drop_time = 0.0

        def icon_button(bid, png, tip):
            return ui.Button({
                "ID": bid, "Icon": ui.Icon({"File": png}), "IconSize": [ICON, ICON],
                "ToolTip": tip, "Flat": False,
                "MinimumSize": [BUTTON, BUTTON], "MaximumSize": [BUTTON, BUTTON],
            })

        def divider():
            return ui.Label({"MinimumSize": [1, BUTTON - 12], "MaximumSize": [1, BUTTON - 12],
                             "StyleSheet": "background-color: %s;" % EDGE})

        grip = ui.Button({
            "ID": "grip", "Text": "\u22ee\u22ee", "ToolTip": "click to move \u00b7 click again to drop", "Flat": True,
            "MinimumSize": [14, BUTTON], "MaximumSize": [14, BUTTON],
            "StyleSheet": "QPushButton { color: #5a5a5a; font-size: 15px; background: transparent;"
                          " border: none; } QPushButton:hover { color: #e8e8e8; }"
                          " QPushButton:pressed { color: #d71921; background: transparent; border: none; }",
        })

        row = [grip, icon_button("logo", extra["cs"], "ColorSpeck Dock \u2014 click to rescan scripts"),
               divider()]
        last_group = None
        n_div = 1
        for i, (group, stem, path) in enumerate(scripts):
            if last_group is not None and group != last_group:
                row.append(divider())
                n_div += 1
            last_group = group
            bid = "s%d" % i
            tip = pretty(stem) + (("   \u00b7   " + group) if group else "")
            row.append(icon_button(bid, icons[path], tip))
            self.targets[bid] = path
        row.append(divider())
        n_div += 1
        have, want, newer = update_state()
        self.newer = newer
        if newer:
            tip = "ColorSpeck %s is out (you have %s) \u2014 click to update" % (want, have)
        else:
            tip = "ColorSpeck Manager" + ((" \u00b7 v" + have) if have else "")
        row.append(icon_button("mgrBtn", extra["mgr_new" if newer else "mgr"], tip))
        row.append(icon_button("closeBtn", extra["close"], "close dock"))

        margin, spacing = 8, 6
        n_items = len(scripts) + 3 + n_div + 1
        width = margin * 2 + 14 + (len(scripts) + 3) * BUTTON + n_div * 1 + (n_items + 1) * spacing + 24
        height = BUTTON + 22
        self.size = [width, height]
        x, y = load_pos()

        flags = {"Window": True}
        if ALWAYS_ON_TOP:
            flags["WindowStaysOnTopHint"] = True
        if FRAMELESS:
            flags["FramelessWindowHint"] = True
            flags["Tool"] = True          # keeps it off the taskbar
        self.window = self.dispatcher.AddWindow(
            {"ID": self.win_id, "WindowTitle": self.title, "WindowFlags": flags,
             "Geometry": [x, y, width, height], "StyleSheet": QSS,
             "WindowOpacity": OPACITY_IDLE,
             "Events": {"Close": True, "Enter": True, "Leave": True},
             "Margin": 0, "Spacing": 0},
            [ui.VGroup({"Margin": 0, "Spacing": 0}, [
                ui.VGap(0, 1),
                ui.HGroup({"Margin": 0, "Spacing": spacing,
                           "MinimumSize": [0, BUTTON], "MaximumSize": [16777215, BUTTON]},
                          [ui.HGap(margin)] + row + [ui.HGap(margin)]),
                ui.VGap(0, 1),
            ])],
        )

        on = self.window.On
        win_ev = getattr(on, self.win_id)
        win_ev.Close = self.on_close
        for name, fn in (("Enter", self.on_enter), ("Leave", self.on_leave)):
            try:
                setattr(win_ev, name, fn)
            except Exception:
                pass
        on.logo.Clicked = self.on_rescan
        on.closeBtn.Clicked = self.on_close
        on.mgrBtn.Clicked = self.on_manager
        on.grip.Clicked = self.on_grip_click
        for bid in self.targets:
            getattr(on, bid).Clicked = self.on_launch

        if not scripts:
            print("[ColorSpeck Dock] No scripts found next to ColorSpeck Dock.py")

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def xy(value):
        if value is None:
            return None
        try:
            if isinstance(value, dict):
                if "X" in value:
                    return [int(value["X"]), int(value["Y"])]
                if "x" in value:
                    return [int(value["x"]), int(value["y"])]
                vals = [value[k] for k in sorted(value)]
                return [int(vals[0]), int(vals[1])]
            return [int(value[0]), int(value[1])]
        except Exception:
            return None

    def set_opacity(self, value):
        try:
            self.window.WindowOpacity = value
        except Exception:
            pass

    def move_to(self, x, y):
        try:
            self.window.Move([x, y])
            return
        except Exception:
            pass
        try:
            self.window.Geometry = [x, y, self.size[0], self.size[1]]
        except Exception:
            pass

    def current_pos(self):
        try:
            geo = self.window.Geometry
            if isinstance(geo, dict):
                geo = [geo[k] for k in sorted(geo)]
            return [int(geo[0]), int(geo[1])]
        except Exception:
            return None

    def remember(self):
        pos = self.current_pos()
        if pos:
            save_pos(pos)

    # ---------------------------------------------------------------- events
    def on_enter(self, ev):
        self.set_opacity(OPACITY_HOVER)

    def on_leave(self, ev):
        if not self.drag:
            self.set_opacity(OPACITY_IDLE)

    def on_grip_click(self, ev):
        """Click the grip once to pick the dock up, move the mouse, click again to drop.
        Esc puts it back where it was."""
        import time
        if time.time() - self.drop_time < 0.6:
            return  # the drop click lands on the grip itself — ignore it
        self.drag = True
        self.set_opacity(OPACITY_HOVER)
        print("[ColorSpeck Dock] moving \u2014 click to drop, Esc to cancel")
        try:
            if os.name == "nt":
                self.follow_windows()
            elif sys.platform == "darwin":
                self.follow_mac()
        except Exception as exc:
            print("[ColorSpeck Dock] move failed: %s" % exc)
        self.drop_time = time.time()
        self.drag = None
        self.remember()

    def follow_windows(self):
        import ctypes
        import ctypes.wintypes as wt
        import time
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = wt.HWND
        hwnd = user32.FindWindowW(None, self.title)
        if not hwnd:
            print("[ColorSpeck Dock] can't find window '%s'" % self.title)
            return
        rect, start, pt = wt.RECT(), wt.POINT(), wt.POINT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        user32.GetCursorPos(ctypes.byref(start))
        SWP = 0x0001 | 0x0004 | 0x0010   # NOSIZE | NOZORDER | NOACTIVATE

        def down(vk):
            return user32.GetAsyncKeyState(vk) & 0x8000

        def place(x, y):
            user32.SetWindowPos(hwnd, None, x, y, 0, 0, SWP)

        t0 = time.time()
        while down(0x01) and time.time() - t0 < 1:   # wait for the pick-up click to finish
            time.sleep(0.01)
        t0 = time.time()
        while time.time() - t0 < 30:
            if down(0x1B):                             # Esc -> put it back
                place(rect.left, rect.top)
                return
            user32.GetCursorPos(ctypes.byref(pt))
            place(rect.left + pt.x - start.x, rect.top + pt.y - start.y)
            if down(0x01):                             # drop
                while down(0x01):
                    time.sleep(0.01)
                return
            time.sleep(0.008)

    def follow_mac(self):
        import ctypes
        import time

        class CGPoint(ctypes.Structure):
            _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

        cg = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        cg.CGEventCreate.restype = ctypes.c_void_p
        cg.CGEventCreate.argtypes = [ctypes.c_void_p]
        cg.CGEventGetLocation.restype = CGPoint
        cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
        cg.CGEventSourceButtonState.restype = ctypes.c_bool
        cg.CGEventSourceButtonState.argtypes = [ctypes.c_int, ctypes.c_int]
        cg.CGEventSourceKeyState.restype = ctypes.c_bool
        cg.CGEventSourceKeyState.argtypes = [ctypes.c_int, ctypes.c_uint16]
        cg.CFRelease.argtypes = [ctypes.c_void_p]

        def mouse():
            e = cg.CGEventCreate(None)
            p = cg.CGEventGetLocation(e)
            cg.CFRelease(e)
            return p.x, p.y

        def down():
            return cg.CGEventSourceButtonState(0, 0)

        start = self.current_pos()
        if not start:
            return
        mx, my = mouse()
        t0 = time.time()
        while down() and time.time() - t0 < 1:
            time.sleep(0.01)
        t0 = time.time()
        while time.time() - t0 < 30:
            if cg.CGEventSourceKeyState(0, 53):        # Esc
                self.move_to(start[0], start[1])
                return
            x, y = mouse()
            self.move_to(int(start[0] + x - mx), int(start[1] + y - my))
            if down():
                while down():
                    time.sleep(0.01)
                return
            time.sleep(0.012)

    def on_close(self, ev):
        self.remember()
        self.quit = True
        self.rescan = False
        self.dispatcher.ExitLoop()

    def on_manager(self, ev):
        exe = manager_exe()
        if not exe:
            print("[ColorSpeck Dock] ColorSpeck Manager is not installed \u2014 get it from "
                  "https://github.com/%s/releases/latest" % REPO)
            return
        try:
            import subprocess
            if exe.endswith(".app"):
                subprocess.Popen(["open", exe])
            else:
                subprocess.Popen([exe])
        except Exception as exc:
            print("[ColorSpeck Dock] could not open the Manager: %s" % exc)

    def on_rescan(self, ev):
        self.remember()
        self.rescan = True
        self.dispatcher.ExitLoop()

    def on_launch(self, ev):
        self.remember()
        try:
            bid = ev["who"]
        except Exception:
            bid = None
        path = self.targets.get(bid)
        if not path:
            return
        name = os.path.basename(path)
        print("[ColorSpeck Dock] run: " + name)
        try:
            if path.lower().endswith(".lua"):
                self.fusion.RunScript(path)
                return
            env = {
                "__name__": "__main__", "__file__": path, "__builtins__": __builtins__,
                "resolve": self.resolve, "fusion": self.fusion, "fu": self.fusion, "bmd": self.bmd,
                "app": self.fusion,
            }
            with open(path, encoding="utf-8") as fh:
                code = compile(fh.read(), path, "exec")
            exec(code, env)
        except SystemExit:
            pass
        except Exception as exc:
            print("[ColorSpeck Dock] %s failed: %s" % (name, exc))
        finally:
            try:
                self.window.Show()
                self.set_opacity(OPACITY_IDLE)
            except Exception:
                pass

    # ---------------------------------------------------------------- loop
    def run(self):
        # A launched script runs its own UIDispatcher loop; when it exits, Resolve can
        # end ours too. So only stop when the dock itself was closed.
        self.quit = False
        self.build()
        self.window.Show()
        import time
        fast = 0
        while True:
            self.rescan = False
            t0 = time.time()
            self.dispatcher.RunLoop()
            if self.quit:
                break
            fast = fast + 1 if time.time() - t0 < 0.05 else 0
            if fast > 20:   # loop keeps dying instantly — give up instead of spinning
                print("[ColorSpeck Dock] event loop stopped responding, closing")
                break
            if self.rescan:
                self.window.Hide()
                self.build()
            self.window.Show()
        self.window.Hide()


if __name__ == "__main__":
    try:
        Dock().run()
    except Exception as error:
        print("[ColorSpeck Dock] failed: %s" % error)
        raise
