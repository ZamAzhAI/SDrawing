# -*- coding: utf-8 -*-
"""Mô hình tài liệu bản vẽ (dự án / tờ / hình chiếu / dim), dựng primitive, xuất SVG - DXF."""
import json
import math
import os
import datetime
from xml.sax.saxutils import escape

import geometry as G

try:
    from PIL import Image
    HAVE_PIL = True
except ImportError:  # noqa
    HAVE_PIL = False

SIZES = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0),
         "A1": (841.0, 594.0), "A0": (1189.0, 841.0)}
SCALES = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000]
DIM_SPACE, PAD, TITLE_H = 32.0, 6.0, 10.0
TB_W, TB_H = 180.0, 42.0   # khung tên ISO 7200 (rộng tối đa 180 mm)

DEFAULT_WEIGHTS = {"cut": 0.08, "vis": 0.05, "hid": 0.05, "dim": 0.05,
                   "hatch_pct": 50.0, "hatch_gap": 2.5}   # hatch = 50% độ dày nét thấy
MARK_DEFAULTS = {"visible": True, "text_size": 5.0, "arrow_len": 9.0, "stub_len": 8.0,
                 "ext": 6.0, "mid": "dashdot", "label_gap": 4.0, "line_w": 0.05, "stub_w": None,
                 "bold": True, "through": False}
# Từ khóa nhận diện thiết bị điện / gia dụng (không dim chi tiết). Chỉnh được trong app.
EQUIP_KEYWORDS = ["fridge", "refrigerator", "tủ lạnh", "oven", "lò nướng", "lò vi sóng", "microwave",
                  "микроволн", "холодил", "духов", "hob", "bếp từ", "bếp ga", "bếp điện", "cooker", "hood",
                  "hút mùi", "dishwasher", "máy rửa", "washer", "máy giặt", "dryer", "máy sấy", "tivi", " tv",
                  "điều hòa", "quạt", "đèn", "lamp", "light", "ổ cắm", "bosch", "teka", "samsung", "electrolux",
                  "siemens", "hafele", "faber", "whirlpool", "panasonic", "sharp", "miele", "smeg", "beko",
                  "aeg", "hotpoint", "kitchenaid"]


def frame_rect(size):
    """Khung bản vẽ theo ISO 5457: lề trái 20 mm, các cạnh còn lại 10 mm (A0/A1: 20 mm)."""
    w, h = SIZES[size]
    m = 20.0 if size in ("A0", "A1") else 10.0
    return 20.0, m, w - m, h - m


def pick_scale(need):
    for s in SCALES:
        if s >= need:
            return s
    return SCALES[-1]


# ------------------------------------------------------------------ item
class Dim:
    def __init__(self, p1, p2, kind="h", off=0.0, auto=False, stag=0):
        self.p1, self.p2, self.kind, self.off, self.auto = tuple(p1), tuple(p2), kind, off, auto
        self.stag = stag    # mức so le của chữ khi đoạn dim quá hẹp (0 = chữ nằm giữa)

    def to_dict(self):
        return {"p1": self.p1, "p2": self.p2, "kind": self.kind, "off": self.off,
                "auto": self.auto, "stag": self.stag}

    @staticmethod
    def from_dict(d):
        return Dim(d["p1"], d["p2"], d["kind"], d["off"], d.get("auto", False), d.get("stag", 0))


class View:
    type = "view"

    def __init__(self, id, kind, x, y, den, center, title=None, section=None):
        self.id, self.kind, self.x, self.y, self.den = id, kind, x, y, den
        self.center = tuple(center)
        self.section = section          # {"point":[..], "normal":[..], "label":"A"}
        self.title = title or (G.PRESETS[kind][2] if kind in G.PRESETS else
                               "MẶT CẮT %s-%s" % (section["label"], section["label"]))
        self.hidden = False
        self.hatch = True
        self.auto_dims = True
        self.use_image = True   # phối cảnh: dùng ảnh chụp từ SketchUp (thấy vật liệu)
        self.dim_level = 3      # 1 = chỉ dim tổng, 2 = tổng + chi tiết, 3 = chi tiết + trung gian + tổng
        self.dim_gap = 6.0      # khoảng cách tối thiểu giữa 2 dim chi tiết (mm giấy)
        self.dims = []

    def camera(self):
        if self.kind == "section":
            return G.Camera(tuple(self.section["normal"]), (0, 0, 1), self.center)
        e, u, _ = G.PRESETS[self.kind]
        return G.Camera(e, u, self.center)

    def section_tuple(self):
        if self.kind != "section":
            return None
        return tuple(self.section["point"]), G.unit(tuple(self.section["normal"]))

    def to_dict(self):
        return {"type": "view", "id": self.id, "kind": self.kind, "x": self.x, "y": self.y,
                "den": self.den, "center": self.center, "title": self.title,
                "section": self.section, "hidden": self.hidden, "hatch": self.hatch,
                "auto_dims": self.auto_dims, "use_image": self.use_image, "dim_level": self.dim_level,
                "dim_gap": self.dim_gap, "dims": [d.to_dict() for d in self.dims]}

    @staticmethod
    def from_dict(d):
        v = View(d["id"], d["kind"], d["x"], d["y"], d["den"], d["center"], d.get("title"), d.get("section"))
        v.hidden, v.hatch, v.auto_dims = d.get("hidden", False), d.get("hatch", True), d.get("auto_dims", True)
        v.dim_level, v.dim_gap = d.get("dim_level", 3), d.get("dim_gap", 6.0)
        v.use_image = d.get("use_image", True)
        v.dims = [Dim.from_dict(x) for x in d.get("dims", [])]
        return v


