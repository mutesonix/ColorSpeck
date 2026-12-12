# -*- coding: utf-8 -*-
"""
spread. — group shots from the same camera setup and copy a grade across the group
by SUNN. (Trithaset Chaimongkol)

Workflow (Color page):
  1. Analyse   : every enabled clip on the timeline gets a few tiny frames via ffmpeg,
                 shots that look alike (colour palette + layout) are grouped and each
                 group gets its own Clip Color. Fix a group by hand simply by changing a
                 clip's Clip Color in Resolve.
  2. Copy grade: grade one shot, keep it selected, press "Copy" -> the grade goes to every
                 clip on the timeline that has the same Clip Color.

Install: copy this file to
  %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\
then run it from Workspace > Scripts > spread. Shot Group & Copy Grade
Needs Resolve 18+ (tested target: 21) and ffmpeg.
"""
import os, re, json, math, time, subprocess, shutil, tempfile

VERSION = '1.0'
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
# features + grouping (pure python)
# ======================================================================
def features(frames, w, h):
    """frames: list of rgb bytearrays -> dict(hist=64 floats, lay=block luma vector, sat=mean saturation)"""
    hist = [0.0] * 64
    bw, bh = 4, 6 if h > w else 4
    bw, bh = (4, 6) if h > w else (6, 4)
    lay = [0.0] * (bw * bh)
    n = 0
    for px in frames:
        if px is None:
            continue
        n += 1
        for y in range(h):
            by = y * bh // h
            for x in range(w):
                i = (y * w + x) * 3
                r, g, b = px[i], px[i + 1], px[i + 2]
                hist[(r >> 6) * 16 + (g >> 6) * 4 + (b >> 6)] += 1
                lay[by * bw + x * bw // w] += 0.299 * r + 0.587 * g + 0.114 * b
    if not n:
        return None
    s = sum(hist) or 1.0
    hist = [v / s for v in hist]
    m = sum(lay) / len(lay)
    sd = math.sqrt(sum((v - m) ** 2 for v in lay) / len(lay)) or 1.0
    lay = [(v - m) / sd for v in lay]
    return {'hist': hist, 'lay': lay}


def distance(a, b):
    bc = sum(math.sqrt(x * y) for x, y in zip(a['hist'], b['hist']))      # 1 = identical palette
    dh = math.sqrt(max(0.0, 1.0 - bc))
    corr = sum(x * y for x, y in zip(a['lay'], b['lay'])) / len(a['lay'])  # -1..1
    dl = (1.0 - corr) / 2.0
    return 0.7 * dh + 0.3 * dl


def cluster(feats, threshold):
    """average-linkage agglomerative clustering; feats: list (None = skip). returns list of groups (index lists)"""
    idx = [i for i, f in enumerate(feats) if f is not None]
    D = {}
    for a in range(len(idx)):
        for b in range(a + 1, len(idx)):
            D[(idx[a], idx[b])] = distance(feats[idx[a]], feats[idx[b]])
    d = lambda i, j: D[(i, j)] if i < j else D[(j, i)]
    groups = [[i] for i in idx]
    while True:
        best = None
        for a in range(len(groups)):
            for b in range(a + 1, len(groups)):
                tot = 0.0
                for i in groups[a]:
                    for j in groups[b]:
                        tot += d(i, j)
                avg = tot / (len(groups[a]) * len(groups[b]))
                if best is None or avg < best[0]:
                    best = (avg, a, b)
        if best is None or best[0] > threshold:
            break
        _, a, b = best
        groups[a] = groups[a] + groups[b]
        del groups[b]
    groups.sort(key=lambda g: (-len(g), min(g)))
    return groups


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
# UI
# ======================================================================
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
    state = {'shots': [], 'feats': [], 'groups': [], 'thumbs': tempfile.mkdtemp(prefix='spread_'), 'sheets': {}}

    win = disp.AddWindow({'ID': 'spreadWin', 'WindowTitle': 'spread. — จัดกลุ่มช็อต + copy เกรด', 'Geometry': [220, 90, 900, 760]},
        ui.VGroup({'Spacing': 6}, [
            ui.Label({'Text': '<b>spread.</b>  จัดกลุ่มช็อตที่ถ่ายฝั่งเดียวกัน (Clip Color) · เกรดช็อตเดียวแล้ว copy ไปทั้งกลุ่ม', 'Weight': 0, 'WordWrap': True}),
            ui.HGroup({'Weight': 0}, [
                ui.Label({'Text': 'ความละเอียดการแบ่งกลุ่ม', 'Weight': 0, 'MinimumSize': [170, BTN_H]}),
                ui.Slider({'ID': 'th', 'Minimum': 5, 'Maximum': 60, 'Value': int(st.get('th', 22)), 'Orientation': 'Horizontal'}),
                ui.Label({'ID': 'thv', 'Text': '', 'Weight': 0, 'MinimumSize': [150, BTN_H]}),
            ]),
            ui.HGroup({'Weight': 0}, [
                ui.Button({'ID': 'analyse', 'Text': '1 · วิเคราะห์ + จัดกลุ่ม', 'MinimumSize': [0, BTN_H + 6]}),
                ui.Button({'ID': 'regroup', 'Text': 'จัดกลุ่มใหม่ตามค่าที่เลื่อน', 'MinimumSize': [0, BTN_H + 6], 'Enabled': False}),
            ]),
            ui.Tree({'ID': 'tree', 'HeaderHidden': False, 'SortingEnabled': False, 'MinimumSize': [0, 200]}),
            ui.Button({'ID': 'sheet', 'Text': '', 'Flat': True, 'MinimumSize': [0, 160], 'IconSize': [860, 150], 'Weight': 0}),
            ui.HGroup({'Weight': 0}, [
                ui.Button({'ID': 'copy', 'Text': '2 · Copy เกรดช็อตที่เลือกอยู่ → ทั้งกลุ่ม (สีเดียวกัน)', 'MinimumSize': [0, BTN_H + 10]}),
            ]),
            ui.CheckBox({'ID': 'onlynew', 'Text': 'ข้ามช็อตที่เคย copy ไปแล้วในรอบนี้ (เก็บงานที่แก้รายช็อตไว้)', 'Checked': st.get('onlynew', False),
                         'Weight': 0, 'MinimumSize': [0, 28]}),
            ui.Label({'ID': 'stage', 'Text': 'เปิดหน้า Color แล้วกด 1', 'Weight': 0, 'MinimumSize': [0, 24]}),
            ui.TextEdit({'ID': 'log', 'ReadOnly': True, 'MinimumSize': [0, 120]}),
            ui.Label({'Text': 'ColorSpeck · by LAB. x SUNN. · v' + VERSION, 'Weight': 0, 'Alignment': {'AlignRight': True}}),
        ]))
    itm = win.GetItems()
    hdr = itm['tree'].NewItem()
    hdr.Text[0] = 'กลุ่ม'
    hdr.Text[1] = 'ช็อต'
    hdr.Text[2] = 'ตำแหน่งบน timeline'
    itm['tree'].SetHeaderItem(hdr)
    itm['tree'].ColumnCount = 3
    itm['tree'].ColumnWidth[0] = 130
    itm['tree'].ColumnWidth[1] = 60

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

    def th_value():
        return itm['th'].Value / 100.0

    def show_th(ev=None):
        v = itm['th'].Value
        itm['thv'].Text = '%d  (%s)' % (v, 'แยกละเอียด' if v < 18 else ('รวมกว้าง' if v > 32 else 'กลาง'))

    def current():
        proj = r.GetProjectManager().GetCurrentProject()
        tl = proj.GetCurrentTimeline() if proj else None
        return proj, tl

    def tc(frame, fps):
        f = int(frame)
        fr = int(round(fps))
        s, ff = divmod(f, fr)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return '%02d:%02d:%02d:%02d' % (h, m, s, ff)

    def apply_groups():
        proj, tl = current()
        shots, feats = state['shots'], state['feats']
        groups = cluster(feats, th_value())
        multi = [g for g in groups if len(g) > 1]
        state['groups'] = multi
        colored = set()
        for gi, g in enumerate(multi[:len(COLORS)]):
            for i in g:
                shots[i]['ti'].SetClipColor(COLORS[gi])
                colored.add(i)
        for i, s in enumerate(shots):
            if i not in colored:
                try:
                    s['ti'].ClearClipColor()
                except Exception:
                    pass
        # tree
        itm['tree'].Clear()
        fps = state['fps']
        for gi, g in enumerate(multi):
            it = itm['tree'].NewItem()
            it.Text[0] = COLORS[gi] if gi < len(COLORS) else '(เกิน 16 สี)'
            it.Text[1] = str(len(g))
            it.Text[2] = ', '.join(tc(shots[i]['start'], fps) for i in sorted(g)[:8]) + (' …' if len(g) > 8 else '')
            itm['tree'].AddTopLevelItem(it)
        single = len(groups) - len(multi)
        it = itm['tree'].NewItem()
        it.Text[0] = '(ไม่มีสี)'
        it.Text[1] = str(single)
        it.Text[2] = 'ช็อตที่ไม่เหมือนช็อตไหน — เกรดรายช็อต'
        itm['tree'].AddTopLevelItem(it)
        state['sheets'] = {}
        over = len(multi) - len(COLORS)
        log('จัดได้ %d กลุ่ม (%d ช็อต) + %d ช็อตเดี่ยว%s' % (len(multi), sum(len(g) for g in multi), single,
              ('  ⚠ เกิน 16 สี %d กลุ่ม — เลื่อนไปทาง "รวมกว้าง" แล้วกดจัดกลุ่มใหม่' % over) if over > 0 else ''))
        stage('ดูสีบน timeline ได้เลย · ย้ายช็อตข้ามกลุ่ม = เปลี่ยน Clip Color ใน Resolve เอง')
        state['done'] = set()

    def on_analyse(ev):
        proj, tl = current()
        if tl is None:
            log('✗ ไม่มี timeline ที่เปิดอยู่')
            return
        ff = find_ffmpeg(st.get('ff', ''))
        if not ff:
            log('✗ หา ffmpeg ไม่เจอ (winget install ffmpeg)')
            return
        state['ff'] = ff
        fps = tl_fps(tl, proj)
        state['fps'] = fps
        try:
            w = int(tl.GetSetting('timelineResolutionWidth'))
            h = int(tl.GetSetting('timelineResolutionHeight'))
        except Exception:
            w, h = 1080, 1920
        gw, gh = (GW, GH) if h >= w else (GH, GW)
        itm['analyse'].Enabled = False
        t0 = time.time()
        shots = []
        for track, ti in timeline_items(tl):
            mpi = ti.GetMediaPoolItem()
            sw = source_window(ti, mpi, fps)
            if sw is None:
                continue
            shots.append({'ti': ti, 'track': track, 'start': int(ti.GetStart()), 'path': sw[0], 'src': sw[1], 'dur': sw[2]})
        if not shots:
            log('✗ ไม่เจอคลิปที่มีไฟล์บน timeline')
            itm['analyse'].Enabled = True
            return
        log('timeline "%s" — %d ช็อต · ดึงภาพ %d เฟรม…' % (tl.GetName(), len(shots), len(shots) * len(SAMPLES)))
        reqs = []
        for i, s in enumerate(shots):
            for o in SAMPLES:
                reqs.append((i, s['path'], s['src'] + s['dur'] * o))
        workers = max(4, min(12, os.cpu_count() or 8))
        frames = [[] for _ in shots]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for k, (req, px) in enumerate(zip(reqs, pool.map(lambda q: grab_rgb(ff, q[1], q[2], gw, gh), reqs))):
                frames[req[0]].append(px)
                if k % 6 == 0:
                    stage('ดึงภาพ %d/%d' % (k + 1, len(reqs)))
        feats = [features(f, gw, gh) for f in frames]
        state['shots'], state['feats'], state['gw'], state['gh'] = shots, feats, gw, gh
        log('ดึงภาพเสร็จ %.0f วินาที' % (time.time() - t0))
        apply_groups()
        itm['analyse'].Enabled = True
        itm['regroup'].Enabled = True

    def on_regroup(ev):
        if state['shots']:
            save_settings(dict(st, th=itm['th'].Value))
            apply_groups()

    def on_tree(ev):
        cur = itm['tree'].CurrentItem()
        if cur is None or not state['groups']:
            return
        name = cur.Text[0]
        if name not in COLORS:
            return
        gi = COLORS.index(name)
        if gi >= len(state['groups']):
            return
        if gi not in state['sheets']:
            stage('ทำภาพตัวอย่างกลุ่ม %s…' % name)
            jp = []
            for k, i in enumerate(sorted(state['groups'][gi])[:10]):
                s = state['shots'][i]
                jp.append(grab_jpg(state['ff'], s['path'], s['src'] + s['dur'] * 0.5,
                                   os.path.join(state['thumbs'], 'g%d_%d.jpg' % (gi, k))))
            state['sheets'][gi] = contact_sheet(state['ff'], jp, os.path.join(state['thumbs'], 'sheet_%d.jpg' % gi))
            stage('กลุ่ม %s — %d ช็อต' % (name, len(state['groups'][gi])))
        if state['sheets'][gi]:
            itm['sheet'].Icon = ui.Icon({'File': state['sheets'][gi]})

    def on_copy(ev):
        proj, tl = current()
        if tl is None:
            log('✗ ไม่มี timeline ที่เปิดอยู่')
            return
        src = tl.GetCurrentVideoItem()
        if src is None:
            log('✗ ไม่ได้เลือกช็อต — เปิดหน้า Color แล้วคลิกช็อตที่เกรดเสร็จ')
            return
        col = src.GetClipColor()
        if not col:
            log('✗ ช็อตที่เลือกไม่มี Clip Color — ใส่สีให้มันก่อน หรือกด 1 เพื่อจัดกลุ่ม')
            return
        sid = item_key(src)
        skip = bool(itm['onlynew'].Checked)
        done = state.setdefault('done', set())
        targets = []
        for track, ti in timeline_items(tl):
            if item_key(ti) == sid or ti.GetClipColor() != col:
                continue
            if skip and item_key(ti) in done:
                continue
            targets.append(ti)
        if not targets:
            log('ไม่มีช็อตอื่นในกลุ่มสี %s' % col)
            return
        stage('copy เกรดไป %d ช็อต…' % len(targets))
        ok = False
        try:
            ok = src.CopyGrades(targets)
        except Exception as e:
            log('✗ CopyGrades error: %s' % e)
        if ok:
            for ti in targets:
                done.add(item_key(ti))
            log('✓ copy เกรดจาก "%s" (%s) → %d ช็อตในกลุ่ม %s' % (src.GetName(), tc(src.GetStart(), state.get('fps', tl_fps(tl, proj))), len(targets), col))
            stage('เสร็จ ✓ — ช็อตไหนแสงต่างก็เก็บต่อรายช็อตได้เลย')
        else:
            log('✗ copy ไม่สำเร็จ (ต้องอยู่หน้า Color และ Resolve 18+)')
        save_settings(dict(st, th=itm['th'].Value, onlynew=bool(itm['onlynew'].Checked)))

    def on_close(ev):
        shutil.rmtree(state['thumbs'], ignore_errors=True)
        disp.ExitLoop()

    win.On.spreadWin.Close = on_close
    win.On.analyse.Clicked = on_analyse
    win.On.regroup.Clicked = on_regroup
    win.On.th.ValueChanged = show_th
    win.On.tree.ItemClicked = on_tree
    win.On.copy.Clicked = on_copy
    show_th()
    win.Show()
    disp.RunLoop()
    win.Hide()


if 'bmd' in globals() or 'resolve' in globals() or 'app' in globals():
    main()
