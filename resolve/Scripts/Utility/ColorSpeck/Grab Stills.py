#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Grab Stills (ColorSpeck) — grab gallery stills from the current timeline
by SUNN. (Trithaset Chaimongkol)

Modes
  • 1 ภาพต่อไฟล์ต้นฉบับ   — one still per source file (repeats skipped)          [original behaviour]
  • 1 ภาพต่อช็อต           — one still per clip on the timeline (works for a long editor export cut into shots)
  • 1 ภาพต่อกลุ่มสี        — one still per Clip Color group (pairs with spread.); clips without a colour = per shot

Stills go to a Gallery album named after the timeline and can be exported to <folder>/<timeline>/.

Install
  Windows: %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\
  Then run it from Workspace > Scripts > ColorSpeck > Grab Stills (or the ColorSpeck Dock)
"""
import os
import re
import json

VERSION = '2.0'
SETTINGS = os.path.join(os.path.expanduser('~'), '.sunn_grabstills.json')
MODES = ['1 ภาพต่อไฟล์ต้นฉบับ', '1 ภาพต่อช็อต', '1 ภาพต่อกลุ่มสี (spread.)']
POSITIONS = ['กลางช็อต', 'ต้นช็อต', 'ท้ายช็อต']
FORMATS = ['jpg', 'png', 'tif', 'dpx']

CSS_PRIMARY = ("QPushButton{background:#0A84FF;color:#FFFFFF;border:none;border-radius:12px;"
               "font-size:15px;font-weight:600;padding:10px 16px;}"
               "QPushButton:hover{background:#3D9BFF;}QPushButton:pressed{background:#0060DF;}"
               "QPushButton:disabled{background:#2C2C2E;color:#636366;}")
CSS_SECONDARY = ("QPushButton{background:#2C2C2E;color:#0A84FF;border:none;border-radius:12px;"
                 "font-size:14px;padding:8px 14px;}QPushButton:hover{background:#3A3A3C;}")
CSS_TITLE = 'font-size:26px;font-weight:700;color:#FFFFFF;'
CSS_CAPTION = 'font-size:12px;color:#8E8E93;'
CSS_SECTION = 'font-size:12px;font-weight:600;color:#8E8E93;padding-top:10px;'
CSS_LOG = 'QTextEdit{background:#1C1C1E;border:none;border-radius:12px;color:#8E8E93;font-size:12px;padding:6px;}'
CSS_TOGGLE = ("QCheckBox{color:#FFFFFF;font-size:14px;spacing:12px;min-height:34px;}"
              "QCheckBox::indicator{width:44px;height:26px;border-radius:13px;background:#3A3A3C;}"
              "QCheckBox::indicator:checked{background:#30D158;}")
CSS_COMBO = ("QComboBox{background:#1C1C1E;color:#FFFFFF;border:none;border-radius:10px;padding:6px 12px;"
             "font-size:14px;min-height:34px;}QComboBox::drop-down{border:none;width:28px;}"
             "QComboBox QAbstractItemView{background:#1C1C1E;color:#FFFFFF;selection-background-color:#0A84FF;}")
CSS_LINE = ("QLineEdit{background:#1C1C1E;color:#FFFFFF;border:none;border-radius:10px;padding:6px 12px;"
            "font-size:13px;min-height:34px;}")
H_BTN = 46


def get_resolve():
    g = globals()
    if g.get('resolve'):
        return g['resolve']
    try:
        return bmd.scriptapp('Resolve')  # noqa: F821
    except Exception:
        pass
    try:
        import DaVinciResolveScript as dvr
        return dvr.scriptapp('Resolve')
    except Exception:
        return None


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|]+', '_', str(s)).strip()
    return s or 'untitled'


def frames_to_tc(frames, fps, drop_frame):
    fps = int(round(fps))
    sep = ':'
    if drop_frame and fps in (30, 60):
        sep = ';'
        drop = 2 if fps == 30 else 4
        per_10min = fps * 600 - drop * 9
        per_min = fps * 60 - drop
        d, m = divmod(frames, per_10min)
        frames += drop * 9 * d + (drop * ((m - drop) // per_min) if m > drop else 0)
    ff = frames % fps
    ss = (frames // fps) % 60
    mm = (frames // (fps * 60)) % 60
    hh = frames // (fps * 3600)
    return '%02d:%02d:%02d%s%02d' % (hh, mm, ss, sep, ff)


def source_key_and_name(item):
    mpi = item.GetMediaPoolItem()
    if not mpi:
        return None, None
    path = mpi.GetClipProperty('File Path') or ''
    name = mpi.GetClipProperty('File Name') or mpi.GetName() or item.GetName()
    if not path:
        return None, None
    return os.path.normcase(os.path.normpath(path)), os.path.splitext(name)[0]


def find_or_create_album(gallery, album_name):
    for album in (gallery.GetGalleryStillAlbums() or []):
        if gallery.GetAlbumName(album) == album_name:
            return album, False
    album = gallery.CreateGalleryStillAlbum() if hasattr(gallery, 'CreateGalleryStillAlbum') else None
    if album:
        gallery.SetAlbumName(album, album_name)
        return album, True
    return gallery.GetCurrentStillAlbum(), False


def pick_frame(item, pos):
    start, end = item.GetStart(), item.GetEnd()
    if pos == 1:
        return start
    if pos == 2:
        return max(start, end - 1)
    return start + (end - start) // 2


def load_settings():
    try:
        with open(SETTINGS, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d):
    try:
        with open(SETTINGS, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def collect_jobs(timeline, mode, skip_disabled, log):
    """-> list of (track, item, label)"""
    fps = 0
    jobs, seen, dup = [], set(), 0
    count = timeline.GetTrackCount('video')
    for t in range(1, count + 1):
        for item in sorted(timeline.GetItemListInTrack('video', t) or [], key=lambda i: i.GetStart()):
            if skip_disabled and hasattr(item, 'GetClipEnabled') and not item.GetClipEnabled():
                continue
            key, name = source_key_and_name(item)
            if not key:
                continue
            if mode == 0:                       # per source file
                k = key
            elif mode == 2:                     # per clip-colour group
                col = item.GetClipColor() if hasattr(item, 'GetClipColor') else ''
                k = ('color', col) if col else ('shot', t, item.GetStart())
                if col:
                    name = '%s_%s' % (col, name)
            else:                               # per shot
                k = ('shot', t, item.GetStart())
            if k in seen:
                dup += 1
                continue
            seen.add(k)
            jobs.append((t, item, name))
    log('เจอ %d ภาพที่จะเก็บ (ข้ามซ้ำ %d)' % (len(jobs), dup))
    return jobs


def main():
    r = get_resolve()
    if not r:
        print('[ColorSpeck Grab Stills] ต่อ Resolve ไม่ได้')
        return
    fu = r.Fusion()
    ui = fu.UIManager
    disp = bmd.UIDispatcher(ui)  # noqa: F821
    st = load_settings()

    def section(text):
        return ui.Label({'Text': text, 'StyleSheet': CSS_SECTION, 'Weight': 0, 'MinimumSize': [0, 30]})

    def caption(text, id_=None):
        d = {'Text': text, 'StyleSheet': CSS_CAPTION, 'Weight': 0, 'WordWrap': True, 'MinimumSize': [0, 22]}
        if id_:
            d['ID'] = id_
        return ui.Label(d)

    def row(label, widget):
        return ui.HGroup({'Weight': 0, 'Spacing': 10}, [
            ui.Label({'Text': label, 'StyleSheet': 'font-size:14px;color:#FFFFFF;', 'Weight': 0,
                      'MinimumSize': [110, 36]}), widget])

    default_root = os.path.join(os.path.expanduser('~'), 'Desktop', 'Resolve_Stills')
    win = disp.AddWindow({'ID': 'stillsWin', 'WindowTitle': 'stills.', 'Geometry': [260, 80, 460, 760]},
        ui.VGroup({'Spacing': 8, 'Margin': 18}, [
            ui.Label({'Text': 'stills.', 'StyleSheet': CSS_TITLE, 'Weight': 0, 'MinimumSize': [0, 40]}),
            caption('เก็บ still จาก timeline เข้า Gallery (album ชื่อเดียวกับ timeline)'),

            section('เก็บภาพ'),
            row('แบบ', ui.ComboBox({'ID': 'mode', 'StyleSheet': CSS_COMBO})),
            row('ตำแหน่งเฟรม', ui.ComboBox({'ID': 'pos', 'StyleSheet': CSS_COMBO})),
            ui.CheckBox({'ID': 'skip', 'Text': 'ข้ามคลิปที่ปิด (disable) อยู่', 'StyleSheet': CSS_TOGGLE,
                         'Checked': st.get('skip', True), 'Weight': 0}),
            ui.CheckBox({'ID': 'iso', 'Text': 'เปิดเฉพาะ track ของคลิปตอนเก็บ', 'StyleSheet': CSS_TOGGLE,
                         'Checked': st.get('iso', True), 'Weight': 0}),

            section('Export'),
            ui.CheckBox({'ID': 'exp', 'Text': 'Export ไฟล์ภาพด้วย', 'StyleSheet': CSS_TOGGLE,
                         'Checked': st.get('exp', True), 'Weight': 0}),
            ui.LineEdit({'ID': 'root', 'Text': st.get('root', default_root), 'StyleSheet': CSS_LINE, 'Weight': 0}),
            ui.Button({'ID': 'broot', 'Text': 'เลือกโฟลเดอร์…', 'StyleSheet': CSS_SECONDARY,
                       'MinimumSize': [0, 40], 'Weight': 0}),
            row('ไฟล์', ui.ComboBox({'ID': 'fmt', 'StyleSheet': CSS_COMBO})),

            ui.Label({'Text': '', 'Weight': 0, 'MinimumSize': [0, 6]}),
            ui.Button({'ID': 'go', 'Text': 'เก็บภาพ', 'StyleSheet': CSS_PRIMARY, 'MinimumSize': [0, H_BTN], 'Weight': 0}),
            caption('พร้อม', 'stage'),
            ui.TextEdit({'ID': 'log', 'ReadOnly': True, 'StyleSheet': CSS_LOG, 'MinimumSize': [0, 120]}),
            ui.Label({'Text': 'ColorSpeck · by LAB. x SUNN. · v' + VERSION, 'StyleSheet': 'font-size:11px;color:#48484A;', 'Weight': 0,
                      'Alignment': {'AlignHCenter': True}, 'MinimumSize': [0, 20]}),
        ]))
    itm = win.GetItems()
    for m in MODES:
        itm['mode'].AddItem(m)
    for p in POSITIONS:
        itm['pos'].AddItem(p)
    for f in FORMATS:
        itm['fmt'].AddItem(f)
    itm['mode'].CurrentIndex = int(st.get('mode', 1))
    itm['pos'].CurrentIndex = int(st.get('pos', 0))
    itm['fmt'].CurrentIndex = int(st.get('fmt', 0))

    def pump():
        try:
            bmd.wait(0.001)  # noqa: F821
        except Exception:
            pass

    def log(m):
        itm['log'].Append(m)
        print('[ColorSpeck Grab Stills] ' + m)
        pump()

    def stage(m):
        itm['stage'].Text = m
        pump()

    def on_broot(ev):
        p = fu.RequestDir(itm['root'].Text or default_root)
        if p:
            itm['root'].Text = p.rstrip('\\/')

    def on_go(ev):
        mode, pos = itm['mode'].CurrentIndex, itm['pos'].CurrentIndex
        fmt = FORMATS[itm['fmt'].CurrentIndex]
        save_settings({'mode': mode, 'pos': pos, 'fmt': itm['fmt'].CurrentIndex, 'skip': bool(itm['skip'].Checked),
                       'iso': bool(itm['iso'].Checked), 'exp': bool(itm['exp'].Checked), 'root': itm['root'].Text})
        project = r.GetProjectManager().GetCurrentProject()
        timeline = project.GetCurrentTimeline() if project else None
        if not timeline:
            stage('ไม่มี timeline ที่เปิดอยู่')
            return
        itm['go'].Enabled = False
        itm['go'].Text = 'กำลังเก็บ…'
        tl_name = timeline.GetName()
        fps = float(timeline.GetSetting('timelineFrameRate') or project.GetSetting('timelineFrameRate') or 24)
        df = str(timeline.GetSetting('timelineDropFrameTimecode') or '0') == '1'
        prev_page = r.GetCurrentPage()
        prev_tc = timeline.GetCurrentTimecode()
        r.OpenPage('color')
        gallery = project.GetGallery()
        album, created = find_or_create_album(gallery, tl_name)
        gallery.SetCurrentStillAlbum(album)
        log(('สร้าง' if created else 'ใช้') + ' album: ' + tl_name)

        jobs = collect_jobs(timeline, mode, bool(itm['skip'].Checked), log)
        count = timeline.GetTrackCount('video')
        iso = bool(itm['iso'].Checked) and hasattr(timeline, 'SetTrackEnable')
        track_state = dict((t, timeline.GetIsTrackEnabled('video', t)) for t in range(1, count + 1)) if iso else {}
        grabbed, cur_iso = [], None
        try:
            for n, (t, item, name) in enumerate(jobs, 1):
                stage('เก็บภาพ %d / %d' % (n, len(jobs)))
                if iso and cur_iso != t:
                    for o in range(1, count + 1):
                        timeline.SetTrackEnable('video', o, o == t)
                    cur_iso = t
                tc = frames_to_tc(pick_frame(item, pos), fps, df)
                if not timeline.SetCurrentTimecode(tc):
                    log('! ย้าย playhead ไป %s ไม่ได้ (%s)' % (tc, name))
                    continue
                still = timeline.GrabStill()
                if not still:
                    log('! เก็บไม่ได้: ' + name)
                    continue
                label = name if mode == 0 else '%s_%s' % (name, tc.replace(':', '').replace(';', ''))
                try:
                    album.SetLabel(still, label)
                except Exception:
                    pass
                grabbed.append((still, label))
        finally:
            for tr, on in track_state.items():
                timeline.SetTrackEnable('video', tr, on)
            if prev_tc:
                timeline.SetCurrentTimecode(prev_tc)
        log('เก็บได้ %d ภาพ เข้า album “%s”' % (len(grabbed), tl_name))

        if bool(itm['exp'].Checked) and grabbed:
            out_dir = os.path.join(itm['root'].Text or default_root, safe_name(tl_name))
            os.makedirs(out_dir, exist_ok=True)
            used = {}
            for n, (still, name) in enumerate(grabbed, 1):
                stage('export %d / %d' % (n, len(grabbed)))
                base = safe_name(name)
                used[base] = used.get(base, 0) + 1
                if used[base] > 1:
                    base = '%s_%d' % (base, used[base])
                before = set(os.listdir(out_dir))
                album.ExportStills([still], out_dir, base, fmt)
                for f in sorted(set(os.listdir(out_dir)) - before):
                    full = os.path.join(out_dir, f)
                    ext = os.path.splitext(f)[1].lower()
                    if ext == '.drx':
                        try:
                            os.remove(full)
                        except OSError:
                            pass
                        continue
                    target = os.path.join(out_dir, base + ext)
                    if full != target and not os.path.exists(target):
                        os.rename(full, target)
            log('export ไว้ที่ ' + out_dir)
        if prev_page and prev_page != 'color':
            r.OpenPage(prev_page)
        stage('เสร็จ ✓ %d ภาพ' % len(grabbed))
        itm['go'].Enabled = True
        itm['go'].Text = 'เก็บภาพ'

    def on_close(ev):
        disp.ExitLoop()

    win.On.stillsWin.Close = on_close
    win.On.broot.Clicked = on_broot
    win.On.go.Clicked = on_go
    win.Show()
    disp.RunLoop()
    win.Hide()


main()
