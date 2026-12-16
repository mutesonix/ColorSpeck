# -*- coding: utf-8 -*-
"""
spread. (ColorSpeck) — group shots from the same camera setup and copy a grade across the group
by SUNN. (Trithaset Chaimongkol)

Workflow (Color page):
  1. Analyse   : every enabled clip on the timeline gets a few tiny frames via ffmpeg,
                 shots that look alike (colour palette + layout) are grouped and each
                 group gets its own Clip Color. Fix a group by hand simply by changing a
                 clip's Clip Color in Resolve.
  2. Copy grade: grade one shot, keep it selected, press "Copy" -> the grade goes to every
                 clip on the timeline that has the same Clip Color.

Installed by ColorSpeck Manager to
  %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\ColorSpeck\\
run it from Workspace > Scripts > ColorSpeck > spread. Shot Group & Copy Grade (or the ColorSpeck Dock)
Needs Resolve 18+ (tested target: 21) and ffmpeg.
"""
import os, re, json, math, time, subprocess, shutil, tempfile

VERSION = '2.2'
BTN_H = 34
SETTINGS = os.path.join(os.path.expanduser('~'), '.sunn_spread.json')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
COLORS = ['Orange', 'Apricot', 'Yellow', 'Lime', 'Olive', 'Green', 'Teal', 'Navy',
          'Blue', 'Purple', 'Violet', 'Pink', 'Tan', 'Beige', 'Brown', 'Chocolate']
GW, GH = 24, 42          # analysis frame (portrait); swapped for landscape
SAMPLES = (0.3, 0.5, 0.7)


# ======================================================================
# ffmpeg helpers
# ======================================================================
def find_ffmpeg(hint=''):
    cands = [hint] if hint else []
    w = shutil.which('ffmpeg')
    if w:
        cands.append(w)
    home = os.path.expanduser('~')
    cands += [r'C:\ffmpeg\bin\ffmpeg.exe', r'C:\Program Files\ffmpeg\bin\ffmpeg.exe',
              os.path.join(home, 'scoop', 'shims', 'ffmpeg.exe'), r'C:\ProgramData\chocolatey\bin\ffmpeg.exe']
    wg = os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'WinGet', 'Packages')
    if os.path.isdir(wg):
        for dp, dn, fn in os.walk(wg):
            if 'ffmpeg.exe' in fn:
                cands.append(os.path.join(dp, 'ffmpeg.exe'))
                break
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def grab_rgb(ffmpeg, path, t, w, h):
    try:
        out = subprocess.run([ffmpeg, '-v', 'error', '-threads', '2', '-ss', '%.3f' % max(0.0, t), '-i', path,
                              '-an', '-sn', '-frames:v', '1', '-vf', 'scale=%d:%d:flags=area,format=rgb24' % (w, h),
                              '-f', 'rawvideo', '-'],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
                             creationflags=NO_WINDOW).stdout
    except Exception:
        return None
    return bytearray(out) if len(out) == w * h * 3 else None


