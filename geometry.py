# -*- coding: utf-8 -*-
"""Hình học: đọc model xuất từ SketchUp, chiếu song song, khử nét khuất, mặt cắt."""
import json
import math
import os
from collections import defaultdict

# ----------------------------------------------------------------- vector
def sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def add(a, b): return (a[0] + b[0], a[1] + b[1], a[2] + b[2])
def mul(a, k): return (a[0] * k, a[1] * k, a[2] * k)
def dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def length(a): return math.sqrt(dot(a, a))
def unit(a):
    n = length(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 1.0)


# ----------------------------------------------------------------- model
class Part:
    def __init__(self, d):
        self.name = d.get("name", "?")
        self.edges = [tuple(e) for e in d.get("edges", [])]
        self.tris = [tuple(t) for t in d.get("tris", [])]
        b = d.get("bounds")
        if b:
            self.bmin, self.bmax = tuple(b["min"]), tuple(b["max"])
        else:
            self.bmin, self.bmax = _bounds_of(self)

    @property
    def size(self):
        return tuple(self.bmax[i] - self.bmin[i] for i in range(3))


def _bounds_of(part):
    pts = []
    for e in part.edges:
        pts += [e[0:3], e[3:6]]
    for t in part.tris:
        pts += [t[0:3], t[3:6], t[6:9]]
    if not pts:
        return (0, 0, 0), (0, 0, 0)
    return (tuple(min(p[i] for p in pts) for i in range(3)),
            tuple(max(p[i] for p in pts) for i in range(3)))


class Model:
    def __init__(self, data, path=None):
        self.path = path
        self.name = data.get("name", "Model")
        self.parts = [Part(p) for p in data.get("parts", [])]
        self.sections = data.get("sections", [])
        self.axo = data.get("axo")          # ảnh chụp phối cảnh từ SketchUp (có vật liệu)
        self.dir = os.path.dirname(os.path.abspath(path)) if path else ""
        b = data.get("bounds")
        if b:
            self.bmin, self.bmax = tuple(b["min"]), tuple(b["max"])
        else:
            mins = [p.bmin for p in self.parts]
            maxs = [p.bmax for p in self.parts]
            self.bmin = tuple(min(m[i] for m in mins) for i in range(3))
            self.bmax = tuple(max(m[i] for m in maxs) for i in range(3))

    @staticmethod
    def load(path):
        with open(path, encoding="utf-8") as f:
            return Model(json.load(f), path)

    @property
    def center(self):
        return tuple((self.bmin[i] + self.bmax[i]) / 2.0 for i in range(3))

    @property
    def size(self):
        return tuple(self.bmax[i] - self.bmin[i] for i in range(3))

    @property
    def diag(self):
        return length(self.size)

    def corners(self):
        return [(x, y, z) for x in (self.bmin[0], self.bmax[0])
                for y in (self.bmin[1], self.bmax[1]) for z in (self.bmin[2], self.bmax[2])]


# ----------------------------------------------------------------- camera
S3 = 1.0 / math.sqrt(3.0)
PRESETS = {
    "front": ((0, -1, 0), (0, 0, 1), "MẶT ĐỨNG"),
    "back":  ((0, 1, 0), (0, 0, 1), "MẶT SAU"),
    "left":  ((-1, 0, 0), (0, 0, 1), "MẶT BÊN (TRÁI)"),
    "right": ((1, 0, 0), (0, 0, 1), "MẶT BÊN (PHẢI)"),
    "plan":  ((0, 0, 1), (0, 1, 0), "MẶT BẰNG"),
    "axo":   ((S3, -S3, S3), (0, 0, 1), "PHỐI CẢNH TRỤC ĐO"),
}


class Camera:
    """Chiếu song song. eye_dir = hướng từ vật thể tới người xem."""

    def __init__(self, eye_dir, up_hint, center):
        self.eye = unit(eye_dir)
        look = mul(self.eye, -1)
        up = up_hint
        if length(cross(look, up)) < 1e-6:
            up = (0, 1, 0)
        self.right = unit(cross(look, up))
        self.up = unit(cross(self.right, look))
        self.center = center

    def project(self, p):
        v = sub(p, self.center)
        return dot(v, self.right), dot(v, self.up), dot(v, self.eye)

    def unproject(self, u, v, d=0.0):
        return add(self.center, add(add(mul(self.right, u), mul(self.up, v)), mul(self.eye, d)))


def extents(points, cam):
    us, vs = [], []
    for p in points:
        u, v, _ = cam.project(p)
        us.append(u)
        vs.append(v)
    return min(us), max(us), min(vs), max(vs)