class Text:
    type = "text"

    def __init__(self, id, x, y, text="Ghi chú", size=3.5, bold=False):
        self.id, self.x, self.y, self.text, self.size, self.bold = id, x, y, text, size, bold

    def to_dict(self):
        return {"type": "text", "id": self.id, "x": self.x, "y": self.y, "text": self.text,
                "size": self.size, "bold": self.bold}

    @staticmethod
    def from_dict(d):
        return Text(d["id"], d["x"], d["y"], d["text"], d.get("size", 3.5), d.get("bold", False))


class Line:
    type = "line"

    def __init__(self, id, x1, y1, x2, y2, w=0.35):
        self.id, self.x1, self.y1, self.x2, self.y2, self.w = id, x1, y1, x2, y2, w

    def to_dict(self):
        return {"type": "line", "id": self.id, "x1": self.x1, "y1": self.y1, "x2": self.x2,
                "y2": self.y2, "w": self.w}

    @staticmethod
    def from_dict(d):
        return Line(d["id"], d["x1"], d["y1"], d["x2"], d["y2"], d.get("w", 0.35))


class Schedule:
    type = "schedule"

    def __init__(self, id, x, y):
        self.id, self.x, self.y = id, x, y

    def to_dict(self):
        return {"type": "schedule", "id": self.id, "x": self.x, "y": self.y}

    @staticmethod
    def from_dict(d):
        return Schedule(d["id"], d["x"], d["y"])


ITEM_TYPES = {"view": View, "text": Text, "line": Line, "schedule": Schedule}

FIELD_LABELS = [("title", "Tên bản vẽ"), ("project", "Dự án"), ("owner", "Chủ sở hữu / Công ty"),
                ("number", "Số hiệu bản vẽ"), ("rev", "Lần sửa"), ("created", "Người vẽ"),
                ("approved", "Người duyệt"), ("date", "Ngày")]


def is_equipment(project, part):
    """Thiết bị điện/gia dụng (không phải nội thất) -> không dim chi tiết."""
    if project is not None:
        ov = project.equip_override.get(part.name)
        if ov is not None:
            return ov
        kws = project.equip_keywords
    else:
        kws = EQUIP_KEYWORDS
    low = part.name.lower()
    return any(k and k.lower() in low for k in kws)


class Sheet:
    def __init__(self, name="Tờ 1", size="A3"):
        self.name, self.size = name, size
        self.fields = {}
        self.items = []

    def views(self):
        return [i for i in self.items if i.type == "view"]

    def to_dict(self):
        return {"name": self.name, "size": self.size, "fields": self.fields,
                "items": [i.to_dict() for i in self.items]}

    @staticmethod
    def from_dict(d):
        s = Sheet(d["name"], d["size"])
        s.fields = d.get("fields", {})
        s.items = [ITEM_TYPES[i["type"]].from_dict(i) for i in d.get("items", [])]
        return s


class Project:
    def __init__(self):
        self.name = "Dự án mới"
        self.model_path = ""
        self.decimals = 0
        self.weights = dict(DEFAULT_WEIGHTS)
        self.equip_keywords = list(EQUIP_KEYWORDS)
        self.equip_override = {}      # tên chi tiết -> True (thiết bị) / False (nội thất)
        self.next_id = 1
        self.defaults = {"title": "BẢN VẼ TRIỂN KHAI", "project": "", "owner": "", "number": "BV-01",
                         "rev": "A", "created": "", "approved": "",
                         "date": datetime.date.today().strftime("%d/%m/%Y")}
        self.sheets = [Sheet()]

    def new_id(self):
        self.next_id += 1
        return self.next_id - 1

    def to_dict(self):
        return {"format": "THDRAFT", "version": 1, "name": self.name, "model_path": self.model_path,
                "decimals": self.decimals, "weights": self.weights, "equip_keywords": self.equip_keywords,
                "equip_override": self.equip_override, "next_id": self.next_id, "defaults": self.defaults,
                "sheets": [s.to_dict() for s in self.sheets]}

    @staticmethod
    def from_dict(d):
        p = Project()
        p.name, p.model_path = d.get("name", ""), d.get("model_path", "")
        p.decimals, p.next_id = d.get("decimals", 0), d.get("next_id", 1)
        p.weights.update(d.get("weights", {}))
        p.equip_keywords = d.get("equip_keywords", p.equip_keywords)
        p.equip_override = d.get("equip_override", {})
        p.defaults.update(d.get("defaults", {}))
        p.sheets = [Sheet.from_dict(s) for s in d.get("sheets", [])] or [Sheet()]
        return p

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)

    @staticmethod
    def load(path):
        with open(path, encoding="utf-8") as f:
            return Project.from_dict(json.load(f))


# ------------------------------------------------------------------ dim tự động
def _unique_mm(vals):
    out = {}
    for v in vals:
        out.setdefault(int(round(v)), v)
    return [out[k] for k in sorted(out)]


def _thin(vals, lo, hi, gap):
    """Giữ các vị trí cách nhau >= gap (luôn giữ hai đầu lo, hi)."""
    keep = [lo]
    for x in vals:
        if x - keep[-1] >= gap and hi - x >= gap:
            keep.append(x)
    keep.append(hi)
    return keep


