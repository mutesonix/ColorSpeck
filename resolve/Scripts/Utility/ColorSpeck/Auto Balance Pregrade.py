#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto Balance Pregrade for DaVinci Resolve — v1.0
Run from: Workspace > Scripts > Utility > ColorSpeck > Auto Balance Pregrade

What it does
------------
For each target clip it measures the ACTUAL image the way the scopes do, then
writes a per-channel CDL that pulls the clip to a neutral starting point:

  black point  -> per channel, so a colour cast in the shadows is removed
  mid level    -> per channel, so the average of the frame becomes neutral grey
  highlights   -> checked, and the whole correction is scaled back if the
                  correction would clip above the ceiling

How it measures, and why this is not Resolve's Auto Balance
-----------------------------------------------------------
The Resolve scripting API cannot read the scopes and cannot read pixels. So the
script grabs a Gallery still of the clip (Resolve's own decode + colour
management — exactly what the Waveform/Parade shows), exports it as a PPM, and
computes a per-channel histogram in Python. The correction is then built from
the 10th percentile and the mean of each channel, not from the absolute
min/max that Resolve's Auto Balance keys off. That is the whole difference:
a couple of hot pixels or one specular hit no longer defines your black and
white point, and the strength of the result is adjustable.

The correction lands on node 1 of a dedicated Color Version named PREGRADE_AUTO,
so nothing you already did is overwritten and you can keep working: add node 2
and onward for the creative pass, or switch versions to compare.

Known limits, stated plainly
----------------------------
* Grey-world assumption. Making the frame's average neutral is wrong for a
  deliberately warm sunset or a single-colour set. Lower "White balance" to
  50-70% for those, or run per shot instead of per timeline.
* It reads the timeline output at the playhead, so a clip sitting under an
  opaque clip on a higher track cannot be measured. Those are skipped and
  listed.
* Any grade already present in the version being measured is baked into the
  measurement. Re-running converges rather than double-correcting, because
  node 1 is reset to identity before each measurement.
* Drop-frame timelines are handled, but verify one clip before trusting a
  batch run on an unusual frame rate.
