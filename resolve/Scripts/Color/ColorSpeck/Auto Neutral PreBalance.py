#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Auto Neutral PreBalance for DaVinci Resolve Studio.

DaVinci YRGB + Sony S-Gamut3/S-Log3 workflow:
  01 Input CST: S-Gamut3/S-Log3 -> DaVinci Wide Gamut/Intermediate
  02 PREBAL: blank serial node owned by this script
  03 Output CST: DWG/Intermediate -> Rec.709 Gamma 2.4
  04+ Creative grade

Select sources in the Media Pool. The script maps them to the active timeline,
samples a Color-page thumbnail at each clip's midpoint, and writes conservative
ASC-CDL slopes to the PREBAL node. It never edits your CST or look nodes.
"""

import base64
import math
import statistics
import time

TITLE = "Auto Neutral PreBalance"
IDENTITY = {
    "Slope": "1.000000 1.000000 1.000000",
    "Offset": "0.000000 0.000000 0.000000",
    "Power": "1.000000 1.000000 1.000000",
    "Saturation": "1.000000",
}


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def values(v):
    if v is None:
        return []
    return list(v.values()) if isinstance(v, dict) else list(v)


def uid(obj):
    if obj is None:
        return None
    for name in ("GetMediaId", "GetUniqueId"):
        try:
            x = getattr(obj, name)()
            if x:
                return str(x)
        except Exception:
            pass
    return str(id(obj))


def num(text, name, lo, hi):
    try:
        v = float(str(text).strip())
    except Exception:
        raise ValueError("{0} must be a number.".format(name))
    if not lo <= v <= hi:
        raise ValueError("{0} must be between {1} and {2}.".format(name, lo, hi))
    return v


def node_num(text):
    try:
        n = int(str(text).strip())
    except Exception:
        raise ValueError("Target PREBAL node must be a whole number.")
    if n < 1:
        raise ValueError("Target PREBAL node must be 1 or higher.")
    return n


def get_context():
    try:
        r = resolve  # noqa: F821
    except NameError:
        try:
            import DaVinciResolveScript as dvr
            r = dvr.scriptapp("Resolve")
        except Exception as e:
            raise RuntimeError("Run this from Workspace > Scripts > Color in Resolve.") from e
    if not r:
        raise RuntimeError("DaVinci Resolve is not available.")
    try:
        f = fusion  # noqa: F821
    except NameError:
        f = r.Fusion()
    try:
        b = bmd  # noqa: F821
    except NameError as e:
        raise RuntimeError("This script needs Resolve's internal UI runtime.") from e
    return r, f, b


def tc_base(project):
    text = str(project.GetSetting("timelineFrameRate") or "").upper()
    if "DF" in text:
        raise ValueError("V1 does not support drop-frame timelines.")
    try:
        fps = float(text.replace("FPS", "").strip())
    except Exception:
        raise ValueError("Unable to read timeline frame rate.")
    if 23 <= fps < 24.5:
        return 24
    if 24.5 <= fps < 25.5:
        return 25
    if 29 <= fps < 30.5:
        return 30
    if 49 <= fps < 50.5:
        return 50
    if 59 <= fps < 60.5:
        return 60
    return int(round(fps))


def tc_frames(tc, fps):
    p = str(tc).replace(";", ":").split(":")
    if len(p) != 4:
        raise ValueError("Invalid timeline start timecode: {0}".format(tc))
    h, m, s, f = [int(x) for x in p]
    return (((h * 60 + m) * 60 + s) * fps) + f


def frames_tc(frames, fps):
    frames = int(round(frames)) % (fps * 86400)
    f = frames % fps
    seconds = frames // fps
    s = seconds % 60
    minutes = seconds // 60
    m = minutes % 60
    h = (minutes // 60) % 24
    return "{0:02d}:{1:02d}:{2:02d}:{3:02d}".format(h, m, s, f)


def timeline_tc(project, timeline, position):
    fps = tc_base(project)
    base = tc_frames(timeline.GetStartTimecode(), fps)
    offset = int(round(float(position) - float(timeline.GetStartFrame())))
    return frames_tc(base + offset, fps)


def inv709(v):
    v = clamp(v, 0.0, 1.0)
    return v / 4.5 if v < 0.081 else ((v + 0.099) / 1.099) ** (1.0 / 0.45)


def decode_thumb(info):
    if not info:
        raise ValueError("Resolve returned no thumbnail.")
    w = int(info.get("width", 0)); h = int(info.get("height", 0)); data = info.get("data", "")
    if not w or not h or not data:
        raise ValueError("Thumbnail data is incomplete.")
    if isinstance(data, bytes):
        data = data.decode("ascii", "ignore")
    if data.startswith("data:") and "," in data:
        data = data.split(",", 1)[1]
    raw = base64.b64decode(data)
    required = w * h * 3
    if len(raw) < required:
        raise ValueError("Resolve did not return raw RGB8 thumbnail data.")
    return raw[:required], w, h


def analyze(raw, w, h, wb_strength, wb_cap, exposure_on, exp_strength, exp_cap):
    """Return conservative RGB slopes from low-saturation / non-clipped samples."""
    step = max(1, int(max(w, h) / 280.0))
    rs = []; gs = []; bs = []; neutrals = []; midtones = []; total = 0
    for y in range(0, h, step):
        row = y * w * 3
        for x in range(0, w, step):
            i = row + x * 3
            r = inv709(raw[i] / 255.0); g = inv709(raw[i + 1] / 255.0); b = inv709(raw[i + 2] / 255.0)
            mx = max(r, g, b)
            if mx <= 0.00001:
                continue
            mn = min(r, g, b); sat = (mx - mn) / mx
            l = 0.2126 * r + 0.7152 * g + 0.0722 * b
            total += 1
            if 0.035 < l < 0.82 and sat < 0.32:
                midtones.append(l)
            if 0.055 < l < 0.78 and sat < 0.145:
                rs.append(r); gs.append(g); bs.append(b); neutrals.append(l)
    count = len(rs)
    if count < 140:
        return {"ok": False, "reason": "Low confidence: only {0} neutral-looking samples found.".format(count)}
    r = statistics.median(rs); g = statistics.median(gs); b = statistics.median(bs)
    geo = max(0.00001, (r * g * b) ** (1.0 / 3.0))
    wb = []
    for c in (r, g, b):
        stops = math.log(geo / max(c, 0.00001), 2.0) * wb_strength
        wb.append(2.0 ** clamp(stops, -wb_cap, wb_cap))
    estop = 0.0
    if exposure_on:
        if len(midtones) < 180:
            return {"ok": False, "reason": "Low confidence: not enough usable midtones for exposure."}
        estop = math.log(0.18 / max(statistics.median(midtones), 0.00001), 2.0)
        estop = clamp(estop * exp_strength, -exp_cap, exp_cap)
    eg = 2.0 ** estop
    slopes = [x * eg for x in wb]
    corr = max(abs(math.log(max(x, 0.00001), 2.0)) for x in wb)
    coverage = min(1.0, count / 1200.0)
    confidence = int(round(100 * coverage * clamp(1.0 - corr / max(wb_cap * 1.8, 0.01), 0.2, 1.0)))
    return {"ok": True, "slopes": slopes, "confidence": confidence, "exposure": estop, "samples": count}


class App(object):
    def __init__(self):
        self.resolve, self.fusion, self.bmd = get_context()
        self.ui = self.fusion.UIManager
        self.disp = self.bmd.UIDispatcher(self.ui)
        self.preview = None
        self.win = self.disp.AddWindow({"ID": "AutoNeutral", "WindowTitle": TITLE, "Geometry": [180, 140, 760, 560], "Spacing": 8}, [
            self.ui.VGroup({"Spacing": 8}, [
                self.ui.Label({"Text": "Auto Neutral PreBalance  •  Sony S-Gamut3 / S-Log3", "StyleSheet": "font-size: 16px; font-weight: bold;"}),
                self.ui.Label({"Text": "DaVinci YRGB only. Node order: Input CST → blank PREBAL → Output CST → grade. Select source clips in Media Pool; they must already exist in the active timeline.", "WordWrap": True, "MinimumSize": [0, 46]}),
                self.ui.HGroup({"Spacing": 8}, [self.ui.Label({"Text": "Project", "MinimumSize": [115, 25]}), self.ui.Label({"ID": "project", "Text": "-"})]),
                self.ui.HGroup({"Spacing": 8}, [self.ui.Label({"Text": "Timeline", "MinimumSize": [115, 25]}), self.ui.Label({"ID": "timeline", "Text": "-"})]),
                self.ui.HGroup({"Spacing": 8}, [self.ui.Label({"Text": "Target PREBAL node", "MinimumSize": [150, 25]}), self.ui.LineEdit({"ID": "node", "Text": "2", "MinimumSize": [65, 25]}), self.ui.Label({"Text": "Must be a blank node reserved for this tool."})]),
                self.ui.HGroup({"Spacing": 8}, [self.ui.Label({"Text": "Mode", "MinimumSize": [150, 25]}), self.ui.ComboBox({"ID": "mode", "MinimumSize": [390, 25]}), self.ui.HGap(0, 1)]),
                self.ui.HGroup({"Spacing": 8}, [self.ui.Label({"Text": "WB strength", "MinimumSize": [150, 25]}), self.ui.LineEdit({"ID": "wbs", "Text": "0.70", "MinimumSize": [70, 25]}), self.ui.Label({"Text": "0–1"}), self.ui.Label({"Text": "WB cap", "MinimumSize": [80, 25]}), self.ui.LineEdit({"ID": "wbc", "Text": "0.35", "MinimumSize": [70, 25]}), self.ui.Label({"Text": "stops/channel"})]),
                self.ui.HGroup({"Spacing": 8}, [self.ui.Label({"Text": "Exposure strength", "MinimumSize": [150, 25]}), self.ui.LineEdit({"ID": "exps", "Text": "0.35", "MinimumSize": [70, 25]}), self.ui.Label({"Text": "0–1"}), self.ui.Label({"Text": "Exposure cap", "MinimumSize": [110, 25]}), self.ui.LineEdit({"ID": "expc", "Text": "0.50", "MinimumSize": [70, 25]}), self.ui.Label({"Text": "stops"})]),
                self.ui.CheckBox({"ID": "all", "Text": "Apply every timeline instance of each selected Media Pool clip", "Checked": True}),
                self.ui.CheckBox({"ID": "confirm", "Text": "Analyze first to enable confirmation.", "Checked": False, "Enabled": False}),
                self.ui.Label({"ID": "status", "Text": "Ready.", "WordWrap": True, "MinimumSize": [0, 162], "StyleSheet": "background-color: #242424; padding: 8px; border: 1px solid #454545;"}),
                self.ui.HGroup({"Spacing": 8}, [
                    self.ui.Button({"ID": "refresh", "Text": "Refresh", "MinimumSize": [90, 30]}),
                    self.ui.Button({"ID": "analyze", "Text": "Analyze Selection", "MinimumSize": [135, 30]}),
                    self.ui.HGap(0, 1),
                    self.ui.Button({"ID": "apply", "Text": "Apply PREBAL", "MinimumSize": [125, 30], "StyleSheet": "font-weight: bold;"}),
                    self.ui.Button({"ID": "reset", "Text": "Reset PREBAL", "MinimumSize": [115, 30]}),
                    self.ui.Button({"ID": "close", "Text": "Close", "MinimumSize": [80, 30]}),
                ])
            ])
        ])
        self.it = self.win.GetItems()
        self.it["mode"].AddItem("White balance only (safer)")
        self.it["mode"].AddItem("White balance + gentle exposure")
        self.it["mode"].CurrentIndex = 0
        self.win.On.AutoNeutral.Close = self.close
        self.win.On.refresh.Clicked = self.refresh
        self.win.On.analyze.Clicked = self.do_analyze
        self.win.On.apply.Clicked = self.apply
        self.win.On.reset.Clicked = self.reset
        self.win.On.close.Clicked = self.close
        self.refresh_context()

    def status(self, s):
        self.it["status"].Text = s

    def clear_preview(self):
        self.preview = None
        self.it["confirm"].Checked = False
        self.it["confirm"].Enabled = False
        self.it["confirm"].Text = "Analyze first to enable confirmation."

    def context(self):
        pm = self.resolve.GetProjectManager(); p = pm.GetCurrentProject() if pm else None
        if not p: raise RuntimeError("No Resolve project is open.")
        tl = p.GetCurrentTimeline()
        if not tl: raise RuntimeError("No active timeline is open.")
        mp = p.GetMediaPool()
        if not mp: raise RuntimeError("Unable to access Media Pool.")
        return p, tl, mp

    def refresh_context(self):
        self.clear_preview()
        try:
            p, tl, _ = self.context()
            self.it["project"].Text = p.GetName(); self.it["timeline"].Text = tl.GetName()
            self.status("Ready. Multi-select source clips in the Media Pool, then click Analyze Selection.")
        except Exception as e:
            self.it["project"].Text = "-"; self.it["timeline"].Text = "-"; self.status("Error: {0}".format(e))

    def settings(self):
        return {"node": node_num(self.it["node"].Text), "wbs": num(self.it["wbs"].Text, "WB strength", 0, 1), "wbc": num(self.it["wbc"].Text, "WB cap", .05, 1), "exp_on": self.it["mode"].CurrentIndex == 1, "exps": num(self.it["exps"].Text, "Exposure strength", 0, 1), "expc": num(self.it["expc"].Text, "Exposure cap", .05, 1.5), "all": bool(self.it["all"].Checked)}

    def selected(self, mp):
        x = [v for v in values(mp.GetSelectedClips()) if v is not None]
        if not x: raise RuntimeError("No clips selected in the Media Pool.")
        return x

    def instances(self, tl, selection, all_instances):
        wanted = set(uid(x) for x in selection); out = []; seen = set()
        for track in range(1, int(tl.GetTrackCount("video")) + 1):
            for ti in values(tl.GetItemListInTrack("video", track)):
                try: mid = uid(ti.GetMediaPoolItem())
                except Exception: mid = None
                if mid not in wanted or (not all_instances and mid in seen): continue
                out.append(ti); seen.add(mid)
        return sorted(out, key=lambda x: (float(x.GetStart()), uid(x)))

    def node_ok(self, ti, n):
        graph = ti.GetNodeGraph()
        if not graph or int(graph.GetNumNodes()) < n: return False, "Target node {0} does not exist.".format(n)
        try: label = graph.GetNodeLabel(n) or "unlabeled"
        except Exception: label = "unlabeled"
        return True, label

    def thumb(self, p, tl, ti):
        midpoint = (float(ti.GetStart()) + float(ti.GetEnd())) / 2.0
        tc = timeline_tc(p, tl, midpoint)
        if not tl.SetCurrentTimecode(tc): raise RuntimeError("Could not seek to {0}.".format(tc))
        time.sleep(.18)
        current = tl.GetCurrentVideoItem()
        if current and uid(current) != uid(ti):
            raise RuntimeError("Target is not top visible at its sample frame; a layer above it covers it.")
        raw, w, h = decode_thumb(tl.GetCurrentClipThumbnailImage())
        return raw, w, h, tc

    def analyze_selection(self):
        s = self.settings(); p, tl, mp = self.context(); selection = self.selected(mp)
        items = self.instances(tl, selection, s["all"])
        if not items: raise RuntimeError("The selected source clips are not used in this timeline.")
        self.resolve.OpenPage("color"); time.sleep(.18)
        original = tl.GetCurrentTimecode(); out = []
        try:
            for ti in items:
                ok, label = self.node_ok(ti, s["node"])
                record = {"ti": ti, "id": uid(ti), "name": ti.GetName(), "ok": False}
                if not ok:
                    record["reason"] = label; out.append(record); continue
                try:
                    raw, w, h, tc = self.thumb(p, tl, ti)
                    a = analyze(raw, w, h, s["wbs"], s["wbc"], s["exp_on"], s["exps"], s["expc"])
                    record.update(a); record["tc"] = tc; record["node_label"] = label; out.append(record)
                except Exception as e:
                    record["reason"] = str(e); out.append(record)
        finally:
            try: tl.SetCurrentTimecode(original)
            except Exception: pass
        good = [x for x in out if x.get("ok")]; bad = [x for x in out if not x.get("ok")]
        self.preview = {"selection": sorted(uid(x) for x in selection), "timeline": uid(tl), "settings": s, "results": out}
        lines = ["ANALYSIS COMPLETE", "Selected sources: {0}  |  Timeline instances: {1}".format(len(selection), len(items)), "Ready: {0}  |  Skipped: {1}".format(len(good), len(bad)), ""]
        for x in good[:12]:
            a = x["slopes"]; e = " | Exp {0:+.2f} stop".format(x["exposure"]) if s["exp_on"] else ""
            lines.append("✓ {0} | C{1}% | Slope {2:.3f}/{3:.3f}/{4:.3f}{5}".format(x["name"], x["confidence"], a[0], a[1], a[2], e))
        if len(good) > 12: lines.append("… +{0} more ready clip(s).".format(len(good) - 12))
        if bad:
            lines.append("\nSKIPPED")
            for x in bad[:6]: lines.append("• {0}: {1}".format(x["name"], x.get("reason", "Unknown error")))
            if len(bad) > 6: lines.append("… +{0} more skipped clip(s).".format(len(bad) - 6))
        if good:
            self.it["confirm"].Enabled = True; self.it["confirm"].Text = "I understand: overwrite CDL on PREBAL node {0} for {1} item(s).".format(s["node"], len(good))
        else:
            self.it["confirm"].Enabled = False; self.it["confirm"].Text = "No safe clip available to apply."
        self.status("\n".join(lines))

    def preview_current(self):
        if not self.preview: return False, "Click Analyze Selection before applying."
        try:
            p, tl, mp = self.context(); selected = sorted(uid(x) for x in self.selected(mp))
            if selected != self.preview["selection"]: return False, "Media Pool selection changed. Analyze again."
            if uid(tl) != self.preview["timeline"]: return False, "Active timeline changed. Analyze again."
            if self.settings() != self.preview["settings"]: return False, "Settings changed. Analyze again."
            return True, ""
        except Exception as e: return False, str(e)

    def do_analyze(self, _):
        self.clear_preview()
        try: self.analyze_selection()
        except Exception as e: self.status("Analysis failed: {0}".format(e))

    def apply(self, _):
        ok, message = self.preview_current()
        if not ok: self.status(message); return
        if not self.it["confirm"].Checked: self.status("Tick the confirmation checkbox before applying."); return
        s = self.preview["settings"]; changed = 0; failed = []
        for x in self.preview["results"]:
            if not x.get("ok"): continue
            a = x["slopes"]; cdl = dict(IDENTITY); cdl["NodeIndex"] = str(s["node"]); cdl["Slope"] = "{0:.6f} {1:.6f} {2:.6f}".format(a[0], a[1], a[2])
            try: result = x["ti"].SetCDL(cdl)
            except Exception: result = False
            if result: changed += 1
            else: failed.append(x["name"])
        self.clear_preview()
        extra = " Failed: {0}".format(", ".join(failed[:8])) if failed else ""
        self.status("Applied PREBAL to {0} item(s) on node {1}.{2}\nVerify shots with scopes, fix exceptions manually, then save the project.".format(changed, s["node"], extra))

    def reset(self, _):
        try:
            s = self.settings(); p, tl, mp = self.context(); items = self.instances(tl, self.selected(mp), s["all"])
            if not items: raise RuntimeError("The selected source clips are not used in this timeline.")
            changed = 0; skipped = []
            for ti in items:
                valid, why = self.node_ok(ti, s["node"])
                if not valid: skipped.append(ti.GetName()); continue
                cdl = dict(IDENTITY); cdl["NodeIndex"] = str(s["node"])
                try: result = ti.SetCDL(cdl)
                except Exception: result = False
                if result: changed += 1
                else: skipped.append(ti.GetName())
            self.clear_preview()
            self.status("Reset PREBAL node {0} to identity on {1} item(s).{2}".format(s["node"], changed, (" Skipped: " + ", ".join(skipped[:8])) if skipped else ""))
        except Exception as e: self.status("Reset failed: {0}".format(e))

    def refresh(self, _): self.refresh_context()
    def close(self, _): self.disp.ExitLoop()
    def run(self):
        self.win.Show(); self.disp.RunLoop(); self.win.Hide()


if __name__ == "__main__":
    try:
        App().run()
    except Exception as error:
        try: print("{0} failed: {1}".format(TITLE, error))
        except Exception: pass
        raise