def auto_dims(view, model, project=None):
    """Dim đầy đủ nhiều tầng, đọc từ kích thước thật các chi tiết trong SketchUp:
    tầng 1 = dim chi tiết, tầng 2 = dim cụm/trung gian, tầng cuối = dim tổng."""
    view.dims = [d for d in view.dims if not d.auto]
    if view.kind == "axo":
        return
    cam, k = view.camera(), 1.0 / view.den
    umin, umax, vmin, vmax = G.extents(model.corners(), cam)
    us, vs = [], []
    for p in model.parts:
        if is_equipment(project, p):
            continue          # thiết bị điện: không dim chi tiết
        c = [(x, y, z) for x in (p.bmin[0], p.bmax[0]) for y in (p.bmin[1], p.bmax[1])
             for z in (p.bmin[2], p.bmax[2])]
        a, b, c2, d = G.extents(c, cam)
        us += [a, b]
        vs += [c2, d]
    P = lambda u, v: cam.unproject(u, v)
    for axis in ("h", "v"):
        lo, hi = (umin, umax) if axis == "h" else (vmin, vmax)
        raw = us if axis == "h" else vs
        vals = [x for x in _unique_mm(raw) if lo + 1e-6 < x < hi - 1e-6]
        tiers = []
        if view.dim_level >= 2 and vals:
            t1 = _thin(vals, lo, hi, view.dim_gap * view.den)
            if len(t1) > 2:
                tiers.append(t1)
                if view.dim_level >= 3:
                    t2 = _thin(t1[1:-1], lo, hi, 14.0 * view.den)
                    if len(t2) > 2 and t2 != t1:
                        tiers.append(t2)
        tiers.append([lo, hi])
        base = -vmin * k if axis == "h" else umax * k
        cum = 0.0
        for tier in tiers:
            segs, stags, cnt = [], [], 0
            for a, b in zip(tier, tier[1:]):
                need = len(str(int(round(b - a)))) * 1.75 + 0.8
                if (b - a) * k < need:
                    cnt += 1
                    stags.append(1 if cnt % 2 else 2)
                else:
                    cnt = 0
                    stags.append(0)
                segs.append((a, b))
            cum += 6.0 + 2.6 * max(stags)
            for (a, b), st in zip(segs, stags):
                if axis == "h":
                    view.dims.append(Dim(P(a, vmin), P(b, vmin), "h", base + cum, True, st))
                else:
                    view.dims.append(Dim(P(umax, a), P(umax, b), "v", base + cum, True, st))


# ------------------------------------------------------------------ renderer
class Renderer:
    def __init__(self):
        self.cache = {}

    def clear(self):
        self.cache.clear()

    def get(self, model, view):
        key = (id(model), view.kind, view.hidden, view.center,
               json.dumps(view.section, sort_keys=True) if view.section else None)
        r = self.cache.get(key)
        if r is None:
            r = G.hidden_line(model, view.camera(), view.section_tuple(), want_hidden=view.hidden)
            self.cache[key] = r
        return r


def L(x1, y1, x2, y2, w, style="solid", layer="VISIBLE", tags=()):
    return ("L", x1, y1, x2, y2, w, style, layer, tuple(tags))


def T(x, y, text, size=3.5, anchor="c", angle=0.0, bold=False, layer="TEXT", tags=()):
    return ("T", x, y, text, size, anchor, angle, bold, layer, tuple(tags))


def _fmt(val, dec):
    return ("%.*f" % (dec, val)).replace(".", ",") if dec else str(int(round(val)))