def grab_jpg(ffmpeg, path, t, out, h=150):
    try:
        subprocess.run([ffmpeg, '-v', 'error', '-y', '-ss', '%.3f' % max(0.0, t), '-i', path, '-frames:v', '1',
                        '-vf', 'scale=-2:%d' % h, '-q:v', '5', out],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
    except Exception:
        return None
    return out if os.path.exists(out) else None


def contact_sheet(ffmpeg, jpgs, out):
    jpgs = [j for j in jpgs if j and os.path.exists(j)][:10]
    if not jpgs:
        return None
    if len(jpgs) == 1:
        shutil.copy(jpgs[0], out)
        return out
    cmd = [ffmpeg, '-v', 'error', '-y']
    for j in jpgs:
        cmd += ['-i', j]
    cmd += ['-filter_complex', 'hstack=inputs=%d' % len(jpgs), '-q:v', '5', out]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
    except Exception:
        return None
    return out if os.path.exists(out) else None


# ======================================================================
# features + grouping (pure python, no numpy needed)
# ======================================================================
def features(frames, w, h):
    """frames: rgb bytearrays of one shot -> averaged descriptor:
       lay  = 8x14 block layout of contrast-normalised luma (framing / composition)
       chrom= 4x7 block layout of opponent colour a=R-G, b=(R+G)/2-B (where colours sit: wall, window, skin)
       hue  = 12-bin hue histogram weighted by saturation (palette)
       mean = average L, a, b (overall exposure / tint)"""
    gx, gy = (8, 14) if h >= w else (14, 8)
    cx, cy = (4, 7) if h >= w else (7, 4)
    acc = None
    n = 0
    for px in frames:
        if px is None:
            continue
        N = w * h
        L = [0.0] * N
        A = [0.0] * N
        B = [0.0] * N
        for i in range(N):
            r, g, b = px[3 * i], px[3 * i + 1], px[3 * i + 2]
            L[i] = 0.299 * r + 0.587 * g + 0.114 * b
            A[i] = r - g
            B[i] = (r + g) / 2.0 - b
        mL = sum(L) / N
        sL = math.sqrt(sum((v - mL) ** 2 for v in L) / N) or 1.0
        lay = [0.0] * (gx * gy)
        ca = [0.0] * (cx * cy)
        cb = [0.0] * (cx * cy)
        hue = [0.0] * 12
        for y in range(h):
            ly, ky = y * gy // h, y * cy // h
            for x in range(w):
                i = y * w + x
                lay[ly * gx + x * gx // w] += (L[i] - mL) / sL
                k = ky * cx + x * cx // w
                ca[k] += A[i]
                cb[k] += B[i]
                sat = math.hypot(A[i], B[i])
                if sat > 2:
                    hb = int((math.atan2(B[i], A[i]) + math.pi) / (2 * math.pi) * 12) % 12
                    hue[hb] += sat
        cells = float(N) / (gx * gy)
        ccell = float(N) / (cx * cy)
        hs = sum(hue) or 1.0
        f = {'lay': [v / cells for v in lay], 'chrom': [v / ccell for v in ca] + [v / ccell for v in cb],
             'hue': [v / hs for v in hue], 'mean': [mL, sum(A) / N, sum(B) / N]}
        if acc is None:
            acc = f
        else:
            for kk in acc:
                acc[kk] = [p + q for p, q in zip(acc[kk], f[kk])]
        n += 1
    if not n:
        return None
    return dict((kk, [v / n for v in vv]) for kk, vv in acc.items())


def _corr(x, y):
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return sxy / (sx * sy) if sx and sy else 0.0


def distance(p, q):
    dl = (1.0 - _corr(p['lay'], q['lay'])) / 2.0
    diff = math.sqrt(sum((a - b) ** 2 for a, b in zip(p['chrom'], q['chrom'])))
    norm_ = math.sqrt(sum(a * a for a in p['chrom'])) + math.sqrt(sum(b * b for b in q['chrom'])) + 1e-6
    dc = diff / norm_
    dh = math.sqrt(max(0.0, 1.0 - sum(math.sqrt(a * b) for a, b in zip(p['hue'], q['hue']))))
    dm = math.sqrt(sum((a - b) ** 2 for a, b in zip(p['mean'], q['mean']))) / 60.0
    return 0.3 * dl + 0.4 * dc + 0.2 * dh + 0.1 * dm


def distance_matrix(feats):
    idx = [i for i, f in enumerate(feats) if f is not None]
    D = {}
    for a in range(len(idx)):
        for b in range(a + 1, len(idx)):
            D[(idx[a], idx[b])] = distance(feats[idx[a]], feats[idx[b]])
    return idx, D


def cluster(feats, threshold, dm=None):
    """complete linkage: a shot joins a group only if it looks like EVERY shot already in it
    (stops chains like 'old man ~ young man ~ insert'). returns groups sorted big first."""
    idx, D = dm if dm else distance_matrix(feats)
    groups = {i: [i] for i in idx}
    gd = {}
    for (i, j), v in D.items():
        gd[(i, j)] = v
    while len(groups) > 1:
        (a, b), v = min(gd.items(), key=lambda kv: kv[1]) if gd else ((None, None), None)
        if v is None or v > threshold:
            break
        groups[a] += groups.pop(b)
        for k in list(groups):
            if k == a:
                continue
            d1 = gd.pop((min(a, k), max(a, k)), 0.0)
            d2 = gd.pop((min(b, k), max(b, k)), 0.0)
            gd[(min(a, k), max(a, k))] = max(d1, d2)
        gd.pop((min(a, b), max(a, b)), None)
    out = sorted(groups.values(), key=lambda g: (-len(g), min(g)))
    return out


# ======================================================================
# Resolve side
# ======================================================================
def get_resolve():
    try:
        return resolve  # noqa: F821
    except NameError:
        pass
    try:
        return app.GetResolve()  # noqa: F821
    except NameError:
        pass
    try:
        import DaVinciResolveScript as dvr
        return dvr.scriptapp('Resolve')
    except ImportError:
        return None


def tl_fps(tl, proj):
    for o in (tl, proj):
        try:
            v = float(o.GetSetting('timelineFrameRate'))
            if v > 1:
                return v
        except Exception:
            pass
    return 25.0


def clip_fps(mpi, default):
    try:
        v = float(mpi.GetClipProperty('FPS'))
        return v if v > 1 else default
    except Exception:
        return default


def source_window(ti, mpi, fps):
    """(file path, source start seconds, duration seconds) of a timeline item, or None"""
    try:
        path = mpi.GetClipProperty('File Path')
    except Exception:
        return None
    if not path or not os.path.isfile(path):
        return None
    dur = float(ti.GetDuration()) / fps
    start = None
    for getter in ('GetSourceStartTime',):
        try:
            start = float(getattr(ti, getter)())
            break
        except Exception:
            pass
    if start is None:
        try:
            start = float(ti.GetSourceStartFrame()) / clip_fps(mpi, fps)
        except Exception:
            try:
                start = float(ti.GetLeftOffset()) / fps
            except Exception:
                return None
    # some builds report source timecode -> make it relative to the file
    try:
        tc = mpi.GetClipProperty('Start TC') or ''
        hh, mm, ss, ff = [int(x) for x in re.split('[:;]', tc)]
        t0 = hh * 3600 + mm * 60 + ss + ff / max(1.0, round(clip_fps(mpi, fps)))
        if t0 > 1 and start >= t0 - 1:
            start -= t0
    except Exception:
        pass
    return path, max(0.0, start), dur


def timeline_items(tl):
    out = []
    for t in range(1, int(tl.GetTrackCount('video')) + 1):
        try:
            if tl.GetIsTrackEnabled('video', t) is False:
                continue
        except Exception:
            pass
        for ti in tl.GetItemListInTrack('video', t) or []:
            try:
                if ti.GetClipEnabled() is False:
                    continue
            except Exception:
                pass
            if ti.GetMediaPoolItem() is None:
                continue
            out.append((t, ti))
    out.sort(key=lambda x: (int(x[1].GetStart()), x[0]))
    return out


def item_key(ti):
    try:
        return ti.GetUniqueId()
    except Exception:
        return '%s_%s' % (ti.GetStart(), ti.GetName())


# ======================================================================
# UI — iOS-style dark
# ======================================================================
CLIP_HEX = {'Orange': '#E8862A', 'Apricot': '#F0A35E', 'Yellow': '#E2C541', 'Lime': '#9FC43C', 'Olive': '#5F9339',
            'Green': '#3E9C5A', 'Teal': '#2A9C9C', 'Navy': '#2D5B9A', 'Blue': '#4A90D9', 'Purple': '#8E5BC2',
            'Violet': '#C25BC2', 'Pink': '#E06A9A', 'Tan': '#B79A73', 'Beige': '#D7C7A5', 'Brown': '#8C5A3C',
            'Chocolate': '#6B4226'}
CSS_PRIMARY = ("QPushButton{background:#0A84FF;color:#FFFFFF;border:none;border-radius:12px;"
               "font-size:15px;font-weight:600;padding:10px 16px;}"
               "QPushButton:hover{background:#3D9BFF;}QPushButton:pressed{background:#0060DF;}"
               "QPushButton:disabled{background:#2C2C2E;color:#636366;}")
CSS_SECONDARY = ("QPushButton{background:#2C2C2E;color:#0A84FF;border:none;border-radius:12px;"
                 "font-size:14px;padding:8px 14px;}QPushButton:hover{background:#3A3A3C;}"
                 "QPushButton:disabled{color:#636366;}")
CSS_TITLE = 'font-size:26px;font-weight:700;color:#FFFFFF;'
CSS_CAPTION = 'font-size:12px;color:#8E8E93;'
CSS_SECTION = 'font-size:12px;font-weight:600;color:#8E8E93;padding-top:10px;'
CSS_TREE = ("QTreeWidget{background:#1C1C1E;border:none;border-radius:12px;color:#FFFFFF;font-size:14px;padding:4px;}"
            "QTreeWidget::item{height:84px;}QTreeWidget::item:selected{background:#0A84FF33;color:#FFFFFF;}"
            "QHeaderView::section{background:#1C1C1E;color:#8E8E93;border:none;padding:6px;font-size:12px;}")
CSS_LOG = 'QTextEdit{background:#1C1C1E;border:none;border-radius:12px;color:#8E8E93;font-size:12px;padding:6px;}'
CSS_SLIDER = ("QSlider{min-height:30px;}QSlider::groove:horizontal{height:4px;background:#3A3A3C;border-radius:2px;}"
              "QSlider::sub-page:horizontal{background:#0A84FF;border-radius:2px;}"
              "QSlider::handle:horizontal{background:#FFFFFF;width:24px;height:24px;margin:-10px 0;border-radius:12px;}")
CSS_TOGGLE = ("QCheckBox{color:#FFFFFF;font-size:14px;spacing:12px;min-height:34px;}"
              "QCheckBox::indicator{width:44px;height:26px;border-radius:13px;background:#3A3A3C;}"
              "QCheckBox::indicator:checked{background:#30D158;}")
CSS_PREVIEW = 'QPushButton{background:#1C1C1E;border:none;border-radius:12px;}'
H_BTN = 46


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


def main():
    from concurrent.futures import ThreadPoolExecutor
    r = get_resolve()
    if r is None:
        print('ต้องรันจากใน DaVinci Resolve (Workspace > Scripts)')
        return
    fu = r.Fusion()
    ui = fu.UIManager
    disp = bmd.UIDispatcher(ui)  # noqa: F821
    st = load_settings()
    state = {'shots': [], 'feats': [], 'groups': [], 'dm': None,
             'thumbs': tempfile.mkdtemp(prefix='spread_'), 'sheets': {}, 'done': set(),
             'thumb': {}, 'rowsheet': {}}

    def section(text):
        return ui.Label({'Text': text, 'StyleSheet': CSS_SECTION, 'Weight': 0, 'MinimumSize': [0, 30]})

    def caption(text, id_=None):
        d = {'Text': text, 'StyleSheet': CSS_CAPTION, 'Weight': 0, 'WordWrap': True, 'MinimumSize': [0, 22]}
        if id_:
            d['ID'] = id_
        return ui.Label(d)

    win = disp.AddWindow({'ID': 'spreadWin', 'WindowTitle': 'spread.', 'Geometry': [240, 40, 500, 960]},
        ui.VGroup({'Spacing': 8, 'Margin': 18}, [
            ui.Label({'Text': 'spread.', 'StyleSheet': CSS_TITLE, 'Weight': 0, 'MinimumSize': [0, 40]}),
            caption('จัดกลุ่มช็อตที่ถ่ายฝั่งเดียวกัน แล้วเกลี่ยเกรดจากช็อตต้นแบบ'),

            section('ขั้นที่ 1 · จัดกลุ่ม'),
            ui.Button({'ID': 'analyse', 'Text': 'วิเคราะห์ช็อตใน timeline', 'StyleSheet': CSS_PRIMARY,
                       'MinimumSize': [0, H_BTN], 'Weight': 0}),
            ui.HGroup({'Weight': 0, 'Spacing': 10}, [
                ui.Label({'Text': 'ละเอียด', 'StyleSheet': CSS_CAPTION, 'Weight': 0, 'MinimumSize': [56, 30]}),
                ui.Slider({'ID': 'th', 'Minimum': 15, 'Maximum': 60, 'Value': int(st.get('th2', 33)),
                           'Orientation': 'Horizontal', 'StyleSheet': CSS_SLIDER}),
                ui.Label({'Text': 'กว้าง', 'StyleSheet': CSS_CAPTION, 'Weight': 0, 'MinimumSize': [44, 30],
                          'Alignment': {'AlignRight': True}}),
            ]),
            caption('ปล่อยแถบเลื่อนแล้วจัดกลุ่มใหม่ทันที · ย้ายช็อตข้ามกลุ่ม = เปลี่ยน Clip Color ใน Resolve', 'thv'),
            ui.Tree({'ID': 'tree', 'StyleSheet': CSS_TREE, 'MinimumSize': [0, 300], 'RootIsDecorated': False,
                     'AlternatingRowColors': False, 'IconSize': [246, 72], 'WordWrap': True}),
            ui.Button({'ID': 'sheet', 'Text': 'แตะกลุ่มเพื่อดูภาพตัวอย่าง', 'StyleSheet': CSS_PREVIEW + 'QPushButton{color:#636366;}',
                       'MinimumSize': [0, 150], 'IconSize': [440, 140], 'Weight': 0}),

            section('ขั้นที่ 2 · เกลี่ยเกรด'),
            caption('เกรดช็อตต้นแบบ → คลิกช็อตนั้นค้างไว้ในหน้า Color → กดปุ่มด้านล่าง'),
            ui.Label({'ID': 'active', 'Text': 'ยังไม่ได้เลือกช็อต', 'WordWrap': True, 'Weight': 0, 'MinimumSize': [0, 58],
                      'StyleSheet': 'QLabel{background:#1C1C1E;border-radius:12px;padding:10px 14px;color:#8E8E93;font-size:14px;}'}),
            ui.Button({'ID': 'copy', 'Text': 'Copy เกรดไปทั้งกลุ่ม', 'StyleSheet': CSS_PRIMARY,
                       'MinimumSize': [0, H_BTN], 'Weight': 0}),
            ui.CheckBox({'ID': 'onlynew', 'Text': 'ไม่ทับช็อตที่ copy ไปแล้ว', 'StyleSheet': CSS_TOGGLE,
                         'Checked': st.get('onlynew', True), 'Weight': 0, 'MinimumSize': [0, 36]}),

            caption('เปิดหน้า Color แล้วกด “วิเคราะห์ช็อต”', 'stage'),
            ui.TextEdit({'ID': 'log', 'ReadOnly': True, 'StyleSheet': CSS_LOG, 'MinimumSize': [0, 90]}),
            ui.Label({'Text': 'ColorSpeck · by SUNN. · v' + VERSION, 'StyleSheet': 'font-size:11px;color:#48484A;', 'Weight': 0,
                      'Alignment': {'AlignHCenter': True}, 'MinimumSize': [0, 20]}),
        ]))
    itm = win.GetItems()
    tree = itm['tree']
    hdr = tree.NewItem()
    hdr.Text[0] = 'กลุ่ม'
    hdr.Text[1] = 'ช็อต'
    tree.SetHeaderItem(hdr)
    tree.ColumnCount = 2
    tree.ColumnWidth[0] = 350
    try:
        tree.IconSize = [246, 72]
    except Exception:
        pass

    def pump():
        try:
            bmd.wait(0.001)  # noqa: F821
        except Exception:
            pass

    def log(m):
        itm['log'].Append(m)
        print(m)
        pump()

    def stage(m):
        itm['stage'].Text = m
        pump()

    def current():
        proj = r.GetProjectManager().GetCurrentProject()
        return proj, (proj.GetCurrentTimeline() if proj else None)

    def tc(frame, fps):
        f = int(frame)
        fr = int(round(fps))
        s_, ff = divmod(f, fr)
        m, s_ = divmod(s_, 60)
        h, m = divmod(m, 60)
        return '%02d:%02d:%02d:%02d' % (h, m, s_, ff)

    def shot_thumbs(idxs):
        """small jpg per shot (cached), fetched in parallel"""
        need = [i for i in idxs if i not in state['thumb']]
        if need:
            def one(i):
                s_ = state['shots'][i]
                return i, grab_jpg(state['ff'], s_['path'], s_['src'] + s_['dur'] * 0.5,
                                   os.path.join(state['thumbs'], 's%d.jpg' % i), h=72)
            with ThreadPoolExecutor(max_workers=max(4, min(12, os.cpu_count() or 8))) as pool:
                for i, jp in pool.map(one, need):
                    state['thumb'][i] = jp
        return [state['thumb'].get(i) for i in idxs]

    def group_sheet(gi, g):
        key = tuple(sorted(g)[:6])
        if key in state['rowsheet']:
            return state['rowsheet'][key]
        out = contact_sheet(state['ff'], shot_thumbs(list(key)),
                            os.path.join(state['thumbs'], 'row_%d_%d.jpg' % (gi, len(state['rowsheet']))))
        state['rowsheet'][key] = out
        return out

    def apply_groups():
        shots = state['shots']
        stage('ทำ thumbnail ของแต่ละกลุ่ม…')
        groups = cluster(state['feats'], itm['th'].Value / 100.0, state['dm'])
        multi = [g for g in groups if len(g) > 1]
        state['groups'] = multi
        state['sheets'] = {}
        colored = set()
        for gi, g in enumerate(multi[:len(COLORS)]):
            for i in g:
                shots[i]['ti'].SetClipColor(COLORS[gi])
                colored.add(i)
        for i, s_ in enumerate(shots):
            if i not in colored:
                try:
                    s_['ti'].ClearClipColor()
                except Exception:
                    pass
        tree.Clear()
        fps = state['fps']
        for gi, g in enumerate(multi):
            it = tree.NewItem()
            name = COLORS[gi] if gi < len(COLORS) else 'เกิน 16 สี'
            first = tc(min(shots[i]['start'] for i in g), fps)
            it.Text[0] = '●  %s\n%d ช็อต · เริ่ม %s' % (name, len(g), first)
            it.Text[1] = str(len(g))
            try:
                hx = CLIP_HEX.get(name, '#8E8E93')
                it.TextColor[0] = {'R': int(hx[1:3], 16) / 255.0, 'G': int(hx[3:5], 16) / 255.0,
                                   'B': int(hx[5:7], 16) / 255.0, 'A': 1}
            except Exception:
                pass
            sheet = group_sheet(gi, g)
            if sheet:
                try:
                    it.Icon[0] = ui.Icon({'File': sheet})
                except Exception:
                    pass
            tree.AddTopLevelItem(it)
        single = len(groups) - len(multi)
        it = tree.NewItem()
        it.Text[0] = '○  ไม่มีสี — เกรดรายช็อต'
        it.Text[1] = str(single)
        tree.AddTopLevelItem(it)
        itm['sheet'].Icon = ui.Icon({'File': ''})
        itm['sheet'].Text = 'แตะกลุ่มเพื่อดูภาพตัวอย่าง'
        over = len(multi) - len(COLORS)
        stage('%d กลุ่ม · %d ช็อตเดี่ยว%s' % (len(multi), single,
              ('  ⚠ เกิน 16 สี — เลื่อนไปทาง “กว้าง”' if over > 0 else '')))
        state['done'] = set()
        state['active_key'] = None
        refresh_active()

    def on_analyse(ev):
        proj, tl = current()
        if tl is None:
            stage('ไม่มี timeline ที่เปิดอยู่')
            return
        ff = find_ffmpeg(st.get('ff', ''))
        if not ff:
            stage('หา ffmpeg ไม่เจอ — ติดตั้งด้วย winget install ffmpeg')
            return
        state['ff'] = ff
        fps = tl_fps(tl, proj)
        state['fps'] = fps
        try:
            w = int(tl.GetSetting('timelineResolutionWidth'))
            h = int(tl.GetSetting('timelineResolutionHeight'))
        except Exception:
            w, h = 1080, 1920
        gw, gh = (32, 56) if h >= w else (56, 32)
        itm['analyse'].Enabled = False
        itm['analyse'].Text = 'กำลังวิเคราะห์…'
        t0 = time.time()
        shots = []
        for track, ti in timeline_items(tl):
            sw = source_window(ti, ti.GetMediaPoolItem(), fps)
            if sw:
                shots.append({'ti': ti, 'track': track, 'start': int(ti.GetStart()),
                              'path': sw[0], 'src': sw[1], 'dur': sw[2]})
        if not shots:
            stage('ไม่เจอคลิปที่มีไฟล์บน timeline')
            itm['analyse'].Enabled = True
            itm['analyse'].Text = 'วิเคราะห์ช็อตใน timeline'
            return
        reqs = [(i, s_['path'], s_['src'] + s_['dur'] * o) for i, s_ in enumerate(shots) for o in (0.2, 0.5, 0.8)]
        frames = [[] for _ in shots]
        workers = max(4, min(12, os.cpu_count() or 8))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for k, (req, px) in enumerate(zip(reqs, pool.map(lambda q: grab_rgb(ff, q[1], q[2], gw, gh), reqs))):
                frames[req[0]].append(px)
                if k % 6 == 0:
                    stage('ดึงภาพ %d / %d' % (k + 1, len(reqs)))
        stage('คำนวณความเหมือน…')
        feats = [features(f, gw, gh) for f in frames]
        state.update(shots=shots, feats=feats, dm=distance_matrix(feats), thumb={}, rowsheet={})
        log('%s — %d ช็อต · %.0f วินาที' % (tl.GetName(), len(shots), time.time() - t0))
        apply_groups()
        itm['analyse'].Enabled = True
        itm['analyse'].Text = 'วิเคราะห์ใหม่'

    def on_slider(ev):
        save_settings(dict(st, th2=itm['th'].Value))
        if state['shots']:
            apply_groups()

    def on_tree(ev):
        cur = tree.CurrentItem()
        if cur is None or not state['groups']:
            return
        rows = [tree.TopLevelItem(i) for i in range(tree.TopLevelItemCount())]
        try:
            gi = rows.index(cur)
        except ValueError:
            return
        if gi >= len(state['groups']):
            return
        if gi not in state['sheets']:
            stage('กำลังทำภาพตัวอย่าง…')
            jp = []
            for k, i in enumerate(sorted(state['groups'][gi])[:8]):
                s_ = state['shots'][i]
                jp.append(grab_jpg(state['ff'], s_['path'], s_['src'] + s_['dur'] * 0.5,
                                   os.path.join(state['thumbs'], 'g%d_%d.jpg' % (gi, k)), h=140))
            state['sheets'][gi] = contact_sheet(state['ff'], jp, os.path.join(state['thumbs'], 'sheet_%d.jpg' % gi))
        if state['sheets'][gi]:
            itm['sheet'].Text = ''
            itm['sheet'].Icon = ui.Icon({'File': state['sheets'][gi]})
        stage('กลุ่ม %s · %d ช็อต' % (COLORS[gi] if gi < len(COLORS) else '-', len(state['groups'][gi])))

    def on_copy(ev):
        proj, tl = current()
        if tl is None:
            stage('ไม่มี timeline ที่เปิดอยู่')
            return
        src = tl.GetCurrentVideoItem()
        if src is None:
            stage('ยังไม่ได้เลือกช็อต — คลิกช็อตต้นแบบในหน้า Color')
            return
        col = src.GetClipColor()
        if not col:
            stage('ช็อตนี้ไม่มี Clip Color — ใส่สีให้ก่อน หรือกดวิเคราะห์')
            return
        sid = item_key(src)
        skip = bool(itm['onlynew'].Checked)
        targets = [ti for _, ti in timeline_items(tl)
                   if item_key(ti) != sid and ti.GetClipColor() == col and not (skip and item_key(ti) in state['done'])]
        if not targets:
            stage('ไม่มีช็อตอื่นในกลุ่ม %s ที่ต้อง copy' % col)
            return
        stage('กำลัง copy ไป %d ช็อต…' % len(targets))
        ok = False
        try:
            ok = src.CopyGrades(targets)
        except Exception as e:
            log('CopyGrades error: %s' % e)
        if ok:
            for ti in targets:
                state['done'].add(item_key(ti))
            log('✓ %s → %d ช็อต (กลุ่ม %s)' % (src.GetName(), len(targets), col))
            state['active_key'] = None
            stage('เสร็จ ✓ copy ไป %d ช็อตในกลุ่ม %s' % (len(targets), col))
        else:
            stage('copy ไม่สำเร็จ — ต้องอยู่หน้า Color')
        save_settings(dict(st, th2=itm['th'].Value, onlynew=bool(itm['onlynew'].Checked)))

    def refresh_active(ev=None):
        """show which group the shot under the playhead belongs to (polled)"""
        try:
            proj, tl = current()
            ti = tl.GetCurrentVideoItem() if tl else None
        except Exception:
            ti = None
        if ti is None:
            txt, key = 'ยังไม่ได้เลือกช็อต — คลิกช็อตในหน้า Color', None
        else:
            col = ti.GetClipColor() or ''
            key = (item_key(ti), col)
            if key == state.get('active_key'):
                return
            n = 0
            if col:
                n = sum(1 for _, x in timeline_items(tl) if x.GetClipColor() == col) - 1
            if col:
                hx = CLIP_HEX.get(col, '#8E8E93')
                txt = ('<span style="color:#8E8E93;font-size:12px;">กำลังแก้กลุ่ม</span><br>'
                       '<span style="color:%s;font-size:18px;">●</span> <b style="color:#FFFFFF;font-size:16px;">%s</b>'
                       '<span style="color:#8E8E93;"> · %s · อีก %d ช็อตในกลุ่ม</span>' % (hx, col, ti.GetName(), n))
                itm['copy'].Text = 'Copy เกรดไปกลุ่ม %s (%d ช็อต)' % (col, n)
            else:
                txt = ('<span style="color:#8E8E93;font-size:12px;">กำลังแก้</span><br>'
                       '<b style="color:#FFFFFF;">%s</b><span style="color:#8E8E93;"> · ไม่มีกลุ่ม (ไม่มี Clip Color)</span>' % ti.GetName())
                itm['copy'].Text = 'Copy เกรดไปทั้งกลุ่ม'
            # highlight that group in the list
            if col in COLORS and state['groups']:
                gi = COLORS.index(col)
                try:
                    if gi < tree.TopLevelItemCount():
                        tree.TopLevelItem(gi).Selected = True
                        for k in range(tree.TopLevelItemCount()):
                            if k != gi:
                                tree.TopLevelItem(k).Selected = False
                except Exception:
                    pass
        if key != state.get('active_key'):
            state['active_key'] = key
            itm['active'].Text = txt

    def on_close(ev):
        try:
            timer.Stop()
        except Exception:
            pass
        shutil.rmtree(state['thumbs'], ignore_errors=True)
        disp.ExitLoop()

    win.On.spreadWin.Close = on_close
    win.On.analyse.Clicked = on_analyse
    win.On.th.SliderReleased = on_slider
    win.On.tree.ItemClicked = on_tree
    win.On.copy.Clicked = on_copy
    timer = None
    try:  # poll the Color page selection twice a second
        timer = ui.Timer({'ID': 'poll', 'Interval': 500, 'SingleShot': False})
        disp.On.poll.Timeout = refresh_active
        timer.Start()
    except Exception:
        try:
            win.On.poll.Timeout = refresh_active
            timer.Start()
        except Exception:
            pass
    win.Show()
    refresh_active()
    disp.RunLoop()
    win.Hide()


if 'bmd' in globals() or 'resolve' in globals() or 'app' in globals():
    main()
