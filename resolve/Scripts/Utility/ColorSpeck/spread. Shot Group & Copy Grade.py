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
  3. Same source: press "Copy to shots from the same file" -> the grade goes to every shot
                 that was cut from the same camera file. On an editor export the file is
                 read from the EP's FCPXML (EP.x.fcpxmld next to EP.x.mp4); without an XML the
                 shots are compared by image with a stricter threshold than step 1.

Installed by ColorSpeck Manager to
  %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\ColorSpeck\\
run it from Workspace > Scripts > ColorSpeck > spread. Shot Group & Copy Grade (or the ColorSpeck Dock)
Needs Resolve 18+ (tested target: 21) and ffmpeg.
"""
import os, re, json, math, time, subprocess, shutil, tempfile
import xml.etree.ElementTree as ET
from fractions import Fraction as F
try:
    from urllib.parse import unquote
except ImportError:  # pragma: no cover
    from urllib import unquote

VERSION = '2.3'
BTN_H = 34
SETTINGS = os.path.join(os.path.expanduser('~'), '.sunn_spread.json')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
COLORS = ['Orange', 'Apricot', 'Yellow', 'Lime', 'Olive', 'Green', 'Teal', 'Navy',
          'Blue', 'Purple', 'Violet', 'Pink', 'Tan', 'Beige', 'Brown', 'Chocolate']
GW, GH = 24, 42          # analysis frame (portrait); swapped for landscape
SAMPLES = (0.3, 0.5, 0.7)
SAME_TH = 0.15           # image fallback: max distance for 'same camera file' (step 1 default is 0.33)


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
# FCPXML (same parser as conform.) -> which camera file each part of the export shows
# ======================================================================
def T(s):
    if s is None or s == '':
        return F(0)
    s = s[:-1] if s.endswith('s') else s
    return F(s)


def interp_timemap(tm, t):
    pts = [(T(p.get('time')), T(p.get('value'))) for p in tm.findall('timept')]
    if not pts:
        return t
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    tl, vl = pts[-1]
    return vl + (t - tl)


class Plan(object):
    def __init__(self):
        self.items = []      # dicts: kind v/a, asset, src (sec Fraction), rec (sec), dur, lane, transform, flags
        self.notes = []      # things we could not carry over
        self.fps = F(25)
        self.width = 1920
        self.height = 1080
        self.name = 'Timeline'
        self.duration = F(0)


def build_plan(xml_path, project_index=0):
    root = ET.parse(xml_path).getroot()
    res = root.find('resources')
    formats = {f.get('id'): f for f in res.findall('format')}
    assets = {}
    for a in res.findall('asset'):
        mr = a.find('media-rep')
        src = mr.get('src') if mr is not None else a.get('src')
        path = unquote(src[len('file://'):]) if src and src.startswith('file://') else (src or '')
        assets[a.get('id')] = {
            'id': a.get('id'), 'name': a.get('name'), 'path': path,
            'v': a.get('hasVideo') == '1', 'a': a.get('hasAudio') == '1',
            'start': T(a.get('start')), 'dur': T(a.get('duration')),
        }
    medias = {m.get('id'): m for m in res.findall('media')}
    angles = {}
    for mid, m in medias.items():
        mc = m.find('multicam')
        if mc is None:
            continue
        for ang in mc.findall('mc-angle'):
            angles[(mid, ang.get('angleID'))] = (m.get('name') + '/' + ang.get('name'),
                                                 [c for c in ang if c.tag != 'gap'])

    projects = list(root.iter('project'))
    if not projects:
        raise ValueError('ไม่พบ project ในไฟล์นี้')
    proj = projects[min(project_index, len(projects) - 1)]
    seq = proj.find('sequence')
    plan = Plan()
    plan.name = proj.get('name') or 'Timeline'
    fmt = formats.get(seq.get('format'))
    if fmt is not None:
        if fmt.get('frameDuration'):
            plan.fps = 1 / T(fmt.get('frameDuration'))
        plan.width = int(fmt.get('width') or 1920)
        plan.height = int(fmt.get('height') or 1080)
    seq_start = T(seq.get('tcStart'))
    plan.duration = T(seq.get('duration'))
    plan.assets = assets

    def transform_of(el):
        tr = el.find('adjust-transform')
        if tr is None:
            return None
        out = {}
        if tr.get('scale'):
            sx, sy = (tr.get('scale').split() + [None])[:2]
            out['scale'] = (float(sx), float(sy or sx))
        if tr.get('position'):
            px, py = (tr.get('position').split() + ['0'])[:2]
            out['position'] = (float(px), float(py))
        if tr.get('rotation'):
            out['rotation'] = float(tr.get('rotation'))
        if tr.find('.//keyframe') is not None:
            out['animated'] = True
        return out or None

    def emit(kind, asset_id, src, rec, dur, lane, transform=None, flags=(), label=''):
        if asset_id not in assets:
            return
        a = assets[asset_id]
        if kind == 'v' and not a['v']:
            return
        if kind == 'a' and not a['a']:
            return
        plan.items.append({'kind': kind, 'asset': asset_id, 'src': src - a['start'], 'rec': rec,
                           'dur': dur, 'lane': lane, 'transform': transform,
                           'flags': list(flags), 'label': label or a['name']})

    def audio_disabled(el):
        if el.get('srcEnable') == 'video':
            return True
        acs = el.findall('audio-channel-source')
        return bool(acs) and all(x.get('enabled') == '0' for x in acs)

    def media_at(item, M):
        """angle item (asset-clip / clip) at multicam time M -> list of (kind, asset_id, media_time)."""
        u = T(item.get('start')) + (M - T(item.get('offset')))
        if item.tag == 'asset-clip':
            out = [('v', item.get('ref'), u)]
            if not audio_disabled(item):
                out.append(('a', item.get('ref'), u))
            return out
        out = []
        for c in item:
            if c.tag in ('asset-clip', 'clip', 'video', 'audio'):
                o, d = T(c.get('offset')), T(c.get('duration'))
                if d == 0 or o <= u < o + d:
                    if c.tag in ('video', 'audio'):
                        if c.get('ref') in assets:
                            out.append(('v' if c.tag == 'video' else 'a', c.get('ref'),
                                        T(c.get('start')) + (u - o)))
                    else:
                        out += media_at(c, u)
        return out

    def find_angle_item(key, M, label):
        name, items = angles[key]
        for it in items:
            o, d = T(it.get('offset')), T(it.get('duration'))
            if o <= M < o + d:
                return it
        plan.notes.append('%s: angle %s ไม่มี media ณ จุดที่ตัด' % (label, name))
        return None

    def walk(el, base, cstart, lane, window):
        for e in el:
            tag = e.tag
            if tag in ('mc-source', 'timeMap', 'conform-rate', 'metadata', 'note', 'marker', 'chapter-marker',
                       'keyword', 'rating', 'audio-channel-source', 'audio-role-source') or tag.startswith('adjust-') \
                    or tag.startswith('filter-') or tag == 'param' or tag == 'data':
                continue
            off, dur, st = T(e.get('offset')), T(e.get('duration')), T(e.get('start'))
            a0 = base + off - cstart
            elane = lane + int(e.get('lane') or 0)
            w = (max(window[0], a0), min(window[1], a0 + dur))
            label = '%s @%s' % (e.get('name') or tag, tc_str(a0, plan.fps))
            if tag == 'spine':
                walk(e, a0, F(0), elane, w)
                continue
            if tag == 'gap':
                walk(e, a0, st, elane, w)
                continue
            if tag == 'transition':
                plan.notes.append('transition "%s" ที่ %s — ต้องใส่เองใน Resolve' % (e.get('name'), tc_str(a0, plan.fps)))
                continue
            if tag == 'title':
                plan.notes.append('title "%s" ที่ %s — ข้าม' % (e.get('name'), tc_str(a0, plan.fps)))
                walk(e, a0, st, elane, w)
                continue
            if w[1] <= w[0]:
                continue
            enabled = e.get('enabled') != '0'
            tm = e.find('timeMap')
            flags = ['speed'] if tm is not None else []
            trim = w[0] - a0
            if tag == 'asset-clip' and enabled:
                ms = interp_timemap(tm, st + trim) if tm is not None else st + trim
                tr = transform_of(e)
                emit('v', e.get('ref'), ms, w[0], w[1] - w[0], elane, tr, flags)
                if not audio_disabled(e):
                    emit('a', e.get('ref'), ms, w[0], w[1] - w[0], elane, None, flags)
            elif tag in ('video', 'audio') and enabled:
                if e.get('ref') in assets:
                    ms = interp_timemap(tm, st + trim) if tm is not None else st + trim
                    emit('v' if tag == 'video' else 'a', e.get('ref'), ms, w[0], w[1] - w[0], elane,
                         transform_of(e) if tag == 'video' else None, flags)
                elif tag == 'video':
                    plan.notes.append('generator "%s" ที่ %s — ข้าม' % (e.get('name'), tc_str(a0, plan.fps)))
            elif tag == 'clip' and enabled:
                tr = transform_of(e)
                before = len(plan.items)
                walk(e, a0, st, elane, w)
                if tr:
                    for it in plan.items[before:]:
                        if it['kind'] == 'v' and not it['transform']:
                            it['transform'] = tr
                if tm is not None:
                    for it in plan.items[before:]:
                        it['flags'].append('speed')
                if e.find('filter-video') is not None:
                    plan.notes.append('"%s" มี effect (%s) — ต้องทำใหม่' % (e.get('name'), e.find('filter-video').get('name')))
                continue
            elif tag == 'ref-clip' and enabled:
                m = medias.get(e.get('ref'))
                sq = m.find('sequence') if m is not None else None
                if sq is not None and sq.find('spine') is not None:
                    walk(sq.find('spine'), a0, st, elane, w)
            elif tag == 'mc-clip' and enabled:
                mid = e.get('ref')
                en = e.get('srcEnable') or 'all'
                vsrc = asrc = None
                for s in e.findall('mc-source'):
                    se = s.get('srcEnable')
                    if se in ('video', 'all'): vsrc = s
                    if se in ('audio', 'all'): asrc = s
                if en == 'video': asrc = None
                if en == 'audio': vsrc = None
                M = interp_timemap(tm, st + trim) if tm is not None else st + trim
                for src_el, kind in ((vsrc, 'v'), (asrc, 'a')):
                    if src_el is None:
                        continue
                    key = (mid, src_el.get('angleID'))
                    if key not in angles:
                        continue
                    it = find_angle_item(key, M, label)
                    if it is None:
                        continue
                    for k, aid, mt in media_at(it, M):
                        if k != kind:
                            continue
                        tr = transform_of(src_el) if kind == 'v' else None
                        emit(kind, aid, mt, w[0], w[1] - w[0], elane, tr, flags, label=assets[aid]['name'] if aid in assets else '')
            # connected / nested children
            walk(e, a0, st, elane, w)

    spine = seq.find('spine')
    walk(spine, -seq_start, F(0), 0, (F(-10 ** 9), F(10 ** 9)))
    return plan


def tc_str(t, fps):
    f = int(round(t * fps))
    fr = int(round(fps))
    s, ff = divmod(f, fr)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return '%02d:%02d:%02d:%02d' % (h, m, s, ff)



XML_EXT = ('.fcpxml',)


def find_fcpxml(media_path):
    """editor export EP.2/EP.2.mp4 -> EP.2/EP.2.fcpxmld/Info.fcpxml (or EP.2.fcpxml) next to it.
    Falls back to the only FCPXML in that folder. '' if nothing found."""
    d = os.path.dirname(media_path)
    base = os.path.splitext(os.path.basename(media_path))[0].strip().lower()
    try:
        names = os.listdir(d)
    except OSError:
        return ''
    bundles, files = [], []
    for n in names:
        if n.startswith('._'):  # macOS AppleDouble files that come along on exFAT drives
            continue
        full = os.path.join(d, n)
        low = n.strip().lower()
        if low.endswith('.fcpxmld') and os.path.isfile(os.path.join(full, 'Info.fcpxml')):
            bundles.append((os.path.splitext(low)[0], os.path.join(full, 'Info.fcpxml')))
        elif low.endswith(XML_EXT) and os.path.isfile(full):
            files.append((os.path.splitext(low)[0], full))
    for stem, path in bundles + files:
        if stem.strip() == base:
            return path
    if len(bundles) + len(files) == 1:
        return (bundles + files)[0][1]
    return ''


def asset_key(plan, aid):
    a = plan.assets.get(aid) or {}
    p = (a.get('path') or '').replace('\\', '/').lower()
    return p or ('name:' + (a.get('name') or aid))


def visible_at(vis, t):
    """top-most enabled video item of the plan at sequence time t"""
    best = None
    for it in vis:
        if it['rec'] <= t < it['rec'] + it['dur'] and (best is None or it['lane'] >= best['lane']):
            best = it
    return best


def source_of(plan, vis, t0, dur):
    """which camera file is on screen for most of [t0, t0+dur] of the export
    -> (key, label, source seconds at the middle) or None"""
    votes = {}
    mid = None
    for k, o in enumerate((0.1, 0.3, 0.5, 0.7, 0.9)):
        t = F(t0 + dur * o).limit_denominator(100000)
        it = visible_at(vis, t)
        if it is None:
            continue
        key = asset_key(plan, it['asset'])
        votes[key] = votes.get(key, 0) + 1
        if k == 2 or mid is None:
            mid = (key, it, t)
    if not votes:
        return None
    key = max(votes, key=lambda kk: votes[kk])
    if mid[0] == key:
        it, t = mid[1], mid[2]
    else:
        it = [x for x in vis if asset_key(plan, x['asset']) == key][0]
        t = it['rec']
    a = plan.assets.get(it['asset']) or {}
    return key, a.get('name') or it['label'], float(it['src'] + (t - it['rec']))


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


def norm_path(p):
    return os.path.normcase(os.path.normpath(p or ''))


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
             'thumb': {}, 'rowsheet': {}, 'plans': {}, 'src': None, 'xml_pick': {}}

    def section(text):
        return ui.Label({'Text': text, 'StyleSheet': CSS_SECTION, 'Weight': 0, 'MinimumSize': [0, 30]})

    def caption(text, id_=None):
        d = {'Text': text, 'StyleSheet': CSS_CAPTION, 'Weight': 0, 'WordWrap': True, 'MinimumSize': [0, 22]}
        if id_:
            d['ID'] = id_
        return ui.Label(d)

    win = disp.AddWindow({'ID': 'spreadWin', 'WindowTitle': 'spread.', 'Geometry': [240, 30, 500, 1010]},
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
            ui.Tree({'ID': 'tree', 'StyleSheet': CSS_TREE, 'MinimumSize': [0, 250], 'RootIsDecorated': False,
                     'AlternatingRowColors': False, 'IconSize': [246, 72], 'WordWrap': True}),
            ui.Button({'ID': 'sheet', 'Text': 'แตะกลุ่มเพื่อดูภาพตัวอย่าง', 'StyleSheet': CSS_PREVIEW + 'QPushButton{color:#636366;}',
                       'MinimumSize': [0, 150], 'IconSize': [440, 140], 'Weight': 0}),

            section('ขั้นที่ 2 · เกลี่ยเกรด'),
            caption('เกรดช็อตต้นแบบ → คลิกช็อตนั้นค้างไว้ในหน้า Color → กดปุ่มด้านล่าง'),
            ui.Label({'ID': 'active', 'Text': 'ยังไม่ได้เลือกช็อต', 'WordWrap': True, 'Weight': 0, 'MinimumSize': [0, 58],
                      'StyleSheet': 'QLabel{background:#1C1C1E;border-radius:12px;padding:10px 14px;color:#8E8E93;font-size:14px;}'}),
            ui.Button({'ID': 'copy', 'Text': 'Copy เกรดไปทั้งกลุ่ม', 'StyleSheet': CSS_PRIMARY,
                       'MinimumSize': [0, H_BTN], 'Weight': 0}),
            ui.Button({'ID': 'copysrc', 'Text': 'Copy เกรดไปช็อตจากไฟล์เดียวกัน', 'StyleSheet': CSS_PRIMARY,
                       'MinimumSize': [0, H_BTN], 'Weight': 0}),
            caption('ไฟล์เดียวกัน: อ่านจาก FCPXML ของ EP (หาเองข้างไฟล์ export) · ไม่มี XML จะเทียบภาพแทน', 'xmlinfo'),
            ui.Button({'ID': 'pickxml', 'Text': 'เลือก FCPXML เอง…', 'StyleSheet': CSS_SECONDARY,
                       'MinimumSize': [0, 38], 'Weight': 0}),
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

    def measure(proj, tl):
        """grab small frames of every shot and compute features -> state['shots'/'feats'/'dm']"""
        ff = find_ffmpeg(st.get('ff', ''))
        if not ff:
            stage('หา ffmpeg ไม่เจอ — ติดตั้งด้วย winget install ffmpeg')
            return False
        state['ff'] = ff
        fps = tl_fps(tl, proj)
        state['fps'] = fps
        try:
            w = int(tl.GetSetting('timelineResolutionWidth'))
            h = int(tl.GetSetting('timelineResolutionHeight'))
        except Exception:
            w, h = 1080, 1920
        gw, gh = (32, 56) if h >= w else (56, 32)
        t0 = time.time()
        shots = []
        for track, ti in timeline_items(tl):
            sw = source_window(ti, ti.GetMediaPoolItem(), fps)
            if sw:
                shots.append({'ti': ti, 'track': track, 'start': int(ti.GetStart()),
                              'path': sw[0], 'src': sw[1], 'dur': sw[2]})
        if not shots:
            stage('ไม่เจอคลิปที่มีไฟล์บน timeline')
            return False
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
        state.update(shots=shots, feats=feats, dm=distance_matrix(feats), thumb={}, rowsheet={},
                     tl_name=tl.GetName())
        log('%s — %d ช็อต · %.0f วินาที' % (tl.GetName(), len(shots), time.time() - t0))
        return True

    def on_analyse(ev):
        proj, tl = current()
        if tl is None:
            stage('ไม่มี timeline ที่เปิดอยู่')
            return
        itm['analyse'].Enabled = False
        itm['analyse'].Text = 'กำลังวิเคราะห์…'
        ok = measure(proj, tl)
        if ok:
            apply_groups()
        itm['analyse'].Enabled = True
        itm['analyse'].Text = 'วิเคราะห์ใหม่' if ok else 'วิเคราะห์ช็อตใน timeline'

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

    # ------------------------------------------------------------------ same source file
    def plan_for(media_path):
        """FCPXML plan for an editor export (cached); None = this file is not an export with an XML"""
        k = norm_path(media_path)
        if k in state['plans']:
            return state['plans'][k]
        xml = state['xml_pick'].get(k) or find_fcpxml(media_path)
        plan = None
        if xml:
            try:
                plan = build_plan(xml)
                plan.xml = xml
                plan.vis = [it for it in plan.items if it['kind'] == 'v']
                log('FCPXML: %s (%d ชิ้นภาพ)' % (xml, len(plan.vis)))
            except Exception as e:
                log('อ่าน FCPXML ไม่ได้: %s — %s' % (xml, e))
                plan = None
        state['plans'][k] = plan
        return plan

    def source_table(tl):
        """item key -> (source key, label, how) for every enabled shot; cached per timeline + cut list"""
        items = timeline_items(tl)
        sig = (tl.GetName(), tuple(item_key(ti) for _, ti in items))
        if state['src'] and state['src'][0] == sig:
            return state['src'][1]
        proj = r.GetProjectManager().GetCurrentProject()
        fps = tl_fps(tl, proj)
        table, by_file = {}, {}
        for _, ti in items:
            mpi = ti.GetMediaPoolItem()
            sw = source_window(ti, mpi, fps)
            if not sw:
                continue
            plan = plan_for(sw[0])
            if plan is not None:
                got = source_of(plan, plan.vis, sw[1], sw[2])
                if got:
                    table[item_key(ti)] = (got[0], got[1], 'xml')
                    continue
            # real camera file on the timeline (e.g. a conform. timeline): the file itself is the source
            table[item_key(ti)] = (norm_path(sw[0]), os.path.basename(sw[0]), 'file')
            by_file.setdefault(norm_path(sw[0]), []).append(item_key(ti))
        # one long file under most of the timeline = an editor export without an XML -> compare images
        n = max(1, len(items))
        for k, keys in by_file.items():
            if len(keys) >= 4 and len(keys) >= 0.6 * n:
                for kk in keys:
                    table[kk] = (None, table[kk][1], 'image')
        state['src'] = (sig, table)
        return table

    def image_matches(proj, tl, sid):
        """fallback without an XML: shots whose frames look nearly identical to the selected one"""
        if not state['shots'] or state.get('tl_name') != tl.GetName():
            stage('ไม่มี FCPXML — กำลังเทียบภาพทุกช็อต…')
            if not measure(proj, tl):
                return None
        idx = dict((item_key(s_['ti']), i) for i, s_ in enumerate(state['shots']))
        if sid not in idx:
            return []
        me = state['feats'][idx[sid]]
        if me is None:
            return []
        out = []
        for k, i in idx.items():
            f = state['feats'][i]
            if k != sid and f is not None and distance(me, f) <= SAME_TH:
                out.append(k)
        return out

    def same_source_keys(tl, ti, measure_ok=False):
        """-> (label, how, [item keys of the other shots from the same file]) or None"""
        table = source_table(tl)
        sid = item_key(ti)
        if sid not in table:
            return None
        key, label, how = table[sid]
        if how == 'image':
            if not measure_ok:
                return label, how, None
            proj = r.GetProjectManager().GetCurrentProject()
            m = image_matches(proj, tl, sid)
            return (label, how, m) if m is not None else None
        return label, how, [k for k, v in table.items() if k != sid and v[0] == key]

    def on_copysrc(ev):
        proj, tl = current()
        if tl is None:
            stage('ไม่มี timeline ที่เปิดอยู่')
            return
        src = tl.GetCurrentVideoItem()
        if src is None:
            stage('ยังไม่ได้เลือกช็อต — คลิกช็อตต้นแบบในหน้า Color')
            return
        itm['copysrc'].Enabled = False
        try:
            got = same_source_keys(tl, src, measure_ok=True)
        finally:
            itm['copysrc'].Enabled = True
        if got is None:
            stage('หาไฟล์ต้นทางของช็อตนี้ไม่ได้')
            return
        label, how, keys = got
        skip = bool(itm['onlynew'].Checked)
        want = set(k for k in keys if not (skip and k in state['done']))
        targets = [ti for _, ti in timeline_items(tl) if item_key(ti) in want]
        if not targets:
            stage('ไม่มีช็อตอื่นที่ภาพเหมือนกัน' if how == 'image' else 'ไม่มีช็อตอื่นจาก %s ที่ต้อง copy' % label)
            return
        stage('กำลัง copy ไป %d ช็อต…' % len(targets))
        ok = False
        try:
            ok = src.CopyGrades(targets)
        except Exception as e:
            log('CopyGrades error: %s' % e)
        fps = state.get('fps') or tl_fps(tl, proj)
        if ok:
            for ti in targets:
                state['done'].add(item_key(ti))
            where = {'xml': 'FCPXML', 'file': 'ไฟล์บน timeline', 'image': 'เทียบภาพ'}[how]
            log('✓ %s → %d ช็อตจากไฟล์เดียวกัน (%s, %s): %s' % (
                src.GetName(), len(targets), label, where,
                ', '.join(tc(int(ti.GetStart()), fps) for ti in targets[:20]) + (' …' if len(targets) > 20 else '')))
            state['active_key'] = None
            if how == 'image':
                stage('เสร็จ ✓ copy ไป %d ช็อตที่ภาพเหมือนกัน (ไม่มี FCPXML)' % len(targets))
            else:
                stage('เสร็จ ✓ copy ไป %d ช็อตจาก %s' % (len(targets), label))
        else:
            stage('copy ไม่สำเร็จ — ต้องอยู่หน้า Color')
        save_settings(dict(st, th2=itm['th'].Value, onlynew=bool(itm['onlynew'].Checked)))

    def on_pickxml(ev):
        proj, tl = current()
        ti = tl.GetCurrentVideoItem() if tl else None
        mpi = ti.GetMediaPoolItem() if ti else None
        path = ''
        try:
            path = mpi.GetClipProperty('File Path') if mpi else ''
        except Exception:
            pass
        if not path:
            stage('คลิกช็อตใน timeline ก่อน แล้วค่อยเลือก FCPXML')
            return
        p = fu.RequestFile(os.path.dirname(path), '', {'FReqS_Filter': 'FCPXML (*.fcpxml)|*.fcpxml'})
        if not p:
            return
        p = p.strip().strip('"')
        if os.path.isdir(p) and os.path.isfile(os.path.join(p, 'Info.fcpxml')):
            p = os.path.join(p, 'Info.fcpxml')
        state['xml_pick'][norm_path(path)] = p
        state['plans'].pop(norm_path(path), None)
        state['src'] = None
        state['active_key'] = None
        itm['xmlinfo'].Text = 'FCPXML: ' + p
        refresh_active()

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
            srcline = ''
            try:
                got = same_source_keys(tl, ti)
            except Exception as e:
                got = None
                print('spread. same source: %s' % e)
            if got:
                label, how, keys = got
                if keys is None:
                    srcline = ('<br><span style="color:#8E8E93;">ไฟล์ต้นทาง: ไม่มี FCPXML · กดปุ่มแล้วจะเทียบภาพ</span>')
                    itm['copysrc'].Text = 'Copy เกรดไปช็อตจากไฟล์เดียวกัน'
                else:
                    srcline = ('<br><span style="color:#8E8E93;">ไฟล์ต้นทาง </span><b style="color:#FFFFFF;">%s</b>'
                               '<span style="color:#8E8E93;"> · อีก %d ช็อต</span>' % (label, len(keys)))
                    itm['copysrc'].Text = 'Copy เกรดไปช็อตจาก %s (%d ช็อต)' % (label, len(keys))
                if how == 'xml':
                    plan = None
                    for pl in state['plans'].values():
                        if pl is not None:
                            plan = pl
                    if plan is not None:
                        itm['xmlinfo'].Text = 'FCPXML: ' + plan.xml
            else:
                itm['copysrc'].Text = 'Copy เกรดไปช็อตจากไฟล์เดียวกัน'
            n = 0
            if col:
                n = sum(1 for _, x in timeline_items(tl) if x.GetClipColor() == col) - 1
            if col:
                hx = CLIP_HEX.get(col, '#8E8E93')
                txt = ('<span style="color:#8E8E93;font-size:12px;">กำลังแก้กลุ่ม</span><br>'
                       '<span style="color:%s;font-size:18px;">●</span> <b style="color:#FFFFFF;font-size:16px;">%s</b>'
                       '<span style="color:#8E8E93;"> · %s · อีก %d ช็อตในกลุ่ม</span>' % (hx, col, ti.GetName(), n)) + srcline
                itm['copy'].Text = 'Copy เกรดไปกลุ่ม %s (%d ช็อต)' % (col, n)
            else:
                txt = ('<span style="color:#8E8E93;font-size:12px;">กำลังแก้</span><br>'
                       '<b style="color:#FFFFFF;">%s</b><span style="color:#8E8E93;"> · ไม่มีกลุ่ม (ไม่มี Clip Color)</span>' % ti.GetName()) + srcline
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
    win.On.copysrc.Clicked = on_copysrc
    win.On.pickxml.Clicked = on_pickxml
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