def dim_prims(view, d, ox, oy, dec, tags, wt):
    cam, k = view.camera(), 1.0 / view.den
    u1, v1, _ = cam.project(d.p1)
    u2, v2, _ = cam.project(d.p2)
    x1, y1, x2, y2 = ox + u1 * k, oy - v1 * k, ox + u2 * k, oy - v2 * k
    wd, wc = wt["dim"], wt["cut"]
    out = []
    tick = lambda x, y: L(x - 1.2, y + 1.2, x + 1.2, y - 1.2, wc, "solid", "DIM", tags)
    ts = 2.0 if d.stag else 2.5
    if d.kind == "h":
        yp = oy + d.off
        for x, y in ((x1, y1), (x2, y2)):
            s = 1 if yp >= y else -1
            out.append(L(x, y + s * 1.5, x, yp + s * 2.0, wd, "solid", "DIM", tags))
            out.append(tick(x, yp))
        out.append(L(min(x1, x2) - 2, yp, max(x1, x2) + 2, yp, wd, "solid", "DIM", tags))
        xm, ty = (x1 + x2) / 2, yp - 0.8 - d.stag * 2.6
        if d.stag:
            out.append(L(xm, yp, xm, ty, wd, "solid", "DIM", tags))
        out.append(T(xm, ty, _fmt(abs(u2 - u1), dec), ts, "bc", 0, False, "DIM", tags))
    elif d.kind == "v":
        xp = ox + d.off
        for x, y in ((x1, y1), (x2, y2)):
            s = 1 if xp >= x else -1
            out.append(L(x + s * 1.5, y, xp + s * 2.0, y, wd, "solid", "DIM", tags))
            out.append(tick(xp, y))
        out.append(L(xp, min(y1, y2) - 2, xp, max(y1, y2) + 2, wd, "solid", "DIM", tags))
        ym, tx = (y1 + y2) / 2, xp - 0.8 - d.stag * 2.6
        if d.stag:
            out.append(L(xp, ym, tx, ym, wd, "solid", "DIM", tags))
        out.append(T(tx, ym, _fmt(abs(v2 - v1), dec), ts, "bc", 90, False, "DIM", tags))
    else:  # song song
        dx, dy = x2 - x1, y2 - y1
        n = math.hypot(dx, dy)
        if n < 1e-6:
            return out
        nx, ny = -dy / n, dx / n
        a1 = (x1 + nx * d.off, y1 + ny * d.off)
        a2 = (x2 + nx * d.off, y2 + ny * d.off)
        s = 1 if d.off >= 0 else -1
        for (x, y), (ax, ay) in (((x1, y1), a1), ((x2, y2), a2)):
            out.append(L(x + nx * s * 1.5, y + ny * s * 1.5, ax + nx * s * 2, ay + ny * s * 2, wd, "solid", "DIM", tags))
            out.append(tick(ax, ay))
        out.append(L(a1[0] - dx / n * 2, a1[1] - dy / n * 2, a2[0] + dx / n * 2, a2[1] + dy / n * 2, wd, "solid", "DIM", tags))
        ang = math.degrees(math.atan2(-dy, dx))
        if ang > 90 or ang <= -90:
            ang += 180 if ang <= -90 else -180
        r = math.radians(ang)
        up = (-math.sin(r), -math.cos(r))
        mx, my = (a1[0] + a2[0]) / 2 + up[0] * 0.8, (a1[1] + a2[1]) / 2 + up[1] * 0.8
        out.append(T(mx, my, _fmt(math.hypot(u2 - u1, v2 - v1), dec), ts, "bc", ang, False, "DIM", tags))
    return out


def _slab(p0, u, rect):
    """Khoảng tham số s để đường p0 + s*u nằm trong hình chữ nhật rect (x0, y0, x1, y1)."""
    lo, hi = -1e9, 1e9
    for p, d, a, b in ((p0[0], u[0], rect[0], rect[2]), (p0[1], u[1], rect[1], rect[3])):
        if abs(d) < 1e-9:
            if p < a or p > b:
                return None
        else:
            s1, s2 = (a - p) / d, (b - p) / d
            if s1 > s2:
                s1, s2 = s2, s1
            lo, hi = max(lo, s1), min(hi, s2)
    return (lo, hi) if lo <= hi else None


def section_marks(plan, sec, model, ox, oy, wt):
    """Ký hiệu đường cắt trên mặt bằng. Hai đầu (nét đậm + mũi tên + tên) luôn nằm NGOÀI vùng dim."""
    mk = dict(MARK_DEFAULTS)
    mk.update(sec.section.get("mark", {}))
    if not mk["visible"]:
        return []
    k = 1.0 / plan.den
    pt, n = tuple(sec.section["point"]), G.unit(tuple(sec.section["normal"]))
    t = G.cross(n, (0, 0, 1))
    if G.length(t) < 1e-6:
        return []
    t = G.unit(t)
    cam = plan.camera()
    pp = lambda q: (ox + cam.project(q)[0] * k, oy - cam.project(q)[1] * k)
    p0 = pp(pt)
    ux, uy = G.dot(t, cam.right), -G.dot(t, cam.up)
    ul = math.hypot(ux, uy)
    if ul < 1e-9:
        return []
    ux, uy = ux / ul, uy / ul
    # vùng vật thể và vùng "cấm" gồm cả dim (phải + dưới)
    umin, umax, vmin, vmax = G.extents(model.corners(), cam)
    obj = (ox + umin * k, oy - vmax * k, ox + umax * k, oy - vmin * k)
    right = max([obj[2]] + [ox + d.off for d in plan.dims if d.kind == "v"]) + 6.0
    bottom = max([obj[3]] + [oy + d.off for d in plan.dims if d.kind == "h"]) + 13.0   # chừa chỗ cho tên hình
    keep = (obj[0] - 4.0, obj[1] - 4.0, right, bottom)
    span = _slab(p0, (ux, uy), keep)
    if span is None:
        span = (-ul * 20.0, ul * 20.0)
    s_lo, s_hi = span[0] - mk["ext"] - mk["stub_len"], span[1] + mk["ext"] + mk["stub_len"]
    e1 = (p0[0] + ux * s_lo, p0[1] + uy * s_lo)
    e2 = (p0[0] + ux * s_hi, p0[1] + uy * s_hi)
    tg = ("v%d" % plan.id, "k%d" % sec.id)
    out = []
    if mk["mid"] != "none":
        if mk["through"]:
            a, b = e1, e2
        else:   # chỉ vẽ nét giữa trong phạm vi vật thể, không cắt ngang dim
            o = _slab(p0, (ux, uy), (obj[0] - 3, obj[1] - 3, obj[2] + 3, obj[3] + 3))
            a = b = None
            if o:
                a = (p0[0] + ux * o[0], p0[1] + uy * o[0])
                b = (p0[0] + ux * o[1], p0[1] + uy * o[1])
        if a and b:
            out.append(L(a[0], a[1], b[0], b[1], mk["line_w"], mk["mid"], "SECTION", tg))
    look = G.mul(n, -1)
    lx, ly = G.dot(look, cam.right), -G.dot(look, cam.up)
    ll = math.hypot(lx, ly) or 1.0
    lx, ly = lx / ll, ly / ll
    sw = mk["stub_w"] or wt["cut"]
    al = mk["arrow_len"]
    for (ex, ey), sg in ((e1, 1.0), (e2, -1.0)):
        out.append(L(ex, ey, ex + ux * mk["stub_len"] * sg, ey + uy * mk["stub_len"] * sg, sw, "solid", "SECTION", tg))
        tx, ty = ex + lx * al, ey + ly * al
        out.append(L(ex, ey, tx, ty, sw, "solid", "SECTION", tg))
        for deg in (25, -25):
            a = math.radians(deg)
            hx = math.cos(a) * -lx - math.sin(a) * -ly
            hy = math.sin(a) * -lx + math.cos(a) * -ly
            out.append(L(tx, ty, tx + hx * 2.8, ty + hy * 2.8, sw, "solid", "SECTION", tg))
        out.append(T(tx + lx * mk["label_gap"], ty + ly * mk["label_gap"], sec.section["label"],
                     mk["text_size"], "c", 0, mk["bold"], "SECTION", tg))
    return out