"""

import glob
import os
import shutil
import tempfile
import time

SCRIPT_TITLE = "Auto Balance Pregrade"
VERSION_NAME = "PREGRADE_AUTO"
NODE_INDEX = "1"

# Still formats to try, in order. Both are parseable in pure Python: PPM is a
# 15-byte header plus raw RGB, BMP is a fixed header plus bottom-up BGR rows.
# Resolve does not report which formats its build accepts, so we negotiate.
PREFERRED_FORMATS = ("ppm", "bmp")
PROBE_FORMATS = ("ppm", "bmp", "tif", "png", "jpg", "dpx")
EXPORT_WAIT_SECONDS = 3.0

IDENTITY_CDL = {
    "NodeIndex": NODE_INDEX,
    "Slope": "1.0 1.0 1.0",
    "Offset": "0.0 0.0 0.0",
    "Power": "1.0 1.0 1.0",
    "Saturation": "1.0",
}

# analysis window: ignore the outer 10% so letterbox bars and vignettes
# do not define the black point
CROP = 0.10
ROW_SAMPLES = 200
COL_SAMPLES = 360
LOW_PERCENTILE = 0.10
HIGH_PERCENTILE = 0.90

SLOPE_LIMITS = (0.35, 3.0)
OFFSET_LIMITS = (-0.35, 0.35)
# Hard ceiling on the gain the fit may ask for. A 2-point fit on flat log
# footage will happily ask for 5x, which wrecks the shot; 2.5x is the point
# where a pre-grade stays usable.
MAX_GAIN = 2.5
# If a black+mid fit has to be held below this fraction of itself, the source is
# flat or log encoded and the fit is the wrong tool: fall back to mid only.
FIT_FALLBACK_SCALE = 0.5

MODE_TWO_POINT = 0
MODE_MID_ONLY = 1

# --- palette (matches Batch_Start_TC) ----------------------------------------
BG = "#1b1b1d"
PANEL = "#232327"
FIELD = "#2a2a30"
LINE = "#3a3a42"
TEXT = "#d9d9de"
MUTED = "#8b8b94"
ACCENT = "#6fb3c0"
OK = "#7fb069"
BAD = "#d2686c"

WINDOW_QSS = """
* {{ color: {text}; }}
QWidget {{ background-color: {bg}; }}
QLabel {{ background-color: transparent; }}
QLineEdit, QComboBox, QTextEdit, QSpinBox {{
    background-color: {field}; border: 1px solid {line};
    border-radius: 2px; padding: 4px 6px; selection-background-color: {accent};
}}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {accent}; }}
QPushButton {{
    background-color: {panel}; border: 1px solid {line};
    border-radius: 2px; padding: 5px 10px;
}}
QPushButton:hover {{ border: 1px solid {accent}; }}
QPushButton:pressed {{ background-color: {field}; }}
QCheckBox {{ background-color: transparent; }}
QSlider::groove:horizontal {{ background: {field}; height: 4px; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {accent}; width: 12px; margin: -5px 0; border-radius: 6px;
}}
QSlider::sub-page:horizontal {{ background: {accent}; height: 4px; border-radius: 2px; }}
""".format(text=TEXT, bg=BG, field=FIELD, line=LINE, accent=ACCENT, panel=PANEL)


# ---------------------------------------------------------------- resolve glue
def get_resolve_context():
    try:
        resolve_obj = resolve  # noqa: F821 - injected by Resolve
    except NameError:
        try:
            import DaVinciResolveScript as dvr_script
            resolve_obj = dvr_script.scriptapp("Resolve")
        except Exception as exc:
            raise RuntimeError(
                "Could not connect to DaVinci Resolve. Run this from "
                "Workspace > Scripts inside Resolve."
            ) from exc
    if not resolve_obj:
        raise RuntimeError("No active DaVinci Resolve instance was found.")

    try:
        fusion_obj = fusion  # noqa: F821
    except NameError:
        fusion_obj = resolve_obj.Fusion()

    try:
        bmd_obj = bmd  # noqa: F821
    except NameError as exc:
        raise RuntimeError(
            "This window needs Resolve's internal UI API. Run it from "
            "Workspace > Scripts, not an external terminal."
        ) from exc

    return resolve_obj, fusion_obj, bmd_obj


# ---------------------------------------------------------------- timecode
def frames_to_tc(frame, fps, drop_frame):
    nominal = int(round(fps))
    if nominal <= 0:
        nominal = 24
    frame = int(frame)

    if drop_frame and nominal % 30 == 0 and abs(fps - nominal) > 0.001:
        dropped = int(nominal / 30) * 2
        frames_per_10min = nominal * 600 - dropped * 9
        frames_per_min = nominal * 60 - dropped
        tens = frame // frames_per_10min
        rest = frame % frames_per_10min
        if rest >= dropped:
            frame += dropped * 9 * tens + dropped * ((rest - dropped) // frames_per_min)
        else:
            frame += dropped * 9 * tens
        separator = ";"
    else:
        separator = ":"

    ff = frame % nominal
    seconds = frame // nominal
    ss = seconds % 60
    mm = (seconds // 60) % 60
    hh = (seconds // 3600) % 24
    return "%02d:%02d:%02d%s%02d" % (hh, mm, ss, separator, ff)


# ---------------------------------------------------------------- image stats
def read_ppm_histograms(path):
    """Return [histR, histG, histB] of 256 bins each, from the central crop."""
    with open(path, "rb") as handle:
        data = handle.read()

    if data[:2] not in (b"P6",):
        raise RuntimeError("unsupported still format (expected binary PPM)")

    # header: P6 <w> <h> <maxval>, whitespace separated, # comments allowed
    fields = []
    index = 2
    while len(fields) < 3:
        while index < len(data) and data[index:index + 1].isspace():
            index += 1
        if data[index:index + 1] == b"#":
            while index < len(data) and data[index:index + 1] not in (b"\n", b"\r"):
                index += 1
            continue
        start = index
        while index < len(data) and not data[index:index + 1].isspace():
            index += 1
        fields.append(int(data[start:index]))
    index += 1  # single whitespace after maxval

    width, height, maxval = fields
    bytes_per_sample = 1 if maxval < 256 else 2
    pixel_bytes = 3 * bytes_per_sample
    row_bytes = width * pixel_bytes

    x0 = int(width * CROP)
    x1 = max(x0 + 1, int(width * (1.0 - CROP)))
    y0 = int(height * CROP)
    y1 = max(y0 + 1, int(height * (1.0 - CROP)))
    ystep = max(1, (y1 - y0) // ROW_SAMPLES)
    xstep = max(1, (x1 - x0) // COL_SAMPLES)

    histograms = [[0] * 256, [0] * 256, [0] * 256]
    for y in range(y0, y1, ystep):
        base = index + y * row_bytes
        row = data[base + x0 * pixel_bytes: base + x1 * pixel_bytes]
        for channel in range(3):
            plane = row[channel * bytes_per_sample::pixel_bytes]  # high byte if 16-bit
            if xstep > 1:
                plane = plane[::xstep]
            histogram = histograms[channel]
            for value in plane:
                histogram[value] += 1
    return histograms


def read_bmp_histograms(path):
    """Same job as read_ppm_histograms, for uncompressed 24/32-bit BMP."""
    with open(path, "rb") as handle:
        data = handle.read()

    if data[:2] != b"BM":
        raise RuntimeError("not a BMP")

    def u32(offset):
        return int.from_bytes(data[offset:offset + 4], "little", signed=False)

    def i32(offset):
        return int.from_bytes(data[offset:offset + 4], "little", signed=True)

    pixel_offset = u32(10)
    width = i32(18)
    height = i32(22)
    bits = int.from_bytes(data[28:30], "little")
    compression = u32(30)
    if bits not in (24, 32) or compression not in (0, 3):
        raise RuntimeError("unsupported BMP (%d bpp, compression %d)" % (bits, compression))

    bottom_up = height > 0
    height = abs(height)
    pixel_bytes = bits // 8
    row_bytes = ((width * pixel_bytes + 3) // 4) * 4

    x0 = int(width * CROP)
    x1 = max(x0 + 1, int(width * (1.0 - CROP)))
    y0 = int(height * CROP)
    y1 = max(y0 + 1, int(height * (1.0 - CROP)))
    ystep = max(1, (y1 - y0) // ROW_SAMPLES)
    xstep = max(1, (x1 - x0) // COL_SAMPLES)

    histograms = [[0] * 256, [0] * 256, [0] * 256]
    for y in range(y0, y1, ystep):
        source_row = (height - 1 - y) if bottom_up else y
        base = pixel_offset + source_row * row_bytes
        row = data[base + x0 * pixel_bytes: base + x1 * pixel_bytes]
        for channel in range(3):
            plane = row[2 - channel::pixel_bytes]  # BMP stores BGR
            if xstep > 1:
                plane = plane[::xstep]
            histogram = histograms[channel]
            for value in plane:
                histogram[value] += 1
    return histograms


def read_image_histograms(path):
    extension = os.path.splitext(path)[1].lower()
    if extension in (".ppm", ".pnm"):
        return read_ppm_histograms(path)
    if extension == ".bmp":
        return read_bmp_histograms(path)
    raise RuntimeError("no pure-Python reader for %s" % extension)


def histogram_stats(histogram):
    total = sum(histogram)
    if total == 0:
        return None
    weighted = 0
    for value, count in enumerate(histogram):
        weighted += value * count
    mean = weighted / total / 255.0

    def percentile(fraction):
        wanted = total * fraction
        running = 0
        for value, count in enumerate(histogram):
            running += count
            if running >= wanted:
                return value / 255.0
        return 1.0

    return {
        "low": percentile(LOW_PERCENTILE),
        "mean": mean,
        "high": percentile(HIGH_PERCENTILE),
    }


# ---------------------------------------------------------------- cdl maths
def clamp(value, limits):
    return max(limits[0], min(limits[1], value))


def fit_channels(stats, settings, two_point):
    """Fit one channel each, then find the largest uniform scale (<= 1) that
    respects the gain cap, the highlight ceiling and the offset limit.

    Scaling uniformly and recomputing the offsets from the black anchor is what
    keeps white balance intact. Clamping a single channel on its own would
    reintroduce the cast the fit just removed.
    """
    target_mid = settings["mid"]
    target_black = settings["black"]
    ceiling = settings["ceiling"]

    base = []
    anchored = two_point
    for channel in stats:
        span = channel["mean"] - channel["low"]
        if two_point and span >= 0.02:
            base.append((target_mid - target_black) / span)
        else:
            anchored = False
            base.append(target_mid / max(channel["mean"], 0.01))

    if two_point and not anchored:
        # at least one channel was too flat to fit two points
        base = [target_mid / max(channel["mean"], 0.01) for channel in stats]

    scale = 1.0
    for index, channel in enumerate(stats):
        slope = base[index]
        if slope <= 0:
            continue
        scale = min(scale, MAX_GAIN / slope)
        if anchored:
            span = channel["high"] - channel["low"]
            if span > 0:
                scale = min(scale, (ceiling - target_black) / (slope * span))
            if channel["low"] > 0:
                # keep the anchored offset inside its limit
                scale = min(scale, (target_black - OFFSET_LIMITS[0]) / (channel["low"] * slope))
        elif channel["high"] > 0:
            scale = min(scale, ceiling / (slope * channel["high"]))
    scale = max(0.05, min(1.0, scale))

    slopes = []
    offsets = []
    for index, channel in enumerate(stats):
        slope = base[index] * scale
        slopes.append(slope)
        offsets.append(target_black - channel["low"] * slope if anchored else 0.0)
    return slopes, offsets, scale, anchored


def build_cdl(stats, settings):
    """stats: list of 3 dicts (R, G, B). Returns (slopes, offsets, notes)."""
    notes = []
    two_point = settings["mode"] == MODE_TWO_POINT
    slopes, offsets, scale, anchored = fit_channels(stats, settings, two_point)

    if two_point and (not anchored or scale < FIT_FALLBACK_SCALE):
        # A flat or log-encoded source asks for a gain the shot cannot take.
        # Balance the midtones instead and leave the black point alone.
        notes.append("source too flat for a black+mid fit, used mid only")
        slopes, offsets, scale, anchored = fit_channels(stats, settings, False)

    if scale < 0.995:
        notes.append("held at %.0f%% of the raw fit (gain cap %.1fx / highlights)"
                     % (scale * 100, MAX_GAIN))

    # split into white balance and exposure so each can be dialled back
    wb = settings["wb_strength"]
    exposure = settings["exposure_strength"]
    product = slopes[0] * slopes[1] * slopes[2]
    geometric_mean = abs(product) ** (1.0 / 3.0) if product > 0 else 1.0
    mean_offset = sum(offsets) / 3.0

    final_slopes = []
    final_offsets = []
    for index in range(3):
        ratio = slopes[index] / geometric_mean if geometric_mean > 0 else 1.0
        delta = offsets[index] - mean_offset
        slope = (geometric_mean ** exposure) * (ratio ** wb)
        offset = mean_offset * exposure + delta * wb
        final_slopes.append(clamp(slope, SLOPE_LIMITS))
        final_offsets.append(clamp(offset, OFFSET_LIMITS))

    return final_slopes, final_offsets, notes


def predict(stats, slopes, offsets):
    return [max(0.0, min(1.0, stats[i]["mean"] * slopes[i] + offsets[i])) for i in range(3)]


# ---------------------------------------------------------------- app
class AutoBalanceApp(object):
    def __init__(self):
        self.resolve, self.fusion, self.bmd = get_resolve_context()
        self.ui = self.fusion.UIManager
        self.dispatcher = self.bmd.UIDispatcher(self.ui)
        self.log_lines = []

        ui = self.ui
        mono = ui.Font({"Family": "Consolas", "PixelSize": 12})

        # Layout rule: never cap the height of anything holding text. A
        # MaximumSize shorter than the wrapped text makes rows overlap and
        # pushes the button bar off the bottom of the window.
        def row(label_text, control, hint=None, height=30):
            children = [
                ui.Label({
                    "Text": label_text,
                    "MinimumSize": [104, height],
                    "MaximumSize": [104, height],
                    "StyleSheet": "color: %s;" % MUTED,
                    "Alignment": {"AlignRight": True, "AlignVCenter": True},
                }),
                control,
            ]
            if hint is not None:
                children.append(hint)
            children.append(ui.HGap(0, 1))
            return ui.HGroup({"Spacing": 10,
                              "MinimumSize": [0, height],
                              "MaximumSize": [16777215, height]}, children)

        def hint(text_value):
            return ui.Label({
                "Text": text_value,
                "StyleSheet": "color: %s;" % MUTED,
                "MinimumSize": [300, 26], "MaximumSize": [16777215, 30],
            })

        self.window = self.dispatcher.AddWindow(
            {
                "ID": "AutoBalanceWindow",
                "WindowTitle": SCRIPT_TITLE,
                "Geometry": [180, 90, 880, 820],
                "Spacing": 0,
                "Margin": 0,
                "StyleSheet": WINDOW_QSS,
            },
            [
                ui.VGroup(
                    {"Spacing": 10, "Margin": 18},
                    [
                        ui.Label({
                            "Text": "Auto Balance Pregrade",
                            "StyleSheet": "font-size: 17px; font-weight: 600;",
                            "MinimumSize": [0, 26], "MaximumSize": [16777215, 26],
                        }),
                        ui.Label({
                            "Text": "Measures each clip from a Gallery still, then writes a "
                                    "per-channel CDL on node 1 of a PREGRADE_AUTO version. "
                                    "Analyse first, read the numbers, then apply.",
                            "WordWrap": True,
                            "StyleSheet": "color: %s;" % MUTED,
                            "MinimumSize": [0, 40], "MaximumSize": [16777215, 60],
                        }),
                        ui.VGap(2),
                        row("Timeline", ui.Label({"ID": "timelineLabel", "Text": "-",
                                                  "Font": mono})),
                        row("Target", ui.ComboBox({"ID": "scopeCombo",
                                                   "MinimumSize": [360, 28],
                                                   "MaximumSize": [360, 28]})),
                        row("Fit", ui.ComboBox({"ID": "modeCombo",
                                                "MinimumSize": [360, 28],
                                                "MaximumSize": [360, 28]})),
                        row("Still folder",
                            ui.LineEdit({"ID": "folderField", "Text": "", "Font": mono,
                                         "PlaceholderText": "blank = system temp folder",
                                         "MinimumSize": [360, 28],
                                         "MaximumSize": [360, 28]}),
                            hint("stills are written here while measuring, then deleted")),
                        ui.VGap(4),
                        row("Mid target",
                            ui.LineEdit({"ID": "midField", "Text": "43.5", "Font": mono,
                                         "MinimumSize": [76, 28], "MaximumSize": [76, 28]}),
                            hint("IRE, where the frame average lands (43.5 = mid grey)")),
                        row("Black target",
                            ui.LineEdit({"ID": "blackField", "Text": "2.0", "Font": mono,
                                         "MinimumSize": [76, 28], "MaximumSize": [76, 28]}),
                            hint("IRE, where the 10th percentile lands (keep above 0)")),
                        row("Clip ceiling",
                            ui.LineEdit({"ID": "ceilingField", "Text": "98.0", "Font": mono,
                                         "MinimumSize": [76, 28], "MaximumSize": [76, 28]}),
                            hint("IRE, correction scales back before the 90th percentile passes it")),
                        row("White balance",
                            ui.Slider({"ID": "wbSlider", "Orientation": "Horizontal",
                                       "Minimum": 0, "Maximum": 100, "Value": 100,
                                       "MinimumSize": [280, 24], "MaximumSize": [280, 24]}),
                            ui.Label({"ID": "wbValue", "Text": "100%", "Font": mono,
                                      "MinimumSize": [64, 26], "MaximumSize": [64, 26]})),
                        row("Exposure",
                            ui.Slider({"ID": "exposureSlider", "Orientation": "Horizontal",
                                       "Minimum": 0, "Maximum": 100, "Value": 100,
                                       "MinimumSize": [280, 24], "MaximumSize": [280, 24]}),
                            ui.Label({"ID": "exposureValue", "Text": "100%", "Font": mono,
                                      "MinimumSize": [64, 26], "MaximumSize": [64, 26]})),
                        ui.Label({
                            "Text": "Report",
                            "StyleSheet": "color: %s;" % MUTED,
                            "MinimumSize": [0, 18], "MaximumSize": [16777215, 18],
                        }),
                        ui.TextEdit({
                            "ID": "logBox",
                            "PlainText": "Open the Color page, park on the clip or pick a track, "
                                         "then click Analyse.",
                            "ReadOnly": True,
                            "Font": mono,
                            "MinimumSize": [0, 200],
                        }),
                        ui.HGroup(
                            {"Spacing": 8, "MinimumSize": [0, 38],
                             "MaximumSize": [16777215, 38]},
                            [
                                ui.Button({"ID": "refreshButton", "Text": "Refresh",
                                           "MinimumSize": [88, 34], "MaximumSize": [88, 34]}),
                                ui.Button({"ID": "clearButton", "Text": "Remove PREGRADE_AUTO",
                                           "MinimumSize": [176, 34], "MaximumSize": [176, 34]}),
                                ui.Button({"ID": "probeButton", "Text": "Test still export",
                                           "MinimumSize": [136, 34], "MaximumSize": [136, 34]}),
                                ui.HGap(0, 1),
                                ui.Button({"ID": "analyseButton", "Text": "Analyse",
                                           "MinimumSize": [104, 34], "MaximumSize": [104, 34]}),
                                ui.Button({"ID": "applyButton", "Text": "Analyse + apply",
                                           "MinimumSize": [142, 34], "MaximumSize": [142, 34],
                                           "StyleSheet": "background-color: %s; color: #14181a;"
                                                         " font-weight: 600; border: 1px solid %s;"
                                                         % (ACCENT, ACCENT)}),
                                ui.Button({"ID": "closeButton", "Text": "Close",
                                           "MinimumSize": [80, 34], "MaximumSize": [80, 34]}),
                            ],
                        ),
                    ],
                )
            ],
        )

        self.items = self.window.GetItems()
        self.items["modeCombo"].AddItem("Black + mid (full neutral pass)")
        self.items["modeCombo"].AddItem("Mid only (keep the original black point)")
        self.items["modeCombo"].CurrentIndex = MODE_TWO_POINT

        self.window.On.AutoBalanceWindow.Close = self.on_close
        self.window.On.closeButton.Clicked = self.on_close
        self.window.On.refreshButton.Clicked = self.on_refresh
        self.window.On.analyseButton.Clicked = self.on_analyse
        self.window.On.applyButton.Clicked = self.on_apply
        self.window.On.clearButton.Clicked = self.on_clear
        self.window.On.probeButton.Clicked = self.on_probe
        self.window.On.wbSlider.ValueChanged = self.on_wb_changed
        self.window.On.exposureSlider.ValueChanged = self.on_exposure_changed

        self.populate_scope()

    # ------------------------------------------------------------------ helpers
    def log(self, text=""):
        self.log_lines.append(text)
        try:
            print(text)
        except Exception:
            pass

    def flush_log(self):
        self.items["logBox"].PlainText = "\n".join(self.log_lines)

    def reset_log(self):
        self.log_lines = []

    def on_wb_changed(self, event):
        self.items["wbValue"].Text = "%d%%" % int(self.items["wbSlider"].Value)

    def on_exposure_changed(self, event):
        self.items["exposureValue"].Text = "%d%%" % int(self.items["exposureSlider"].Value)

    def context(self):
        project = self.resolve.GetProjectManager().GetCurrentProject()
        if not project:
            raise RuntimeError("No Resolve project is open.")
        timeline = project.GetCurrentTimeline()
        if not timeline:
            raise RuntimeError("No active timeline.")
        return project, timeline

    def populate_scope(self):
        try:
            project, timeline = self.context()
            self.items["timelineLabel"].Text = "%s  |  %s fps" % (
                timeline.GetName(), project.GetSetting("timelineFrameRate"))
            combo = self.items["scopeCombo"]
            try:
                combo.Clear()
            except Exception:
                pass
            combo.AddItem("Current clip at the playhead")
            for track in range(1, int(timeline.GetTrackCount("video")) + 1):
                combo.AddItem("All clips on V%d" % track)
            combo.CurrentIndex = 0
        except Exception as exc:
            self.items["timelineLabel"].Text = "-"
            self.reset_log()
            self.log("Error: %s" % exc)
            self.flush_log()

    def read_settings(self):
        def ire(field, fallback):
            try:
                return float(self.items[field].Text.strip()) / 100.0
            except Exception:
                return fallback

        return {
            "mid": max(0.05, min(0.9, ire("midField", 0.435))),
            "black": max(0.0, min(0.2, ire("blackField", 0.02))),
            "ceiling": max(0.5, min(1.0, ire("ceilingField", 0.98))),
            "mode": int(self.items["modeCombo"].CurrentIndex),
            "wb_strength": float(self.items["wbSlider"].Value) / 100.0,
            "exposure_strength": float(self.items["exposureSlider"].Value) / 100.0,
        }

    def collect_targets(self, timeline):
        index = int(self.items["scopeCombo"].CurrentIndex)
        if index <= 0:
            item = timeline.GetCurrentVideoItem()
            if not item:
                raise RuntimeError("No clip at the playhead. Open the Color page and park on a clip.")
            return [(item, 0)]
        track = index
        items = timeline.GetItemListInTrack("video", track) or []
        return [(item, track) for item in items]

    # ------------------------------------------------------------------ analysis
    def export_still(self, album, still, folder, formats):
        """Try each format, and both path spellings, until a file appears.

        ExportStills returns before the file is necessarily on disk, so the
        return value alone is not trustworthy: we poll the folder.
        """
        attempts = []
        variants = [folder.replace("\\", "/"), folder]
        for image_format in formats:
            for variant in variants:
                before = set(glob.glob(os.path.join(folder, "*")))
                returned = None
                error = ""
                try:
                    returned = album.ExportStills([still], variant, "ab", image_format)
                except Exception as exc:
                    error = " exc=%s" % exc

                deadline = time.time() + EXPORT_WAIT_SECONDS
                files = []
                while time.time() < deadline:
                    files = sorted(set(glob.glob(os.path.join(folder, "*"))) - before)
                    if files:
                        break
                    time.sleep(0.2)

                if files:
                    return files[0], attempts
                attempts.append("%s returned %s%s, no file written"
                                % (image_format, returned, error))
                if variant == variants[-1]:
                    break
        return None, attempts

    def probe_export(self):
        """Grab one still and report exactly which formats this build writes."""
        self.reset_log()
        try:
            project, timeline = self.context()
        except Exception as exc:
            self.log("Error: %s" % exc)
            self.flush_log()
            return

        folder = self.export_folder()
        self.resolve.OpenPage("color")
        item = timeline.GetCurrentVideoItem()
        self.log("Still export probe")
        self.log("Folder: %s" % folder)
        self.log("Folder writable by Python: %s" % self.folder_is_writable(folder))
        self.log("Clip at playhead: %s" % (item.GetName() if item else "none"))

        still = None
        try:
            still = timeline.GrabStill()
        except Exception as exc:
            self.log("GrabStill raised: %s" % exc)
        if not still:
            self.log("GrabStill returned nothing — park the playhead on a clip on the Color page.")
            self.flush_log()
            return
        self.log("GrabStill: ok")

        gallery = project.GetGallery()
        album = gallery.GetCurrentStillAlbum() if gallery else None
        self.log("Current still album: %s" % (album.GetLabel() if album else "none"))
        if not album:
            self.flush_log()
            return

        self.log("-" * 70)
        for image_format in PROBE_FORMATS:
            path, attempts = self.export_still(album, still, folder, (image_format,))
            if path:
                size = os.path.getsize(path)
                readable = "yes"
                try:
                    read_image_histograms(path)
                except Exception as exc:
                    readable = "no (%s)" % exc
                self.log("%-4s wrote %-40s %8d bytes | parseable: %s"
                         % (image_format, os.path.basename(path), size, readable))
                try:
                    os.remove(path)
                except Exception:
                    pass
            else:
                self.log("%-4s %s" % (image_format, attempts[0] if attempts else "no file"))
        self.log("-" * 70)
        try:
            album.DeleteStills([still])
        except Exception:
            pass
        self.log("Any format marked parseable can drive the analysis. Send this back if none are.")
        self.flush_log()

    @staticmethod
    def folder_is_writable(folder):
        try:
            if not os.path.isdir(folder):
                os.makedirs(folder)
            probe = os.path.join(folder, "ab_write_test.txt")
            with open(probe, "w") as handle:
                handle.write("ok")
            os.remove(probe)
            return "yes"
        except Exception as exc:
            return "no (%s)" % exc

    def export_folder(self):
        try:
            value = self.items["folderField"].Text.strip()
        except Exception:
            value = ""
        if value:
            try:
                if not os.path.isdir(value):
                    os.makedirs(value)
                return value
            except Exception:
                pass
        return tempfile.mkdtemp(prefix="resolve_ab_")

    def measure(self, project, timeline, item, temp_dir, fps, drop_frame):
        """Grab a still of the clip and return per-channel stats."""
        start = int(item.GetStart())
        duration = int(item.GetDuration())
        target_frame = start + max(0, duration // 2)
        timecode = frames_to_tc(target_frame, fps, drop_frame)

        if not timeline.SetCurrentTimecode(timecode):
            return None, "could not move the playhead to %s" % timecode

        current = timeline.GetCurrentVideoItem()
        if not current or current.GetUniqueId() != item.GetUniqueId():
            return None, "hidden behind a clip on a higher track, or unreachable at %s" % timecode

        still = timeline.GrabStill()
        if not still:
            return None, "GrabStill failed"

        album = project.GetGallery().GetCurrentStillAlbum()
        path, attempts = self.export_still(album, still, temp_dir, PREFERRED_FORMATS)
        try:
            album.DeleteStills([still])
        except Exception:
            pass

        if not path:
            return None, "still export failed — " + " | ".join(attempts)

        try:
            histograms = read_image_histograms(path)
        except Exception as exc:
            return None, "still unreadable: %s" % exc
        finally:
            try:
                os.remove(path)
            except Exception:
                pass

        stats = [histogram_stats(histogram) for histogram in histograms]
        if any(entry is None for entry in stats):
            return None, "empty histogram"
        return stats, None

    def run_pass(self, apply_changes):
        self.reset_log()
        try:
            project, timeline = self.context()
            settings = self.read_settings()
            targets = self.collect_targets(timeline)
        except Exception as exc:
            self.log("Error: %s" % exc)
            self.flush_log()
            return

        fps = float(project.GetSetting("timelineFrameRate") or 24)
        drop_frame = str(project.GetSetting("timelineDropFrameTimecode") or "0") == "1"

        self.resolve.OpenPage("color")
        entry_timecode = timeline.GetCurrentTimecode()
        temp_dir = self.export_folder()
        owns_temp_dir = os.path.basename(temp_dir).startswith("resolve_ab_")

        self.log("%s — %s" % (SCRIPT_TITLE, "apply" if apply_changes else "analyse only"))
        self.log("Fit: %s | mid %.1f IRE | black %.1f IRE | ceiling %.1f IRE | WB %.0f%% | exposure %.0f%%"
                 % ("black+mid" if settings["mode"] == MODE_TWO_POINT else "mid only",
                    settings["mid"] * 100, settings["black"] * 100, settings["ceiling"] * 100,
                    settings["wb_strength"] * 100, settings["exposure_strength"] * 100))
        self.log("-" * 92)
        self.log("clip                              before RGB        after RGB         slope RGB")
        self.log("-" * 92)

        done = 0
        skipped = []
        try:
            for item, track in targets:
                name = (item.GetName() or "?")[:32]

                if apply_changes:
                    try:
                        if not item.AddVersion(VERSION_NAME, 0):
                            item.LoadVersionByName(VERSION_NAME, 0)
                        else:
                            item.LoadVersionByName(VERSION_NAME, 0)
                        item.SetCDL(IDENTITY_CDL)
                    except Exception as exc:
                        skipped.append("%s — version setup failed: %s" % (name, exc))
                        continue

                stats, error = self.measure(project, timeline, item, temp_dir, fps, drop_frame)
                if stats is None:
                    skipped.append("%s — %s" % (name, error))
                    continue

                slopes, offsets, notes = build_cdl(stats, settings)
                after = predict(stats, slopes, offsets)

                if apply_changes:
                    cdl = {
                        "NodeIndex": NODE_INDEX,
                        "Slope": "%.4f %.4f %.4f" % tuple(slopes),
                        "Offset": "%.4f %.4f %.4f" % tuple(offsets),
                        "Power": "1.0 1.0 1.0",
                        "Saturation": "1.0",
                    }
                    ok = False
                    try:
                        ok = item.SetCDL(cdl)
                    except Exception as exc:
                        notes.append("SetCDL error: %s" % exc)
                    if not ok:
                        skipped.append("%s — SetCDL refused the values" % name)
                        continue

                done += 1
                self.log("%-33s %5.1f %5.1f %5.1f   %5.1f %5.1f %5.1f   %.3f %.3f %.3f%s"
                         % (name,
                            stats[0]["mean"] * 100, stats[1]["mean"] * 100, stats[2]["mean"] * 100,
                            after[0] * 100, after[1] * 100, after[2] * 100,
                            slopes[0], slopes[1], slopes[2],
                            ("  [" + "; ".join(notes) + "]") if notes else ""))
        finally:
            if owns_temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
            if entry_timecode:
                try:
                    timeline.SetCurrentTimecode(entry_timecode)
                except Exception:
                    pass

        self.log("-" * 92)
        if apply_changes:
            self.log("Applied to %d clip(s) on node 1 of the %s version." % (done, VERSION_NAME))
            self.log("Numbers are IRE. Grade on from node 2, or switch versions to compare.")
        else:
            self.log("Measured %d clip(s). Nothing was changed." % done)
        if skipped:
            self.log("")
            self.log("Skipped %d:" % len(skipped))
            for line in skipped[:40]:
                self.log("  - " + line)
        self.flush_log()

    # ------------------------------------------------------------------ handlers
    def on_refresh(self, event):
        self.populate_scope()

    def on_analyse(self, event):
        self.run_pass(False)

    def on_apply(self, event):
        self.run_pass(True)

    def on_probe(self, event):
        self.probe_export()

    def on_clear(self, event):
        self.reset_log()
        try:
            project, timeline = self.context()
            targets = self.collect_targets(timeline)
        except Exception as exc:
            self.log("Error: %s" % exc)
            self.flush_log()
            return

        removed = 0
        for item, _track in targets:
            try:
                if item.DeleteVersionByName(VERSION_NAME, 0):
                    removed += 1
            except Exception:
                pass
        self.log("Removed the %s version from %d clip(s)." % (VERSION_NAME, removed))
        self.log("Other versions and grades were not touched.")
        self.flush_log()

    def on_close(self, event):
        self.dispatcher.ExitLoop()

    def run(self):
        self.window.Show()
        self.dispatcher.RunLoop()
        self.window.Hide()


if __name__ == "__main__":
    try:
        AutoBalanceApp().run()
    except Exception as error:
        try:
            print("%s failed: %s" % (SCRIPT_TITLE, error))
        except Exception:
            pass
        raise