# ----------------------------------------------------------------- cắt
def _clip_edge(p1, p2, pt, n, eps=1e-6):
    s1, s2 = dot(sub(p1, pt), n), dot(sub(p2, pt), n)
    if s1 > eps and s2 > eps:
        return None
    if s1 <= eps and s2 <= eps:
        return p1, p2
    t = s1 / (s1 - s2)
    q = add(p1, mul(sub(p2, p1), t))
    return (p1, q) if s1 <= eps else (q, p2)


def _clip_tri(tri, pt, n, eps=1e-6):
    pts = [tri[0:3], tri[3:6], tri[6:9]]
    out = []
    for i in range(3):
        a, b = pts[i], pts[(i + 1) % 3]
        sa, sb = dot(sub(a, pt), n), dot(sub(b, pt), n)
        if sa <= eps:
            out.append(a)
        if (sa <= eps) != (sb <= eps):
            t = sa / (sa - sb)
            out.append(add(a, mul(sub(b, a), t)))
    res = []
    for i in range(1, len(out) - 1):
        res.append(out[0] + out[i] + out[i + 1])
    return res


def _cut_segment(tri, pt, n, eps=1e-6):
    pts = [tri[0:3], tri[3:6], tri[6:9]]
    s = [dot(sub(p, pt), n) for p in pts]
    sg = [0 if abs(x) < eps else (1 if x > 0 else -1) for x in s]
    found = []
    for i in range(3):
        j = (i + 1) % 3
        if sg[i] == 0:
            found.append(pts[i])
        elif sg[i] * sg[j] < 0:
            t = s[i] / (s[i] - s[j])
            found.append(add(pts[i], mul(sub(pts[j], pts[i]), t)))
    uniq = []
    for p in found:
        if all(length(sub(p, q)) > 1e-4 for q in uniq):
            uniq.append(p)
    if len(uniq) == 2 and sg.count(0) < 3:
        return uniq[0], uniq[1]
    return None


# ----------------------------------------------------------------- khử nét khuất
class HLRResult:
    def __init__(self):
        self.visible = []   # (u1,v1,u2,v2)
        self.hidden = []
        self.cut = []       # đường biên mặt cắt
        self.snaps = []     # (u, v, (x,y,z))
        self.extent = (0, 0, 0, 0)  # hình chiếu bbox model


class _Grid:
    def __init__(self, tris, u0, v0, cs):
        self.u0, self.v0, self.cs = u0, v0, cs
        self.cells = defaultdict(list)
        for t in tris:
            ax, ay, ad, bx, by, bd, cx, cy, cd = t
            den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(den) < 1e-9:
                continue
            rec = (ax, ay, ad, bx, by, bd, cx, cy, cd, 1.0 / den)
            i0, i1 = int((min(ax, bx, cx) - u0) / cs), int((max(ax, bx, cx) - u0) / cs)
            j0, j1 = int((min(ay, by, cy) - v0) / cs), int((max(ay, by, cy) - v0) / cs)
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    self.cells[(i, j)].append(rec)

    def front_depth_above(self, u, v, d, tol):
        for ax, ay, ad, bx, by, bd, cx, cy, cd, inv in self.cells.get(
                (int((u - self.u0) / self.cs), int((v - self.v0) / self.cs)), ()):
            w1 = ((by - cy) * (u - cx) + (cx - bx) * (v - cy)) * inv
            w2 = ((cy - ay) * (u - cx) + (ax - cx) * (v - cy)) * inv
            w3 = 1.0 - w1 - w2
            if w1 >= -1e-9 and w2 >= -1e-9 and w3 >= -1e-9:
                if w1 * ad + w2 * bd + w3 * cd > d + tol:
                    return True
        return False


class _CutRegion:
    """Kiểm tra điểm có nằm trong vùng cắt (even-odd) từ tập đoạn thẳng."""

    def __init__(self, segs, v0, band):
        self.band, self.v0 = band, v0
        self.rows = defaultdict(list)
        for s in segs:
            j0, j1 = sorted((int((s[1] - v0) / band), int((s[3] - v0) / band)))
            for j in range(j0, j1 + 1):
                self.rows[j].append(s)

    def inside(self, u, v):
        c = False
        for u1, v1, u2, v2 in self.rows.get(int((v - self.v0) / self.band), ()):
            if (v1 > v) != (v2 > v):
                if u < u1 + (v - v1) * (u2 - u1) / (v2 - v1):
                    c = not c
        return c