_IMG_INFO = {}


def axo_image(model, view):
    """Vị trí ảnh chụp SketchUp trên giấy: (cx, cy, w, h, path, crop_px) hoặc None."""
    ax = getattr(model, "axo", None)
    if not (HAVE_PIL and ax and view.kind == "axo" and view.use_image):
        return None
    path = os.path.join(model.dir, ax.get("file", ""))
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return None
    key = (path, mt)
    if key not in _IMG_INFO:
        try:
            im = Image.open(path)
            im.load()
            iw, ih = im.size
            bb = im.convert("RGBA").split()[3].point(lambda a: 255 if a > 8 else 0).getbbox() or (0, 0, iw, ih)
            _IMG_INFO.clear()
            _IMG_INFO[key] = (iw, ih, bb)
        except Exception:  # noqa
            return None
    iw, ih, bb = _IMG_INFO[key]
    k = 1.0 / view.den
    H = ax["height_mm"] * k
    W = H * ax.get("aspect", iw / float(ih))
    u, v, _ = view.camera().project(tuple(ax["target"]))
    cx0, cy0 = view.x + u * k, view.y - v * k
    sx, sy = W / iw, H / ih
    cx = cx0 + ((bb[0] + bb[2]) / 2.0 - iw / 2.0) * sx
    cy = cy0 + ((bb[1] + bb[3]) / 2.0 - ih / 2.0) * sy
    return cx, cy, (bb[2] - bb[0]) * sx, (bb[3] - bb[1]) * sy, path, bb


def view_prims(project, sheet, view, model, renderer):
    out = []
    wt = project.weights
    tg = ("v%d" % view.id,)
    ox, oy, k = view.x, view.y, 1.0 / view.den
    res = renderer.get(model, view)
    P = lambda s: (ox + s[0] * k, oy - s[1] * k, ox + s[2] * k, oy - s[3] * k)
    img = axo_image(model, view)
    if img:
        out.append(("I",) + img + (tg,))
    else:
        for s in res.visible:
            out.append(L(*P(s), wt["vis"], "solid", "VISIBLE", tg))
        for s in res.hidden:
            out.append(L(*P(s), wt["hid"], "dash", "HIDDEN", tg))
    if view.kind == "section":
        if view.hatch:
            hw = max(wt["vis"] * wt["hatch_pct"] / 100.0, 0.01)
            for s in G.hatch_lines(res.cut, wt["hatch_gap"] * view.den):
                out.append(L(*P(s), hw, "solid", "HATCH", tg))
        for s in res.cut:
            out.append(L(*P(s), wt["cut"], "solid", "CUT", tg))
    for i, d in enumerate(view.dims):
        out += dim_prims(view, d, ox, oy, project.decimals, tg + ("d%d_%d" % (view.id, i),), wt)
    if view.kind == "plan":
        for sec in sheet.views():
            if sec.kind == "section":
                out += section_marks(view, sec, model, ox, oy, wt)
    umin, umax, vmin, vmax = res.extent
    bottom = oy - vmin * k
    if img:
        bottom = max(bottom, img[1] + img[3] / 2.0)
    hdims = [d.off for d in view.dims if d.kind == "h"]
    if hdims:
        bottom = max(bottom, oy + max(hdims))
    ty = bottom + (6.0 if view.kind == "axo" else 9.0)
    out.append(L(ox - 30, ty - 4.5, ox + 30, ty - 4.5, 0.25, "solid", "TEXT", tg))
    out.append(T(ox, ty, "%s   TL 1:%d" % (view.title, view.den), 4, "c", 0, True, "TEXT", tg))
    return out


def schedule_rows(model):
    rows = {}
    for p in model.parts:
        sz = tuple(int(round(x)) for x in p.size)
        rows.setdefault((p.name, sz), 0)
        rows[(p.name, sz)] += 1
    return [(n, sz, q) for (n, sz), q in rows.items()]


