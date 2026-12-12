# -*- coding: utf-8 -*-
"""
conform. — FCPXML -> DaVinci Resolve importer
by SUNN. (Trithaset Chaimongkol)

Builds the timeline directly through the Resolve API instead of Resolve's own
FCPXML importer:
  * multicam clips are flattened to the active angle (video + audio angle)
  * footage is relinked by scanning a footage folder (A/B/C prefix swaps OK,
    picks the right camera folder, checks file size vs clip length)
  * only media that is actually on the timeline gets imported
  * scale / position / rotation are applied; speed-ramped clips are placed at
    100% speed and marked orange so you can fix them by hand

Install: copy this file to
  %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility\\
then run it from Workspace > Scripts > conform. FCPXML Import
"""
import os, re, sys, json, time
import xml.etree.ElementTree as ET
from fractions import Fraction as F
try:
    from urllib.parse import unquote
except ImportError:  # pragma: no cover
    from urllib import unquote

VERSION = '1.13'
MEDIA_EXT = ('.MP4', '.MOV', '.MXF', '.WAV', '.MP3', '.AIF', '.AIFF', '.M4A', '.BRAW', '.R3D', '.MTS', '.AVI', '.PNG', '.JPG', '.JPEG', '.TIF', '.TIFF', '.PSD')
BTN_H = 34   # tall enough for Thai vowel/tone marks at 125-150% Windows scaling
CHK_H = 28
SETTINGS = os.path.join(os.path.expanduser('~'), '.sunn_conform.json')


# ======================================================================
# time helpers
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


# ======================================================================
# FCPXML -> flat placement list
# ======================================================================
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


# ======================================================================
# relink
# ======================================================================
def scan_footage(roots, log=print):
    files = []
    for r in roots:
        for dp, dn, fn in os.walk(r):
            dn[:] = [d for d in dn if not d.startswith('.') and not d.startswith('$')]
            for f in fn:
                if f.startswith('._') or not f.upper().endswith(MEDIA_EXT):
                    continue
                p = os.path.join(dp, f)
                try:
                    files.append((p, os.path.getsize(p)))
                except OSError:
                    pass
    by_name, by_num = {}, {}
    for p, sz in files:
        n = os.path.basename(p).upper()
        by_name.setdefault(n, []).append((p, sz))
        m = re.match(r'^[A-Z]+(\d+)(\.[A-Z0-9]+)$', n)
        if m:
            by_num.setdefault(m.group(1) + m.group(2), []).append((p, sz))
    log('สแกนฟุตเจอ %d ไฟล์' % len(files))
    return by_name, by_num


def split_dirs(p):
    return [x for x in re.split(r'[\\/]+', os.path.dirname(p)) if x]


def suffix_score(a, b):
    s = 0
    for x, y in zip(reversed(a), reversed(b)):
        if x.lower() == y.lower():
            s += 1
        else:
            break
    return s