def hidden_line(model, cam, section=None, want_hidden=False, detail=150):
    """section = (point, normal) hoặc None. Trả về HLRResult (toạ độ mm model trong hệ view)."""
    res = HLRResult()
    res.extent = extents(model.corners(), cam)
    umin, umax, vmin, vmax = res.extent
    span = max(umax - umin, vmax - vmin, 1.0)
    tol = max(span * 1e-4, 0.02)

    edges, tris, cut3 = [], [], []
    for part in model.parts:
        for e in part.edges:
            p1, p2 = e[0:3], e[3:6]
            if section:
                c = _clip_edge(p1, p2, section[0], section[1])
                if not c:
                    continue
                p1, p2 = c
            edges.append((p1, p2))
        for t in part.tris:
            if section:
                s = _cut_segment(t, section[0], section[1])
                if s:
                    cut3.append(s)
                tris.extend(_clip_tri(t, section[0], section[1]))
            else:
                tris.append(t)

    tri2 = []
    for t in tris:
        a, b, c = cam.project(t[0:3]), cam.project(t[3:6]), cam.project(t[6:9])
        tri2.append(a + b + c)
    cs = span / 64.0
    grid = _Grid(tri2, umin - span * 0.01, vmin - span * 0.01, cs)

    region = None
    plane_d = None
    if section:
        plane_d = dot(sub(section[0], cam.center), cam.eye)
        for p, q in cut3:
            u1, v1, _ = cam.project(p)
            u2, v2, _ = cam.project(q)
            res.cut.append((u1, v1, u2, v2))
            res.snaps.append((u1, v1, p))
            res.snaps.append((u2, v2, q))
        region = _CutRegion(res.cut, vmin - span * 0.01, cs)

    def occluded(u, v, d):
        if grid.front_depth_above(u, v, d, tol):
            return True
        return bool(region and d < plane_d - tol and region.inside(u, v))

    step = span / float(detail)
    seen = set()
    for p1, p2 in edges:
        a, b = cam.project(p1), cam.project(p2)
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-6:
            continue
        key = tuple(round(x, 2) for x in (a[0], a[1], a[2], b[0], b[1], b[2]))
        if key in seen or key[3:] + key[:3] in seen:
            continue
        seen.add(key)
        n = max(2, min(200, int(math.ceil(L / step))))

        def at(t):
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)

        def vis(t):
            u, v, d = at(t)
            return not occluded(u, v, d)

        ts = [i / float(n) for i in range(n + 1)]
        st = [vis(t) for t in ts]
        if st[0]:
            res.snaps.append((a[0], a[1], p1))
        if st[-1]:
            res.snaps.append((b[0], b[1], p2))
        # cắt đoạn tại các điểm chuyển trạng thái
        cuts = [0.0]
        for i in range(n):
            if st[i] != st[i + 1]:
                lo, hi = ts[i], ts[i + 1]
                for _ in range(8):
                    mid = (lo + hi) / 2.0
                    if vis(mid) == st[i]:
                        lo = mid
                    else:
                        hi = mid
                cuts.append((lo + hi) / 2.0)
        cuts.append(1.0)
        state = st[0]
        for i in range(len(cuts) - 1):
            u1, v1, _ = at(cuts[i])
            u2, v2, _ = at(cuts[i + 1])
            if state:
                res.visible.append((u1, v1, u2, v2))
            elif want_hidden:
                res.hidden.append((u1, v1, u2, v2))
            state = not state
    return res


def hatch_lines(cut, spacing):
    """Gạch mặt cắt 45° bằng quy tắc even-odd trên tập đoạn biên."""
    if not cut:
        return []
    fs = [s[0] + s[1] for s in cut] + [s[2] + s[3] for s in cut]
    lo, hi = min(fs), max(fs)
    spacing = max(spacing, (hi - lo) / 400.0, 1e-6)
    out = []
    c = (math.floor(lo / spacing) + 0.5) * spacing
    while c < hi:
        xs = []
        for u1, v1, u2, v2 in cut:
            f1, f2 = u1 + v1 - c, u2 + v2 - c
            if (f1 > 0) != (f2 > 0):
                t = f1 / (f1 - f2)
                u, v = u1 + (u2 - u1) * t, v1 + (v2 - v1) * t
                xs.append(u - v)
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            w1, w2 = xs[i], xs[i + 1]
            if w2 - w1 > 1e-6:
                out.append(((c + w1) / 2, (c - w1) / 2, (c + w2) / 2, (c - w2) / 2))
        c += spacing
    return out