def schedule_prims(item, model):
    cols = [10.0, 60.0, 22.0, 22.0, 22.0, 12.0]
    head = ["STT", "TÊN CHI TIẾT", "X (mm)", "Y (mm)", "Z (mm)", "SL"]
    rows = schedule_rows(model)
    rh, tg = 6.0, ("s%d" % item.id,)
    W = sum(cols)
    out = [T(item.x + W / 2, item.y - 3, "BẢNG KÊ CHI TIẾT (kích thước từ SketchUp)", 3.5, "c", 0, True, "TEXT", tg)]
    y = item.y
    for r in range(len(rows) + 2):
        out.append(L(item.x, y + r * rh, item.x + W, y + r * rh, 0.35 if r in (0, 1, len(rows) + 1) else 0.18, "solid", "TEXT", tg))
    x = item.x
    for c in cols + [0]:
        out.append(L(x, y, x, y + (len(rows) + 1) * rh, 0.35 if x in (item.x, item.x + W) else 0.18, "solid", "TEXT", tg))
        x += c
    x = item.x
    for c, h in zip(cols, head):
        out.append(T(x + c / 2, y + rh / 2, h, 2.5, "c", 0, True, "TEXT", tg))
        x += c
    for i, (n, sz, q) in enumerate(rows, 1):
        cells = [str(i), n, str(sz[0]), str(sz[1]), str(sz[2]), str(q)]
        x, yy = item.x, y + i * rh + rh / 2
        for j, (c, v) in enumerate(zip(cols, cells)):
            if j == 1:
                out.append(T(x + 1.5, yy, v, 2.5, "cl", 0, False, "TEXT", tg))
            else:
                out.append(T(x + c / 2, yy, v, 2.5, "c", 0, False, "TEXT", tg))
            x += c
    return out


def frame_prims(sheet, idx, total):
    W, H = SIZES[sheet.size]
    l, t, r, b = frame_rect(sheet.size)
    out = [L(0, 0, W, 0, 0.18, "solid", "FRAME"), L(W, 0, W, H, 0.18, "solid", "FRAME"),
           L(W, H, 0, H, 0.18, "solid", "FRAME"), L(0, H, 0, 0, 0.18, "solid", "FRAME")]
    out += [L(l, t, r, t, 0.5, "solid", "FRAME"), L(r, t, r, b, 0.5, "solid", "FRAME"),
            L(r, b, l, b, 0.5, "solid", "FRAME"), L(l, b, l, t, 0.5, "solid", "FRAME")]
    # dấu căn giữa
    out += [L(W / 2, 0, W / 2, t + 5, 0.5, "solid", "FRAME"), L(W / 2, H, W / 2, b - 5, 0.5, "solid", "FRAME"),
            L(0, H / 2, l + 5, H / 2, 0.5, "solid", "FRAME"), L(W, H / 2, r - 5, H / 2, 0.5, "solid", "FRAME")]
    # lưới toạ độ (vùng tham chiếu), mỗi vùng khoảng 50 mm
    nx = max(2, int(round((r - l) / 50.0) / 2) * 2)
    ny = max(2, int(round((b - t) / 50.0) / 2) * 2)
    for i in range(nx + 1):
        x = l + (r - l) * i / nx
        out.append(L(x, t, x, t - 5, 0.25, "solid", "FRAME"))
        out.append(L(x, b, x, b + 5, 0.25, "solid", "FRAME"))
        if i < nx:
            xc = x + (r - l) / nx / 2
            out.append(T(xc, t - 2.5, str(i + 1), 2.5, "c", 0, False, "FRAME"))
            out.append(T(xc, b + 2.5, str(i + 1), 2.5, "c", 0, False, "FRAME"))
    for j in range(ny + 1):
        y = t + (b - t) * j / ny
        out.append(L(l, y, l - 5, y, 0.25, "solid", "FRAME"))
        out.append(L(r, y, r + 5, y, 0.25, "solid", "FRAME"))
        if j < ny:
            yc = y + (b - t) / ny / 2
            ch = chr(65 + j)
            out.append(T(l - 2.5, yc, ch, 2.5, "c", 0, False, "FRAME"))
            out.append(T(r + 2.5, yc, ch, 2.5, "c", 0, False, "FRAME"))
    # khung tên ISO 7200
    x0, y0 = r - TB_W, b - TB_H
    f = sheet.fields
    out += [L(x0, y0, r, y0, 0.5, "solid", "FRAME"), L(x0, y0, x0, b, 0.5, "solid", "FRAME")]
    cells = [(0, 0, 110, 14, "Tên bản vẽ / Title", f.get("title", ""), 5, True),
             (110, 0, 70, 14, "Số hiệu / Document No.", f.get("number", ""), 4, True),
             (0, 14, 110, 14, "Dự án / Project", f.get("project", ""), 3.5, False),
             (110, 14, 70, 14, "Chủ sở hữu / Owner", f.get("owner", ""), 3.5, False),
             (0, 28, 30, 14, "Người vẽ / Created by", f.get("created", ""), 3, False),
             (30, 28, 30, 14, "Người duyệt / Approved", f.get("approved", ""), 3, False),
             (60, 28, 28, 14, "Ngày / Date", f.get("date", ""), 3, False),
             (88, 28, 22, 14, "Khổ / Size", sheet.size, 3.5, False),
             (110, 28, 20, 14, "Sửa / Rev.", f.get("rev", ""), 3.5, False),
             (130, 28, 50, 14, "Tờ / Sheet", "%d / %d" % (idx, total), 3.5, False)]
    for cx, cy, cw, ch_, label, val, size, bold in cells:
        out.append(L(x0 + cx, y0 + cy, x0 + cx + cw, y0 + cy, 0.25, "solid", "FRAME"))
        out.append(L(x0 + cx, y0 + cy, x0 + cx, y0 + cy + ch_, 0.25, "solid", "FRAME"))
        out.append(T(x0 + cx + 1, y0 + cy + 1.8, label, 1.8, "cl", 0, False, "FRAME"))
        out.append(T(x0 + cx + cw / 2, y0 + cy + ch_ * 0.65, val, size, "c", 0, bold, "FRAME"))
    out.append(L(x0, b, r, b, 0.5, "solid", "FRAME"))
    # ký hiệu hình chiếu góc thứ nhất (ISO 5456-2)
    sx, sy = x0 - 36, b - 13
    out += [L(sx, sy + 2, sx + 10, sy + 4, 0.25, "solid", "FRAME"), L(sx, sy + 10, sx + 10, sy + 8, 0.25, "solid", "FRAME"),
            L(sx, sy + 2, sx, sy + 10, 0.25, "solid", "FRAME"), L(sx + 10, sy + 4, sx + 10, sy + 8, 0.25, "solid", "FRAME")]
    for rad in (4.0, 2.0):
        pts = [(sx + 24 + rad * math.cos(a * math.pi / 12), sy + 6 + rad * math.sin(a * math.pi / 12)) for a in range(25)]
        out += [L(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], 0.25, "solid", "FRAME") for i in range(24)]
    return out