def relink_assets(plan_assets, index):
    """plan_assets: {id: asset dict}. Returns {id: (path or None, how, suspicious)}"""
    by_name, by_num = index
    rows = {}
    for aid, a in plan_assets.items():
        fn = os.path.basename(a['path'].replace('\\', '/')).upper()
        cands = list(by_name.get(fn, []))
        m = re.match(r'^[A-Z]+(\d+)(\.[A-Z0-9]+)$', fn)
        if m:
            for c in by_num.get(m.group(1) + m.group(2), []):
                if c not in cands:
                    cands.append(c)
        rows[aid] = (a, cands)
    ratios = sorted(c[0][1] / float(a['dur']) for a, c in rows.values()
                    if a['v'] and len(c) == 1 and a['dur'] > 20)
    med = ratios[len(ratios) // 2] if ratios else None
    out = {}
    for aid, (a, cands) in rows.items():
        if os.path.exists(a['path']):
            out[aid] = (a['path'], 'path เดิม', False)
            continue
        if not cands:
            out[aid] = (None, 'ไม่เจอ', False)
            continue
        od = split_dirs(a['path'])
        best = None
        for p, sz in cands:
            ratio = sz / float(a['dur']) if a['dur'] else 0
            ok = (not a['v']) or med is None or a['dur'] < 5 or (med * 0.6 < ratio < med * 1.6)
            dist = abs((ratio / med) - 1) if (med and a['v']) else 0
            key = (ok, suffix_score(od, split_dirs(p)), -dist)
            if best is None or key > best[0]:
                best = (key, p)
        same = os.path.basename(best[1]).upper() == os.path.basename(a['path']).upper()
        out[aid] = (best[1], 'ชื่อเดิม' if same else 'เปลี่ยน prefix', not best[0][0])
    return out


# ======================================================================
# Resolve side
# ======================================================================
def get_resolve():
    try:
        return resolve  # noqa: F821  (injected when run from Workspace > Scripts)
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


def norm(p):
    return os.path.normcase(os.path.normpath(p or ''))


def collect_pool_items(folder, out):
    for c in folder.GetClipList() or []:
        fp = c.GetClipProperty('File Path')
        if fp:
            out[norm(fp)] = c
    for sf in folder.GetSubFolderList() or []:
        collect_pool_items(sf, out)


def allocate_tracks(items, kind):
    """greedy: keep FCP lane order, bump to a new track when clips overlap."""
    tracks = []  # list of (lane, [intervals])
    lanes = sorted(set(i['lane'] for i in items if i['kind'] == kind), reverse=(kind == 'a'))
    # video: lane 0 bottom -> up ; audio: lane -1 first (closest to picture)
    order = {l: n for n, l in enumerate(lanes)}
    for it in sorted([i for i in items if i['kind'] == kind], key=lambda i: (order[i['lane']], i['rec'])):
        placed = False
        for ti, (lane, iv) in enumerate(tracks):
            if kind == 'v' and order[lane] < order[it['lane']]:
                continue  # video: never drop a clip below its FCP layer
            if all(it['rec'] >= b or it['rec'] + it['dur'] <= a for a, b in iv):
                iv.append((it['rec'], it['rec'] + it['dur']))
                it['track'] = ti + 1
                placed = True
                break
        if not placed:
            tracks.append((it['lane'], [(it['rec'], it['rec'] + it['dur'])]))
            it['track'] = len(tracks)
    return len(tracks)



# ======================================================================
# frame matching against the editor's reference export
# ======================================================================
import math, subprocess, tempfile, shutil

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def find_ffmpeg(hint=''):
    cands = []
    if hint:
        cands.append(hint)
    w = shutil.which('ffmpeg')
    if w:
        cands.append(w)
    home = os.path.expanduser('~')
    cands += [r'C:\ffmpeg\bin\ffmpeg.exe', r'C:\Program Files\ffmpeg\bin\ffmpeg.exe',
              os.path.join(home, 'scoop', 'shims', 'ffmpeg.exe'),
              r'C:\ProgramData\chocolatey\bin\ffmpeg.exe']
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


def grab_gray(ffmpeg, path, t, w, h):
    try:
        out = subprocess.run([ffmpeg, '-v', 'error', '-threads', '2', '-ss', '%.3f' % max(0.0, t), '-i', path,
                              '-an', '-sn', '-frames:v', '1',
                              '-vf', 'scale=%d:%d:flags=fast_bilinear,format=gray' % (w, h), '-f', 'rawvideo', '-'],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60,
                             creationflags=NO_WINDOW).stdout
    except Exception:
        return None
    return list(bytearray(out)) if len(out) == w * h else None


def grab_jpg(ffmpeg, path, t, out, h=220):
    try:
        subprocess.run([ffmpeg, '-v', 'error', '-y', '-ss', '%.3f' % max(0.0, t), '-i', path, '-frames:v', '1',
                        '-vf', 'scale=-2:%d' % h, '-q:v', '4', out],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, creationflags=NO_WINDOW)
    except Exception:
        return None
    return out if os.path.exists(out) else None


def apply_transform_px(px, tr, w, h):
    if not tr:
        return px
    sx, sy = tr.get('scale', (1.0, 1.0))
    pxp, pyp = tr.get('position', (0.0, 0.0))
    if sx <= 1.01 and sy <= 1.01 and not pxp and not pyp:
        return px
    ox, oy = pxp * h / 100.0, -pyp * h / 100.0  # FCP position = % of frame height
    out = [0] * (w * h)
    cx, cy = w / 2.0, h / 2.0
    for y in range(h):
        yy = int((y - cy - oy) / sy + cy)
        if 0 <= yy < h:
            row = yy * w
            for x in range(w):
                xx = int((x - cx - ox) / sx + cx)
                if 0 <= xx < w:
                    out[y * w + x] = px[row + xx]
    return out


def ncc(a, b):
    n = float(len(a))
    ma, mb = sum(a) / n, sum(b) / n
    sa = sb = sab = 0.0
    for x, y in zip(a, b):
        dx, dy = x - ma, y - mb
        sa += dx * dx
        sb += dy * dy
        sab += dx * dy
    if sa < 1e-6 or sb < 1e-6:
        return 0.0
    return sab / math.sqrt(sa * sb)


def candidates_for(path, index):
    by_name, by_num = index
    fn = os.path.basename(path.replace('\\', '/')).upper()
    c = [p for p, _ in by_name.get(fn, [])]
    m = re.match(r'^[A-Z]+(\d+)(\.[A-Z0-9]+)$', fn)
    if m:
        for p, _ in by_num.get(m.group(1) + m.group(2), []):
            if p not in c:
                c.append(p)
    return c


def match_frames(plan, assets, index, ref_video, ffmpeg, log=print, workers=None, prog=None):
    """Per asset: compare 1 frame (more only if unsure) against every candidate, all ffmpeg
    grabs run in parallel. Returns {asset: {...}} like before."""
    from concurrent.futures import ThreadPoolExecutor
    fps = float(plan.fps)
    w, h = (40, 72) if plan.height >= plan.width else (72, 40)
    workers = workers or max(4, min(12, (os.cpu_count() or 8)))
    pool = ThreadPoolExecutor(max_workers=workers)
    cache = {}

    def fetch(reqs):
        """reqs: iterable of (path, t) -> fills cache in parallel"""
        todo = [r for r in set(reqs) if r not in cache]
        for k, (r, px) in enumerate(zip(todo, pool.map(lambda r: grab_gray(ffmpeg, r[0], r[1], w, h), todo))):
            cache[r] = px
            if prog and (k % 4 == 0 or k == len(todo) - 1):
                prog(None, 'เทียบภาพรอบ %d · %d/%d เฟรม' % (rounds + 1, k + 1, len(todo)), (k + 1) / float(len(todo)))

    # shots per asset, best representative first (long, no speed, no transform)
    by_asset = {}
    for it in plan.items:
        if it['kind'] == 'v' and it['asset'] in assets and float(it['dur']) * fps >= 2:
            by_asset.setdefault(it['asset'], []).append(it)
    for lst in by_asset.values():
        lst.sort(key=lambda i: ('speed' in i['flags'], bool(i.get('transform')), -float(i['dur'])))
    cands = {}
    for aid in by_asset:
        c = candidates_for(assets[aid]['path'], index)
        od = split_dirs(assets[aid]['path'])
        c.sort(key=lambda p: -suffix_score(od, split_dirs(p)))
        if c:
            cands[aid] = c

    def samples_for(aid, k):
        """k-th sample: cycle through shots, then through offsets 50% / 25% / 75%"""
        shots = by_asset[aid]
        it = shots[k % len(shots)]
        o = [0.5, 0.25, 0.75][(k // len(shots)) % 3]
        d, rec, src = float(it['dur']), float(it['rec']), float(it['src'])
        rt = math.floor((rec + d * o) * fps) / fps + 0.5 / fps
        st = math.floor((src + d * o) * fps) / fps + 0.5 / fps
        return rt, st, it

    scores = dict((aid, {}) for aid in cands)
    samples = dict((aid, []) for aid in cands)
    pending = list(cands)
    rounds = 0
    while pending and rounds < 3:
        reqs, plan_s = [], []
        for aid in pending:
            rt, st, it = samples_for(aid, rounds)
            reqs.append((ref_video, rt))
            reqs += [(p, st) for p in cands[aid]]
            plan_s.append((aid, rt, st, it))
        log('  เทียบภาพรอบ %d — %d ไฟล์, %d เฟรม (%d threads)' % (rounds + 1, len(pending), len(set(reqs)), workers))
        fetch(reqs)
        nxt = []
        for aid, rt, st, it in plan_s:
            rf = cache.get((ref_video, rt))
            if rf is None:
                continue
            samples[aid].append((rt, st, it.get('transform')))
            for p in cands[aid]:
                cf = cache.get((p, st))
                if cf is not None:
                    scores[aid].setdefault(p, []).append(ncc(rf, apply_transform_px(cf, it.get('transform'), w, h)))
            ranked = sorted((sum(v) / len(v) for v in scores[aid].values()), reverse=True)
            if not ranked:
                continue
            sure = ranked[0] >= 0.8 and (len(ranked) == 1 or ranked[0] - ranked[1] >= 0.3)
            if not sure:
                nxt.append(aid)
        pending = nxt
        rounds += 1
    pool.shutdown(wait=False)
    out = {}
    for aid in cands:
        means = sorted(((p, sum(v) / len(v)) for p, v in scores[aid].items() if v), key=lambda x: -x[1])
        if not means:
            continue
        best, bs = means[0]
        second = means[1][1] if len(means) > 1 else -1.0
        out[aid] = {'ranked': means, 'best': best, 'score': bs,
                    'confident': (bs >= 0.6 and bs - second >= 0.2) or (bs >= 0.35 and bs - second >= 0.35),
                    'samples': samples[aid], 'recs': [i['rec'] for i in by_asset[aid]]}
    return out


# ======================================================================
# import job (phase 1: plan/relink/match  ->  optional picker  ->  phase 2: build)
# ======================================================================
class Job(object):
    pass


def prepare(xml_path, footage_roots, ref_video, ffmpeg, log=print, prog=None):
    prog = prog or (lambda *a: None)
    job = Job()
    job.t0 = time.time()
    job.xml_path = xml_path
    job.plan = build_plan(xml_path)
    plan = job.plan
    plan.items = [i for i in plan.items if i['kind'] == 'v']  # colour only: picture
    log('โปรเจกต์ "%s" — %d ช็อตภาพ, %s fps, %dx%d' % (plan.name, len(plan.items), float(plan.fps), plan.width, plan.height))
    root = ET.parse(xml_path).getroot()
    used = set(i['asset'] for i in plan.items)
    job.assets = {}
    for a in root.find('resources').findall('asset'):
        if a.get('id') in used:
            mr = a.find('media-rep')
            src = mr.get('src') if mr is not None else a.get('src')
            path = unquote(src[len('file://'):]) if src and src.startswith('file://') else (src or '')
            if re.match(r'^/[A-Za-z]:/', path):
                path = path[1:]
            job.assets[a.get('id')] = {'name': a.get('name'), 'path': path, 'v': a.get('hasVideo') == '1',
                                       'dur': T(a.get('duration'))}
    prog(0.02, 'อ่าน FCPXML แล้ว · สแกนโฟลเดอร์ฟุต…')
    job.index = scan_footage(footage_roots, log)
    prog(0.12, 'สแกนฟุตเสร็จ')
    job.links = relink_assets(job.assets, job.index)
    job.match = {}
    job.asks = []
    if ref_video and ffmpeg:
        log('เทียบภาพกับ %s …' % os.path.basename(ref_video))
        job.match = match_frames(plan, job.assets, job.index, ref_video, ffmpeg, log,
                                 prog=lambda _f, t, sub: prog(0.12 + 0.48 * min(1.0, sub), t))
        for aid, m in job.match.items():
            if m['confident']:
                job.links[aid] = (m['best'], 'ภาพตรง %.2f' % m['score'], False)
            else:
                job.asks.append(aid)
        log('ภาพตรงชัวร์ %d ไฟล์, ต้องเลือกเอง %d ไฟล์' % (len(job.match) - len(job.asks), len(job.asks)))
    elif ref_video and not ffmpeg:
        log('⚠ หา ffmpeg ไม่เจอ — ข้ามการเทียบภาพ (ใช้การเดาจากชื่อ/ขนาดไฟล์แทน)')
    job.thumbs = tempfile.mkdtemp(prefix='conform_')
    job.ref_fps = probe_fps(ffmpeg, ref_video)
    if job.ref_fps:
        log('FCP %s fps · export %s fps%s' % (fps_str(plan.fps), fps_str(job.ref_fps),
                                             '' if abs(job.ref_fps - float(plan.fps)) <= 0.01 else '  ⚠ ไม่ตรงกัน'))
    job.ref_video, job.ffmpeg = ref_video, ffmpeg
    job.active = time.time() - job.t0   # time spent working (picker time is not counted)
    prog(0.6, 'เทียบภาพเสร็จ' if job.match else 'เตรียมข้อมูลเสร็จ')
    return job


def build(resolve_app, job, apply_transform=True, log=print, fill_ref=True, prog=None):
    prog = prog or (lambda *a: None)
    tb = time.time()
    plan, links, assets = job.plan, job.links, job.assets
    missing = sorted(set(os.path.basename(assets[a]['path']) for a, (p, _, _) in links.items() if not p or p == '__REF__'))
    log('ลิงก์ได้ %d/%d ไฟล์' % (len(assets) - len(missing), len(assets)))
    pm = resolve_app.GetProjectManager()
    proj = pm.GetCurrentProject()
    mp = proj.GetMediaPool()
    root_folder = mp.GetRootFolder()
    existing = {}
    collect_pool_items(root_folder, existing)
    bin_name = 'conform_' + plan.name
    target = None
    for sf in root_folder.GetSubFolderList() or []:
        if sf.GetName() == bin_name:
            target = sf
    if target is None:
        target = mp.AddSubFolder(root_folder, bin_name)
    mp.SetCurrentFolder(target)
    need = sorted(set(p for a, (p, _, _) in links.items() if p and p != '__REF__' and norm(p) not in existing))
    if need:
        log('import %d ไฟล์เข้า Media Pool…' % len(need))
        for i in range(0, len(need), 40):
            prog(0.6 + 0.08 * i / max(1, len(need)), 'import ฟุตเข้า Media Pool %d/%d' % (min(i + 40, len(need)), len(need)))
            mp.ImportMedia(need[i:i + 40])
        existing = {}
        collect_pool_items(root_folder, existing)

    tl_name = base_name = plan.name + '_conform'
    names = [proj.GetTimelineByIndex(i + 1).GetName() for i in range(int(proj.GetTimelineCount()))]
    n = 2
    while tl_name in names:
        tl_name = '%s_%d' % (base_name, n)
        n += 1
    want = fps_str(plan.fps)
    if job.ref_fps and abs(job.ref_fps - float(plan.fps)) > 0.01:
        log('⚠ FCP %s fps แต่ไฟล์ export %.3f fps — ใช้ค่าจาก FCP' % (want, job.ref_fps))
    tl = make_timeline(proj, mp, tl_name, plan, log)
    if tl is None:
        log('✗ สร้าง timeline %s fps ไม่ได้ — สร้าง timeline เปล่าเอง (New Timeline → เอาติ๊ก Use Project Settings ออก '
            '→ Format → %s fps) เปิดค้างไว้ แล้วกด Import อีกครั้ง สคริปต์จะวางลง timeline นั้น' % (want, want))
        raise RuntimeError('timeline frame rate ไม่ตรง (%s fps)' % want)
    try:
        tl_h = int(tl.GetSetting('timelineResolutionHeight'))
    except Exception:
        tl_h = 0
    start_frame = int(tl.GetStartFrame())

    REF = '__REF__'
    fps = plan.fps
    items = list(plan.items)
    nv = allocate_tracks(items, 'v')
    while tl.GetTrackCount('video') < nv:
        tl.AddTrack('video')
    unsure = set(job.asks)
    placed = failed = 0
    marks = []
    H = tl_h or plan.height   # Pan/Tilt are pixels of the Resolve timeline
    ref_mpi = None
    if job.ref_video:
        if norm(job.ref_video) not in existing:
            mp.ImportMedia([job.ref_video])
            collect_pool_items(root_folder, existing)
        ref_mpi = existing.get(norm(job.ref_video))
        if ref_mpi is None:
            log('⚠ import ไฟล์ export ของ editor ไม่ได้ — ข้ามการเติมช่องว่าง')
    sem = {'excl': True, 'checked': False}  # endFrame semantics, calibrated on first clip
    covered = []

    def place(mpi, src_f, rec_f, dur_f, track, src_len=None):
        """append source frames [src_f, src_f+src_len) at rec_f (timeline frames, length dur_f)"""
        if src_len is None:
            src_len = dur_f
        info = {'mediaPoolItem': mpi, 'startFrame': max(0, src_f),
                'endFrame': max(0, src_f) + src_len - (0 if sem['excl'] else 1),
                'trackIndex': track, 'recordFrame': start_frame + rec_f, 'mediaType': 1}
        res = mp.AppendToTimeline([info])
        if not res:
            return None
        ti = res[0]
        if not sem['checked'] and src_len == dur_f:
            sem['checked'] = True
            try:
                got = int(ti.GetDuration())
            except Exception:
                got = dur_f
            if got == dur_f + 1:  # Resolve treats endFrame as inclusive -> redo this clip
                tl.DeleteClips([ti])
                sem['excl'] = False
                return place(mpi, src_f, rec_f, dur_f, track, src_len)
        covered.append((rec_f, rec_f + dur_f))
        return ti

    # calibrate endFrame semantics once with the editor export (same rate as the timeline),
    # so mixed-rate footage (e.g. 25p in a 23.976 timeline) is never used for the test
    if ref_mpi is not None and not sem['checked']:
        try:
            res = mp.AppendToTimeline([{'mediaPoolItem': ref_mpi, 'startFrame': 0, 'endFrame': 10,
                                        'trackIndex': 1, 'recordFrame': start_frame, 'mediaType': 1}])
            if res:
                got = int(res[0].GetDuration())
                tl.DeleteClips([res[0]])
                sem['excl'] = (got == 10)
                sem['checked'] = True
        except Exception:
            pass

    # which units does AppendToTimeline use for a clip whose rate differs from the timeline?
    # test with 100 frames of a mixed-rate clip: ~100 timeline frames long -> timeline units,
    # ~100*tl/clip frames long -> the clip's own frames
    sem['units'] = 'timeline'
    test = None
    for it0 in items:
        p0 = links.get(it0['asset'], (None,))[0]
        m0 = existing.get(norm(p0)) if p0 and p0 != REF else None
        if m0 is not None and abs(float(clip_fps(m0, fps)) - float(fps)) > 0.01:
            test = m0
            break
    if test is not None:
        try:
            res = mp.AppendToTimeline([{'mediaPoolItem': test, 'startFrame': 0,
                                        'endFrame': 100 - (0 if sem['excl'] else 1),
                                        'trackIndex': 1, 'recordFrame': start_frame, 'mediaType': 1}])
            if res:
                got = int(res[0].GetDuration())
                tl.DeleteClips([res[0]])
                as_clip = 100 * float(fps) / float(clip_fps(test, fps))
                sem['units'] = 'clip' if abs(got - as_clip) < abs(got - 100) else 'timeline'
                log('ฟุต %s fps ใน timeline %s fps — นับเฟรมแบบ %s (ทดสอบได้ %d เฟรม)' % (
                    fps_str(clip_fps(test, fps)), fps_str(fps),
                    'ของคลิป' if sem['units'] == 'clip' else 'ของ timeline', got))
        except Exception as e:
            log('  ทดสอบ frame rate ไม่ได้: %s — ใช้หน่วยของ timeline' % e)

    diag = {'n': 0}

    def src_sec(ti, mpi, cf):
        """source in-point of a placed clip, seconds from the start of the file (None if API can't tell)"""
        v = None
        try:
            v = float(ti.GetSourceStartTime())
        except Exception:
            try:
                v = float(ti.GetSourceStartFrame()) / float(clip_fps(mpi, fps))
            except Exception:
                return None
        try:  # some versions report source timecode -> make it relative to the file start
            tc = mpi.GetClipProperty('Start TC') or ''
            hh, mm, ss, ff = [int(x) for x in re.split('[:;]', tc)]
            r = float(clip_fps(mpi, fps))
            t0 = hh * 3600 + mm * 60 + ss + ff / max(1.0, round(r))
            if t0 > 1 and v >= t0 - 1:
                v -= t0
        except Exception:
            pass
        return v

    def place_checked(mpi, s0, a0, r1, d1, track, n_src, cf):
        """place, read back where Resolve really put the source in-point, and correct up to 2 times"""
        tries = []
        a = a0
        mdl = diag.get('model')
        if mdl and mdl[2] == round(float(cf), 3):   # learned got = slope * frame + b for this frame rate
            a = max(0, int(round((float(s0) - mdl[1]) / mdl[0])))
        for attempt in range(3):
            ti = place(mpi, a, r1, d1, track, n_src)
            if ti is None:
                return None
            got = src_sec(ti, mpi, cf)
            if diag['n'] < 4:
                diag['n'] += 1
                try:
                    lo = ti.GetLeftOffset()
                except Exception:
                    lo = '?'
                log('  [เช็ค] %s ต้องการ %.3fs (เฟรม %d) · Resolve ได้ %s · LeftOffset %s · FPS %s · StartTC %s' % (
                    os.path.basename(mpi.GetClipProperty('File Path') or ''), float(s0), a,
                    '?' if got is None else '%.3fs' % got, lo, mpi.GetClipProperty('FPS'), mpi.GetClipProperty('Start TC')))
            if got is None:
                return ti
            err = got - float(s0)
            tries.append((a, got))
            if abs(err) < 1.0 / float(cf):
                if len(tries) >= 2 and tries[-1][0] != tries[-2][0]:
                    sl = (tries[-1][1] - tries[-2][1]) / (tries[-1][0] - tries[-2][0])
                    diag['model'] = (sl, got - sl * a, round(float(cf), 3))
                    log('  ปรับการนับเฟรมอัตโนมัติ: 1 เฟรม = %.5fs, offset %.2fs' % (sl, got - sl * a))
                return ti
            if len(tries) >= 2 and tries[-1][0] != tries[-2][0]:
                slope = (tries[-1][1] - tries[-2][1]) / (tries[-1][0] - tries[-2][0])
            else:
                slope = 1.0 / float(cf)
            if attempt == 2 or slope == 0:
                log('  ⚠ %s ตำแหน่งในไฟล์คลาด %.2fs แก้ไม่ได้' % (os.path.basename(mpi.GetClipProperty('File Path') or ''), err))
                return ti
            tl.DeleteClips([ti])
            if covered and covered[-1] == (r1, r1 + d1):
                covered.pop()
            a = max(0, int(round(a - err / slope)))
        return ti

    def frames(it):
        a = int(round(it['rec'] * fps))
        b = int(round((it['rec'] + it['dur']) * fps))
        return a, b - a

    cuts = set()
    for it0 in items:
        r0, d0 = frames(it0)
        if d0 > 0:
            cuts.add(r0)
            cuts.add(r0 + d0)

    def split_cuts(r0, d0):
        """split [r0, r0+d0) at every edit point of the timeline -> one clip per shot"""
        pts = sorted(c for c in cuts if r0 < c < r0 + d0)
        out, cur = [], r0
        for c in pts + [r0 + d0]:
            if c > cur:
                out.append((cur, c - cur))
            cur = c
        return out

    ref_fill = []  # (rec_f, dur_f, track, why, prio)
    vis = []       # (segment_start, prio, TimelineItem) -> afterwards only the top one per segment stays enabled

    def apply_tr(ti, tr):
        if not (apply_transform and tr):
            return
        if 'scale' in tr:
            ti.SetProperty('ZoomX', tr['scale'][0])
            ti.SetProperty('ZoomY', tr['scale'][1])
        if 'position' in tr:
            ti.SetProperty('Pan', tr['position'][0] * H / 100.0)
            ti.SetProperty('Tilt', tr['position'][1] * H / 100.0)
        if 'rotation' in tr:
            ti.SetProperty('RotationAngle', tr['rotation'])

    for n_it, it in enumerate(sorted(items, key=lambda i: i['rec'])):
        prog(0.68 + 0.22 * n_it / max(1, len(items)), 'วางช็อต %d/%d' % (n_it + 1, len(items)))
        rec_f, dur_f = frames(it)
        if dur_f <= 0:
            continue
        prio = (it['lane'], it['track'])
        path, how, _ = links.get(it['asset'], (None, '', False))
        if path == REF or not path:
            ref_fill.append((rec_f, dur_f, it['track'], 'ไม่มีฟุต: %s' % it['label'], prio))
            continue
        mpi = existing.get(norm(path))
        if mpi is None:
            failed += 1
            ref_fill.append((rec_f, dur_f, it['track'], 'import ไม่ได้: %s' % os.path.basename(path), prio))
            continue
        cf = clip_fps(mpi, fps) if sem.get('units') == 'clip' else fps
        ok = 0
        for r1, d1 in split_cuts(rec_f, dur_f):   # one clip per shot segment
            s0 = it['src'] + F(r1 - rec_f) / fps          # seconds into the source
            a0 = int(round(s0 * cf))
            a1 = int(round((s0 + F(d1) / fps) * cf))      # source frames in the clip's own rate
            ti = place_checked(mpi, s0, a0, r1, d1, it['track'], max(1, a1 - a0), cf)
            if ti is None:
                continue
            ok += 1
            vis.append((r1, prio, ti))
            apply_tr(ti, it.get('transform'))
            if it.get('transform') and it['transform'].get('animated'):
                ti.SetClipColor('Yellow')
            if 'speed' in it['flags']:
                ti.SetClipColor('Orange')
            if it['asset'] in unsure and how != 'เลือกเอง':
                ti.SetClipColor('Pink')
        if not ok:
            failed += 1
            log('  ✗ วางไม่ได้: %s ที่ %s' % (os.path.basename(path), tc_str(it['rec'], fps)))
            ref_fill.append((rec_f, dur_f, it['track'], 'วางไม่ได้: %s' % os.path.basename(path), prio))
            continue
        placed += 1
        if 'speed' in it['flags']:
            marks.append((rec_f, 'Orange', 'SPEED', 'FCP มี speed/retime — วางไว้ที่ 100%'))
        if it['asset'] in unsure and how != 'เลือกเอง':
            marks.append((rec_f, 'Pink', 'CHECK', 'ภาพไม่ตรงกับ export ของ editor — เช็คไฟล์/ตำแหน่ง'))

    # ---- fill from the editor's export (log, no grade)
    ref_count = 0
    if ref_mpi is not None:
        if fill_ref:
            todo = list(ref_fill)
            total = int(round(plan.duration * fps)) if plan.duration else max([y for x, y in covered] + [0])
            cur = 0
            for x, y in sorted(covered + [(r0, r0 + d0) for r0, d0, t0, w0, p0 in todo]):
                if x > cur:
                    todo.append((cur, x - cur, 1, 'ช่องว่างใน timeline', (-999, 1)))
                cur = max(cur, y)
            if cur < total:
                todo.append((cur, total - cur, 1, 'ช่องว่างท้าย timeline', (-999, 1)))
        else:  # only shots the user sent to the editor export in the picker
            todo = []
            for it in items:
                if links.get(it['asset'], (None,))[0] == REF:
                    r0, d0 = frames(it)
                    if d0 > 0:
                        todo.append((r0, d0, it['track'], 'เลือกใช้ export: %s' % it['label'], (it['lane'], it['track'])))
        todo = [(r1, d1, track, why, pr) for r0, d0, track, why, pr in todo for r1, d1 in split_cuts(r0, d0)]
        prog(0.9, 'เติมจาก export ของ editor…')
        for rec_f, dur_f, track, why, pr in sorted(todo):
            ti = place(ref_mpi, rec_f, rec_f, dur_f, track)
            if ti is None:  # track busy -> put it on a fresh top track
                tl.AddTrack('video')
                ti = place(ref_mpi, rec_f, rec_f, dur_f, int(tl.GetTrackCount('video')))
            if ti is not None:
                ti.SetClipColor('Purple')
                ref_count += 1
                vis.append((rec_f, pr, ti))
                marks.append((rec_f, 'Purple', 'EDITOR', why))
            else:
                log('  ✗ เติมจาก export ไม่ได้ที่ %s' % tc_str(F(rec_f) / fps, fps))
        if ref_count:
            log('เติมจาก export ของ editor %d ช่วง (สีม่วง)' % ref_count)
    # ---- one visible line: per segment keep only the top clip enabled, disable the rest
    seg_best = {}
    for r1, pr, ti in vis:
        if r1 not in seg_best or pr > seg_best[r1][0]:
            seg_best[r1] = (pr, ti)
    hidden = 0
    for r1, pr, ti in vis:
        if seg_best[r1][1] is not ti:
            try:
                ti.SetClipEnabled(False)
                hidden += 1
            except Exception:
                pass
    if hidden:
        log('ปิด (disable) %d ชิ้นที่ถูกบังอยู่ — เหลือภาพที่เห็นเส้นเดียวตาม export ของ editor' % hidden)
    if ref_mpi is not None:
        # full editor export on the top track, disabled — for A/B checking
        total = int(round(plan.duration * fps)) if plan.duration else max([y for x, y in covered] + [0])
        tl.AddTrack('video')
        top = int(tl.GetTrackCount('video'))
        try:
            tl.SetTrackName('video', top, 'EDITOR REF')
        except Exception:
            pass
        nref = 0
        prog(0.95, 'วาง EDITOR REF + เสียง…')
        for r1, d1 in split_cuts(0, total):
            ti = place(ref_mpi, r1, r1, d1, top)
            if ti is None:
                continue
            nref += 1
            try:
                ti.SetClipEnabled(False)
            except Exception:
                pass
            ti.SetClipColor('Purple')
        if nref:
            log('วาง export ของ editor ไว้บนสุด (V%d) ตัดแยก %d ช็อต, ปิดไว้ — กด D เพื่อเปิดเทียบ' % (top, nref))
        # editor mix: the export's audio as ONE clip on a single audio track (A1)
        try:
            while int(tl.GetTrackCount('audio')) > 1:
                tl.DeleteTrack('audio', int(tl.GetTrackCount('audio')))
            if int(tl.GetTrackCount('audio')) < 1:
                tl.AddTrack('audio', 'stereo')
            ainfo = {'mediaPoolItem': ref_mpi, 'startFrame': 0,
                     'endFrame': total - (0 if sem['excl'] else 1),
                     'trackIndex': 1, 'recordFrame': start_frame, 'mediaType': 2}
            if mp.AppendToTimeline([ainfo]):
                try:
                    tl.SetTrackName('audio', 1, 'EDITOR MIX')
                except Exception:
                    pass
                log('วางเสียงจาก export ของ editor เป็นก้อนเดียวบน A1')
            else:
                log('⚠ วางเสียงจาก export ไม่ได้ (ไฟล์ export อาจไม่มีเสียง)')
        except Exception as e:
            log('⚠ วางเสียงจาก export ไม่ได้: %s' % e)

    for r, col, name, note in sorted(set(marks)):
        try:
            tl.AddMarker(int(r), col, name, note, 1)
        except Exception:
            pass

    lines = ['conform. %s — %s' % (VERSION, time.strftime('%Y-%m-%d %H:%M')),
             'FCPXML: %s' % job.xml_path, 'Reference: %s' % (job.ref_video or '-'), 'Timeline: %s' % tl_name,
             'วางได้ %d ช็อต, ล้มเหลว %d, เติมจาก export %d ช่วง' % (placed, failed, ref_count),
             'ใช้เวลา %s (ไม่นับตอนเลือกฟุต)' % fmt_dur(job.active + time.time() - tb), '',
             '== ไฟล์ที่หาไม่เจอ (%d) ==' % len(missing)] + ['  ' + m for m in missing]
    lines.append('== ต้องทำเองใน Resolve ==')
    lines += ['  ' + x for x in job.plan.notes if not x.startswith('generator') or 'Adjustment' not in x]
    lines.append('== การจับคู่ไฟล์ ==')
    for aid, (p, how, s) in sorted(links.items(), key=lambda x: assets[x[0]]['name'] or ''):
        lines.append('  %-24s -> %s  [%s]' % (assets[aid]['name'], p or '-', how))
    report = os.path.splitext(job.xml_path)[0] + '_conform_report.txt'
    try:
        with open(report, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
    except Exception:
        report = None
    took = job.active + time.time() - tb
    prog(1.0, 'เสร็จ ✓ ใช้เวลา %s' % fmt_dur(took))
    log('ใช้เวลา import %s (ไม่นับตอนเลือกฟุต)' % fmt_dur(took))
    log('เสร็จ ✓ วาง %d ช็อต · หาไม่เจอ %d ไฟล์ · speed %d จุด (สีส้ม) · เช็ค %d ไฟล์ (สีชมพู)' % (
        placed, len(missing), len([m for m in marks if m[2] == 'SPEED']), len(unsure)))
    if report:
        log('รายงาน: ' + report)
    shutil.rmtree(job.thumbs, ignore_errors=True)
    return lines


# kept for command-line / older callers
def run_import(resolve_app, xml_path, footage_roots, apply_transform=True, log=print, ref_video=None, ffmpeg=None):
    job = prepare(xml_path, footage_roots, ref_video, ffmpeg, log)
    return build(resolve_app, job, apply_transform, log)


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


def resolve_xml_path(p):
    p = p.strip().strip('"')
    if os.path.isdir(p):
        cand = os.path.join(p, 'Info.fcpxml')
        if os.path.exists(cand):
            return cand
    return p


VIDEO_EXT = ('.mp4', '.mov', '.mxf')


def _rate(obj):
    try:
        return float(obj.GetSetting('timelineFrameRate'))
    except Exception:
        return None


def _timeline_empty(tl):
    try:
        for kind in ('video', 'audio'):
            for i in range(1, int(tl.GetTrackCount(kind)) + 1):
                if tl.GetItemListInTrack(kind, i):
                    return False
        return True
    except Exception:
        return False


def make_timeline(proj, mp, name, plan, log):
    """Empty timeline at the FCP frame rate. Resolve's API can't change a timeline's rate after creation, so:
    1) reuse the open timeline if it is empty and already at the right rate (made by hand)
    2) if the project rate matches (or project is empty -> set it) -> CreateEmptyTimeline
    3) otherwise import a tiny generated FCPXML at that rate (Resolve builds the timeline with custom settings)"""
    fps = float(plan.fps)
    ok = lambda t: t is not None and _rate(t) is not None and abs(_rate(t) - fps) <= 0.01
    cur = proj.GetCurrentTimeline()
    if cur is not None and ok(cur) and _timeline_empty(cur):
        log('ใช้ timeline ที่เปิดอยู่ "%s" (%s fps, ว่าง)' % (cur.GetName(), fps_str(fps)))
        return cur
    try:
        if int(proj.GetTimelineCount()) == 0 and abs((_rate(proj) or 0) - fps) > 0.01:
            proj.SetSetting('timelineFrameRate', fps_str(fps))
    except Exception:
        pass
    if abs((_rate(proj) or 0) - fps) <= 0.01:
        tl = mp.CreateEmptyTimeline(name)
        if ok(tl):
            proj.SetCurrentTimeline(tl)
            log('timeline %s fps ตรงกับ project' % fps_str(fps))
            return tl
        if tl:
            mp.DeleteTimelines([tl])
    # --- import an empty FCPXML at the right rate
    try:
        w = int(proj.GetSetting('timelineResolutionWidth') or plan.width)
        h = int(proj.GetSetting('timelineResolutionHeight') or plan.height)
    except Exception:
        w, h = plan.width, plan.height
    fd = 1 / plan.fps
    fdur = '%d/%ds' % (fd.numerator, fd.denominator)
    t1h = fd * int(round(float(plan.fps))) * 3600          # 01:00:00:00 on a frame boundary
    tcs = '%d/%ds' % (t1h.numerator, t1h.denominator)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.9"><resources>'
           '<format id="r1" frameDuration="%s" width="%d" height="%d"/></resources>'
           '<library><event name="conform"><project name="%s"><sequence format="r1" duration="%s" tcStart="%s" tcFormat="NDF">'
           '<spine><gap name="Gap" offset="%s" start="%s" duration="%s"/></spine></sequence></project></event></library></fcpxml>'
           % (fdur, w, h, name.replace('&', '&amp;').replace('<', '').replace('"', ''), fdur, tcs, tcs, tcs, fdur))
    path = os.path.join(tempfile.gettempdir(), 'conform_empty_%s.fcpxml' % fps_str(fps).replace('.', '_'))
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(xml)
        tl = mp.ImportTimelineFromFile(path, {'timelineName': name, 'importSourceClips': False})
    except Exception as e:
        log('  import timeline เปล่าไม่ได้: %s' % e)
        tl = None
    if ok(tl):
        proj.SetCurrentTimeline(tl)
        try:  # drop anything the importer may have placed
            for i in range(1, int(tl.GetTrackCount('video')) + 1):
                items = tl.GetItemListInTrack('video', i)
                if items:
                    tl.DeleteClips(items)
        except Exception:
            pass
        log('สร้าง timeline %s fps แล้ว (project เป็น %s fps)' % (fps_str(fps), fps_str(_rate(proj) or 0)))
        return tl
    if tl:
        log('  timeline ที่ import ได้ %s fps — ไม่ตรง' % _rate(tl))
        mp.DeleteTimelines([tl])
    return None


def fps_str(f):
    f = float(f)
    for v, sv in ((23.976, '23.976'), (29.97, '29.97'), (47.952, '47.952'), (59.94, '59.94'), (119.88, '119.88')):
        if abs(f - v) < 0.005:
            return sv
    return ('%d' % round(f)) if abs(f - round(f)) < 0.005 else ('%.3f' % f)


def clip_fps(mpi, default):
    try:
        v = float(mpi.GetClipProperty('FPS'))
        if v > 1:
            return F(v).limit_denominator(1001)
    except Exception:
        pass
    return default


def probe_fps(ffmpeg, path):
    """frame rate of a video file via ffmpeg -i (None if unknown)"""
    if not ffmpeg or not path:
        return None
    try:
        err = subprocess.run([ffmpeg, '-hide_banner', '-i', path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             timeout=30, creationflags=NO_WINDOW).stderr.decode('utf-8', 'ignore')
        m = re.search(r'Video:.*?([\d.]+) fps', err)
        return float(m.group(1)) if m else None
    except Exception:
        return None


def fmt_dur(sec):
    sec = int(round(sec))
    return '%d:%02d นาที' % (sec // 60, sec % 60) if sec >= 60 else '%d วินาที' % sec


def bar_text(frac, width=34):
    frac = max(0.0, min(1.0, frac))
    n = int(round(frac * width))
    return '█' * n + '░' * (width - n) + '  %3d%%' % int(frac * 100)


def guess_reference(xml_path):
    """EP.2/EP.2.fcpxmld/Info.fcpxml -> EP.2/EP.2.mp4 (same name next to the bundle).
    Falls back to the only video file in that folder. '' if nothing found."""
    d = os.path.dirname(xml_path)
    if d.lower().endswith('.fcpxmld'):
        base = os.path.splitext(os.path.basename(d))[0]
        parent = os.path.dirname(d)
    else:
        base = os.path.splitext(os.path.basename(xml_path))[0]
        parent = d
    for folder in (parent, d):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        vids = [n for n in names if n.lower().endswith(VIDEO_EXT) and not n.startswith('._')]
        for n in vids:  # exact name (case / trailing-space tolerant)
            if os.path.splitext(n)[0].strip().lower() == base.strip().lower():
                return os.path.join(folder, n)
        if folder == parent and len(vids) == 1:
            return os.path.join(folder, vids[0])
    return ''


def main():
    r = get_resolve()
    if r is None:
        print('ต้องรันจากใน DaVinci Resolve (Workspace > Scripts)')
        return
    fu = r.Fusion()
    ui = fu.UIManager
    disp = bmd.UIDispatcher(ui)  # noqa: F821
    st = load_settings()
    state = {'job': None, 'ask_i': 0, 'pick': None, 'ref_for': None}

    win = disp.AddWindow({'ID': 'conformWin', 'WindowTitle': 'conform. — FCPXML → Resolve', 'Geometry': [200, 100, 780, 720]},
        ui.VGroup({'Spacing': 6}, [
            ui.Label({'Text': '<b>conform.</b>  FCPXML → Resolve · flatten multicam · relink · เทียบภาพกับ export', 'Weight': 0}),
            ui.Label({'Text': 'FCPXML / .fcpxmld', 'Weight': 0}),
            ui.HGroup({'Weight': 0}, [ui.LineEdit({'MinimumSize': [200, BTN_H], 'ID': 'xml', 'Text': st.get('xml', '')}),
                                      ui.Button({'ID': 'bxml', 'Text': 'เลือก…', 'Weight': 0, 'MinimumSize': [96, BTN_H]})]),
            ui.Label({'Text': 'ไฟล์ export จาก editor (no grade) — หาให้เองจากที่อยู่ของ FCPXML', 'Weight': 0}),
            ui.HGroup({'Weight': 0}, [ui.LineEdit({'MinimumSize': [200, BTN_H], 'ID': 'ref', 'Text': st.get('ref', '')}),
                                      ui.Button({'ID': 'bref', 'Text': 'เลือก…', 'Weight': 0, 'MinimumSize': [96, BTN_H]})]),
            ui.Label({'Text': 'โฟลเดอร์ฟุต (หลายที่คั่นด้วย ; )', 'Weight': 0}),
            ui.HGroup({'Weight': 0}, [ui.LineEdit({'MinimumSize': [200, BTN_H], 'ID': 'root', 'Text': st.get('root', '')}),
                                      ui.Button({'ID': 'broot', 'Text': 'เลือก…', 'Weight': 0, 'MinimumSize': [96, BTN_H]})]),
            ui.Label({'Text': 'ffmpeg.exe (เว้นว่าง = หาเอง)', 'Weight': 0}),
            ui.HGroup({'Weight': 0}, [ui.LineEdit({'MinimumSize': [200, BTN_H], 'ID': 'ff', 'Text': st.get('ff', '')}),
                                      ui.Button({'ID': 'bff', 'Text': 'เลือก…', 'Weight': 0, 'MinimumSize': [96, BTN_H]})]),
            ui.CheckBox({'MinimumSize': [0, CHK_H], 'ID': 'tr', 'Text': 'ใส่ scale / position / rotation จาก FCP', 'Checked': st.get('tr', True), 'Weight': 0}),
            ui.CheckBox({'MinimumSize': [0, CHK_H], 'ID': 'fill', 'Text': 'ไม่มีฟุต / ช่องว่าง → ตัดจาก export ของ editor มาใส่ (สีม่วง)', 'Checked': st.get('fill', True), 'Weight': 0}),
            ui.Button({'ID': 'go', 'Text': 'Import เป็น timeline ใหม่', 'Weight': 0, 'MinimumSize': [0, BTN_H + 8]}),
            ui.Label({'ID': 'bar', 'Text': '', 'Weight': 0, 'MinimumSize': [0, 22]}),
            ui.Label({'ID': 'stage', 'Text': 'พร้อม', 'Weight': 0, 'MinimumSize': [0, 24]}),
            ui.TextEdit({'ID': 'log', 'ReadOnly': True}),
            ui.Label({'Text': 'ColorSpeck · by LAB. x SUNN. · v' + VERSION, 'Weight': 0, 'Alignment': {'AlignRight': True}}),
        ]))
    itm = win.GetItems()

    def pump():
        try:
            bmd.wait(0.001)  # noqa: F821 — lets Resolve repaint the window during long steps
        except Exception:
            pass

    def log(msg):
        itm['log'].Append(msg)
        print(msg)
        pump()

    pstate = {'f': 0.0, 't0': None}

    def prog(frac, text=''):
        if frac is not None:
            pstate['f'] = frac
        el = (time.time() - pstate['t0']) if pstate['t0'] else 0
        itm['bar'].Text = bar_text(pstate['f'])
        itm['stage'].Text = '%s   ·   %s' % (text, fmt_dur(el)) if text else fmt_dur(el)
        pump()

    def browse_file(key, flt):
        p = fu.RequestFile(os.path.dirname(itm[key].Text) or '', '', {'FReqS_Filter': flt})
        if p:
            itm[key].Text = p
        return p

    def on_bxml(ev):
        p = browse_file('xml', 'FCPXML (*.fcpxml)|*.fcpxml')
        if p:
            on_xml_changed(None)

    def on_bref(ev):
        if browse_file('ref', 'Video (*.mp4;*.mov)|*.mp4;*.mov'):
            state['ref_for'] = resolve_xml_path(itm['xml'].Text)  # manual pick for this xml

    def on_bff(ev):
        browse_file('ff', 'ffmpeg (ffmpeg.exe)|ffmpeg.exe')

    def on_broot(ev):
        p = fu.RequestDir(itm['root'].Text or '')
        if p:
            itm['root'].Text = p.rstrip('\\/')

    def on_xml_changed(ev):
        x = resolve_xml_path(itm['xml'].Text)
        if not os.path.exists(x):
            return
        g = guess_reference(x)
        itm['ref'].Text = g
        if not g:
            log('⚠ ไม่เจอไฟล์ export ของ editor ข้าง %s — กด "เลือก…" เพื่อชี้เอง' % os.path.dirname(x))

    # ---------- picker ----------
    def finish():
        job = state['job']
        try:
            pstate['t0'] = time.time() - job.active  # resume clock without the picker time
            build(r, job, bool(itm['tr'].Checked), log, bool(itm['fill'].Checked), prog)
        except Exception as e:
            import traceback
            log('✗ error: %s' % e)
            log(traceback.format_exc())
        itm['go'].Enabled = True

    def show_pick():
        job = state['job']
        i = state['ask_i']
        if i >= len(job.asks):
            if state['pick'] is not None:
                state['pick'].Hide()
                state['pick'] = None
            finish()
            return
        aid = job.asks[i]
        m = job.match[aid]
        itm['stage'].Text = 'รอเลือกฟุต %d/%d — ไม่นับเวลา' % (i + 1, len(job.asks))
        a = job.assets[aid]
        smp = m['samples'][len(m['samples']) // 2]
        reft = grab_jpg(job.ffmpeg, job.ref_video, smp[0], os.path.join(job.thumbs, 'ref_%d.jpg' % i))
        buttons = []
        for k, (p, sc) in enumerate(m['ranked'][:6]):
            jp = grab_jpg(job.ffmpeg, p, smp[1], os.path.join(job.thumbs, 'c_%d_%d.jpg' % (i, k)))
            rel = p
            for rt in [x for x in itm['root'].Text.split(';') if x.strip()]:
                if norm(p).startswith(norm(rt)):
                    rel = p[len(rt.rstrip('\\/')) + 1:]
            buttons.append(ui.VGroup({'Weight': 0}, [
                ui.Button({'ID': 'c%d' % k, 'Icon': ui.Icon({'File': jp or ''}), 'IconSize': [124, 220],
                           'MinimumSize': [132, 230], 'Flat': False}),
                ui.Label({'Text': '%s<br><small>%s</small><br>ตรง %.0f%%' % (os.path.basename(p), os.path.dirname(rel), max(0, sc) * 100),
                          'Alignment': {'AlignHCenter': True}, 'WordWrap': True, 'MinimumSize': [150, 64]})]))
        if state['pick'] is not None:
            state['pick'].Hide()
        wid = 'pickWin%d' % i
        pw = disp.AddWindow({'ID': wid, 'WindowTitle': 'conform. — เลือกฟุต (%d/%d)' % (i + 1, len(job.asks)),
                             'Geometry': [160, 120, max(620, 60 + 170 * (len(buttons) + 1)), 600]},
            ui.VGroup([
                ui.Label({'Text': '<b>%s</b> — ใช้ %d ช็อต (แรกสุดที่ %s)<br>ซ้าย = export ของ editor · คลิกฟุตที่ตรงกัน' % (
                    a['name'], len(m['recs']), tc_str(min(m['recs']), job.plan.fps)), 'Weight': 0, 'WordWrap': True,
                    'MinimumSize': [0, 44]}),
                ui.HGroup([ui.VGroup({'Weight': 0}, [ui.Button({'ID': 'refimg', 'Icon': ui.Icon({'File': reft or ''}),
                                                                  'IconSize': [124, 220], 'MinimumSize': [132, 230], 'Enabled': False}),
                                                      ui.Label({'Text': '<b>EDITOR</b>', 'Alignment': {'AlignHCenter': True}, 'MinimumSize': [150, 64]})])]
                          + buttons),
                ui.VGroup({'Weight': 0, 'Spacing': 4}, [
                    ui.Button({'ID': 'useref', 'Text': 'ใช้ export ของ editor แทน', 'MinimumSize': [0, BTN_H]}),
                    ui.Button({'ID': 'skip', 'Text': 'ไม่แน่ใจ — ใช้อันคะแนนสูงสุด (ติดสีชมพู)', 'MinimumSize': [0, BTN_H]}),
                    ui.Button({'ID': 'none', 'Text': 'ไม่มีอันไหนตรง — ปล่อย offline', 'MinimumSize': [0, BTN_H]})]),
            ]))
        state['pick'] = pw
        pitm = pw.GetItems()

        def choose(k):
            def h(ev):
                p = m['ranked'][k][0]
                job.links[aid] = (p, 'เลือกเอง', False)
                state['ask_i'] += 1
                show_pick()
            return h

        def on_skip(ev):
            job.links[aid] = (m['best'], 'คะแนนสูงสุด %.2f (ไม่ชัวร์)' % m['score'], True)
            state['ask_i'] += 1
            show_pick()

        def on_useref(ev):
            job.links[aid] = ('__REF__', 'ใช้ export ของ editor', False)
            state['ask_i'] += 1
            show_pick()

        def on_none(ev):
            job.links[aid] = (None, 'ไม่มีอันไหนตรง', False)
            state['ask_i'] += 1
            show_pick()

        for k in range(len(buttons)):
            getattr(pw.On, 'c%d' % k).Clicked = choose(k)
        pw.On.skip.Clicked = on_skip
        pw.On.useref.Clicked = on_useref
        pw.On.none.Clicked = on_none
        getattr(pw.On, wid).Close = on_skip
        pw.Show()

    def on_go(ev):
        xmlp = resolve_xml_path(itm['xml'].Text)
        roots = [x.strip().strip('"') for x in itm['root'].Text.split(';') if x.strip()]
        # export of the editor: always auto-detect from the FCPXML location, unless picked by hand for this xml
        refv = guess_reference(xmlp) if os.path.exists(xmlp) else ''
        manual = itm['ref'].Text.strip().strip('"')
        if not refv and state.get('ref_for') == xmlp and os.path.isfile(manual):
            refv = manual
        itm['ref'].Text = refv
        if not refv:
            bd = os.path.dirname(xmlp)
            where = os.path.dirname(bd) if bd.lower().endswith('.fcpxmld') else bd
            log('⚠ ไม่เจอไฟล์ export ของ editor ในโฟลเดอร์ %s — ชี้เองด้วยปุ่ม "เลือก…" แล้วกด Import อีกครั้ง' % where)
            return
        save_settings({'xml': itm['xml'].Text, 'root': itm['root'].Text, 'ff': itm['ff'].Text,
                       'ref': refv, 'tr': bool(itm['tr'].Checked), 'fill': bool(itm['fill'].Checked)})
        if not os.path.exists(xmlp):
            log('✗ หาไฟล์ FCPXML ไม่เจอ: ' + xmlp)
            return
        if not roots or not all(os.path.isdir(x) for x in roots):
            log('✗ โฟลเดอร์ฟุตไม่ถูกต้อง')
            return
        if refv and not os.path.isfile(refv):
            log('✗ หาไฟล์ export ไม่เจอ: ' + refv)
            return
        ff = find_ffmpeg(itm['ff'].Text.strip().strip('"')) if refv else None
        if refv and ff:
            itm['ff'].Text = ff
        itm['go'].Enabled = False
        try:
            pstate['t0'] = time.time()
            prog(0.0, 'เริ่ม…')
            job = prepare(xmlp, roots, refv or None, ff, log, prog)
        except Exception as e:
            import traceback
            log('✗ error: %s' % e)
            log(traceback.format_exc())
            itm['go'].Enabled = True
            return
        state['job'] = job
        state['ask_i'] = 0
        if job.asks:
            log('เปิดหน้าต่างให้เลือกฟุต %d ไฟล์…' % len(job.asks))
        show_pick()

    def on_close(ev):
        disp.ExitLoop()

    win.On.conformWin.Close = on_close
    win.On.bxml.Clicked = on_bxml
    win.On.bref.Clicked = on_bref
    win.On.bff.Clicked = on_bff
    win.On.broot.Clicked = on_broot
    win.On.xml.EditingFinished = on_xml_changed
    win.On.go.Clicked = on_go
    win.Show()
    disp.RunLoop()
    win.Hide()


if 'bmd' in globals() or 'resolve' in globals() or 'app' in globals():
    main()