def render_sheet(project, sheet, model, renderer):
    idx = project.sheets.index(sheet) + 1
    out = frame_prims(sheet, idx, len(project.sheets))
    for it in sheet.items:
        if it.type == "view" and model:
            out += view_prims(project, sheet, it, model, renderer)
        elif it.type == "text":
            out.append(T(it.x, it.y, it.text, it.size, "cl", 0, it.bold, "TEXT", ("t%d" % it.id,)))
        elif it.type == "line":
            out.append(L(it.x1, it.y1, it.x2, it.y2, it.w, "solid", "VISIBLE", ("l%d" % it.id,)))
        elif it.type == "schedule" and model:
            out += schedule_prims(it, model)
    return out


# ------------------------------------------------------------------ tạo bộ bản vẽ tự động
def view_region(size, kind):
    l, t, r, b = frame_rect(size)
    area = (l + 2, t + 2, r - 2, b - TB_H - 2)
    cw, ch = (area[2] - area[0]) / 3.0, (area[3] - area[1]) / 2.0
    vh = ch - TITLE_H
    if kind == "axo":
        return cw, ch, area, (cw - 2 * PAD, vh - 2 * PAD, cw / 2.0, vh / 2.0)
    padl, padt = PAD, PAD
    if kind == "plan":          # chừa chỗ cho ký hiệu đường cắt (mũi tên + tên) ở bên trái và phía trên
        padl, padt = PAD + 14.0, PAD + 10.0
    aw, ah = cw - padl - DIM_SPACE, vh - padt - DIM_SPACE
    return cw, ch, area, (aw, ah, padl + aw / 2.0, padt + ah / 2.0)


def auto_sheets(project, model, size="A3", side="left"):
    kinds = ["front", "right" if side == "right" else "left", "axo", "plan"]
    secs = [{"point": model.center, "normal": (0, -1, 0)},
            {"point": model.center, "normal": (1, 0, 0) if side == "right" else (-1, 0, 0)}]
    secs += [{"point": s["point"], "normal": s["normal"]} for s in model.sections]
    for i, s in enumerate(secs):
        s["label"] = chr(65 + i) if i < 26 else "S%d" % (i + 1)
    center = model.center
    specs = [(k, None) for k in kinds] + [("section", s) for s in secs]
    tmp = [View(0, k, 0, 0, 1, center, section=s) for k, s in specs]
    dens = {}
    for kind in ("ortho", "axo"):
        need = 0.0
        for v in [v for v in tmp if (v.kind == "axo") == (kind == "axo")]:
            cw, ch, area, (aw, ah, _, _) = view_region(size, v.kind)
            a, b, c, d = G.extents(model.corners(), v.camera())
            need = max(need, (b - a) / aw, (d - c) / ah)
        dens[kind] = pick_scale(need)
    project.sheets = []
    for pi in range(0, len(tmp), 6):
        sh = Sheet("Tờ %d" % (pi // 6 + 1), size)
        sh.fields = dict(project.defaults)
        for i, v in enumerate(tmp[pi:pi + 6]):
            cw, ch, area, (aw, ah, dx, dy) = view_region(size, v.kind)
            v.id = project.new_id()
            v.den = dens["axo" if v.kind == "axo" else "ortho"]
            v.x = area[0] + (i % 3) * cw + dx
            v.y = area[1] + (i // 3) * ch + dy
            auto_dims(v, model, project)
            sh.items.append(v)
        project.sheets.append(sh)


def free_cell(sheet, model, view):
    """Đặt hình vào ô lưới còn trống đầu tiên."""
    cw, ch, area, (aw, ah, dx, dy) = view_region(sheet.size, view.kind)
    for i in range(6):
        x = area[0] + (i % 3) * cw
        y = area[1] + (i // 3) * ch
        if not any(x <= v.x < x + cw and y <= v.y < y + ch for v in sheet.views()):
            view.x, view.y = x + dx, y + dy
            return
    view.x, view.y = area[0] + (area[2] - area[0]) / 2, area[1] + (area[3] - area[1]) / 2


def best_den(size, model, view):
    _, _, _, (aw, ah, _, _) = view_region(size, view.kind)
    a, b, c, d = G.extents(model.corners(), view.camera())
    return pick_scale(max((b - a) / aw, (d - c) / ah))


# ------------------------------------------------------------------ xuất file
DASH = {"solid": None, "dash": "3,1.5", "dashdot": "8,1.5,1,1.5"}


def to_svg(prims, size):
    W, H = SIZES[size]
    o = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<svg xmlns="http://www.w3.org/2000/svg" width="%gmm" height="%gmm" viewBox="0 0 %g %g">' % (W, H, W, H),
         '<rect width="%g" height="%g" fill="#fff"/>' % (W, H),
         '<g stroke="#000" stroke-linecap="round" fill="none">']
    texts = []
    for p in prims:
        if p[0] == "I":
            _, cx, cy, w, h, path, bb, _ = p
            import base64
            import io
            im = Image.open(path).convert("RGBA").crop(bb)
            buf = io.BytesIO()
            im.save(buf, "PNG")
            o.append('<image x="%.3f" y="%.3f" width="%.3f" height="%.3f" preserveAspectRatio="none" href="data:image/png;base64,%s"/>' % (
                cx - w / 2, cy - h / 2, w, h, base64.b64encode(buf.getvalue()).decode()))
        elif p[0] == "L":
            _, x1, y1, x2, y2, w, st, layer, _ = p
            da = DASH.get(st)
            o.append('<line x1="%.3f" y1="%.3f" x2="%.3f" y2="%.3f" stroke-width="%g"%s/>' % (
                x1, y1, x2, y2, w, ' stroke-dasharray="%s"' % da if da else ""))
        else:
            _, x, y, s, size_, anc, ang, bold, layer, _ = p
            ta = {"c": "middle", "bc": "middle", "cl": "start", "cr": "end", "tl": "start"}[anc]
            db = {"c": "central", "bc": "alphabetic", "cl": "central", "cr": "central", "tl": "hanging"}[anc]
            tr = ' transform="rotate(%g %.3f %.3f)"' % (-ang, x, y) if ang else ""
            texts.append('<text x="%.3f" y="%.3f" font-size="%.2f" text-anchor="%s" dominant-baseline="%s"%s%s>%s</text>' % (
                x, y, size_ * 1.25, ta, db, ' font-weight="bold"' if bold else "", tr, escape(s)))
    o.append("</g>")
    o.append('<g font-family="Arial, Helvetica, sans-serif" fill="#000">')
    o += texts
    o.append("</g></svg>")
    return "\n".join(o)


def _dxf_text(s):
    return "".join(c if ord(c) < 128 else "\\U+%04X" % ord(c) for c in s)


def to_dxf(prims, size):
    W, H = SIZES[size]
    layers = sorted({p[7] if p[0] == "L" else p[8] for p in prims if p[0] in "LT"})
    colors = {"VISIBLE": 7, "HIDDEN": 8, "CUT": 1, "HATCH": 9, "DIM": 3, "TEXT": 7, "FRAME": 7, "SECTION": 5}
    o = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "0", "ENDSEC",
         "0", "SECTION", "2", "TABLES",
         "0", "TABLE", "2", "LTYPE", "70", "3",
         "0", "LTYPE", "2", "CONTINUOUS", "70", "0", "3", "Solid line", "72", "65", "73", "0", "40", "0.0",
         "0", "LTYPE", "2", "DASHED", "70", "0", "3", "Dashed", "72", "65", "73", "2", "40", "6.0", "49", "4.0", "49", "-2.0",
         "0", "LTYPE", "2", "DASHDOT", "70", "0", "3", "Dash dot", "72", "65", "73", "4", "40", "10.0",
         "49", "6.0", "49", "-1.5", "49", "0.0", "49", "-1.5",
         "0", "ENDTAB", "0", "TABLE", "2", "LAYER", "70", str(len(layers))]
    for ly in layers:
        o += ["0", "LAYER", "2", ly, "70", "0", "62", str(colors.get(ly, 7)), "6", "CONTINUOUS"]
    o += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    lt = {"solid": "CONTINUOUS", "dash": "DASHED", "dashdot": "DASHDOT"}
    for p in prims:
        if p[0] == "I":
            continue
        if p[0] == "L":
            _, x1, y1, x2, y2, w, st, layer, _ = p
            o += ["0", "LINE", "8", layer, "6", lt[st], "10", "%.4f" % x1, "20", "%.4f" % (H - y1), "30", "0",
                  "11", "%.4f" % x2, "21", "%.4f" % (H - y2), "31", "0"]
        else:
            _, x, y, s, size_, anc, ang, bold, layer, _ = p
            h = {"c": (1, 2), "bc": (1, 1), "cl": (0, 2), "cr": (2, 2), "tl": (0, 3)}[anc]
            o += ["0", "TEXT", "8", layer, "10", "%.4f" % x, "20", "%.4f" % (H - y), "30", "0",
                  "40", "%.3f" % size_, "1", _dxf_text(s), "50", "%g" % ang, "72", str(h[0]),
                  "11", "%.4f" % x, "21", "%.4f" % (H - y), "31", "0", "73", str(h[1])]
    o += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(o) + "\n"
