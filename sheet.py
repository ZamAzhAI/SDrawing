# -*- coding: utf-8 -*-
"""Mô hình tài liệu bản vẽ (dự án / tờ / hình chiếu / dim), dựng primitive, xuất SVG - DXF."""
import json
import math
import datetime
from xml.sax.saxutils import escape

import geometry as G

SIZES = {"A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0),
         "A1": (841.0, 594.0), "A0": (1189.0, 841.0)}
SCALES = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000]
DIM_NEAR, DIM_FAR, DIM_SPACE, PAD, TITLE_H = 7.0, 14.0, 18.0, 6.0, 10.0
TB_W, TB_H = 180.0, 42.0   # khung tên ISO 7200 (rộng tối đa 180 mm)

W_CUT, W_VIS, W_HID, W_DIM, W_HATCH = 0.7, 0.35, 0.18, 0.18, 0.13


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
    def __init__(self, p1, p2, kind="h", off=0.0, auto=False):
        self.p1, self.p2, self.kind, self.off, self.auto = tuple(p1), tuple(p2), kind, off, auto

    def to_dict(self):
        return {"p1": self.p1, "p2": self.p2, "kind": self.kind, "off": self.off, "auto": self.auto}

    @staticmethod
    def from_dict(d):
        return Dim(d["p1"], d["p2"], d["kind"], d["off"], d.get("auto", False))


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
                "auto_dims": self.auto_dims, "dims": [d.to_dict() for d in self.dims]}

    @staticmethod
    def from_dict(d):
        v = View(d["id"], d["kind"], d["x"], d["y"], d["den"], d["center"], d.get("title"), d.get("section"))
        v.hidden, v.hatch, v.auto_dims = d.get("hidden", False), d.get("hatch", True), d.get("auto_dims", True)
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
                "decimals": self.decimals, "next_id": self.next_id, "defaults": self.defaults,
                "sheets": [s.to_dict() for s in self.sheets]}

    @staticmethod
    def from_dict(d):
        p = Project()
        p.name, p.model_path = d.get("name", ""), d.get("model_path", "")
        p.decimals, p.next_id = d.get("decimals", 0), d.get("next_id", 1)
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


def auto_dims(view, model):
    """Dim tổng thể + dim chuỗi theo các chi tiết (đọc từ kích thước thật trong model SketchUp)."""
    view.dims = [d for d in view.dims if not d.auto]
    if view.kind == "axo":
        return
    cam, k = view.camera(), 1.0 / view.den
    umin, umax, vmin, vmax = G.extents(model.corners(), cam)
    us, vs = [umin, umax], [vmin, vmax]
    for p in model.parts:
        c = [(x, y, z) for x in (p.bmin[0], p.bmax[0]) for y in (p.bmin[1], p.bmax[1])
             for z in (p.bmin[2], p.bmax[2])]
        a, b, c2, d = G.extents(c, cam)
        us += [a, b]
        vs += [c2, d]
    us = [x for x in _unique_mm(us) if umin - 1e-6 <= x <= umax + 1e-6]
    vs = [x for x in _unique_mm(vs) if vmin - 1e-6 <= x <= vmax + 1e-6]
    P = lambda u, v: cam.unproject(u, v)
    yb = -vmin * k   # mép dưới hình (giấy, tương đối)
    xr = umax * k
    MIN_SEG = 6.0 / k   # bỏ đoạn dim chuỗi quá hẹp (chữ chồng nhau)
    if 2 < len(us) <= 14:
        for a, b in zip(us, us[1:]):
            if b - a >= MIN_SEG:
                view.dims.append(Dim(P(a, vmin), P(b, vmin), "h", yb + DIM_NEAR, True))
    view.dims.append(Dim(P(umin, vmin), P(umax, vmin), "h", yb + DIM_FAR, True))
    if 2 < len(vs) <= 14:
        for a, b in zip(vs, vs[1:]):
            if b - a >= MIN_SEG:
                view.dims.append(Dim(P(umax, a), P(umax, b), "v", xr + DIM_NEAR, True))
    view.dims.append(Dim(P(umax, vmin), P(umax, vmax), "v", xr + DIM_FAR, True))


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


def dim_prims(view, d, ox, oy, dec, tags):
    cam, k = view.camera(), 1.0 / view.den
    u1, v1, _ = cam.project(d.p1)
    u2, v2, _ = cam.project(d.p2)
    x1, y1, x2, y2 = ox + u1 * k, oy - v1 * k, ox + u2 * k, oy - v2 * k
    out = []
    tick = lambda x, y: L(x - 1.2, y + 1.2, x + 1.2, y - 1.2, 0.5, "solid", "DIM", tags)
    if d.kind == "h":
        yp = oy + d.off
        for x, y in ((x1, y1), (x2, y2)):
            s = 1 if yp >= y else -1
            out.append(L(x, y + s * 1.5, x, yp + s * 2.0, W_DIM, "solid", "DIM", tags))
            out.append(tick(x, yp))
        out.append(L(min(x1, x2) - 2, yp, max(x1, x2) + 2, yp, W_DIM, "solid", "DIM", tags))
        out.append(T((x1 + x2) / 2, yp - 0.8, _fmt(abs(u2 - u1), dec), 2.5, "bc", 0, False, "DIM", tags))
    elif d.kind == "v":
        xp = ox + d.off
        for x, y in ((x1, y1), (x2, y2)):
            s = 1 if xp >= x else -1
            out.append(L(x + s * 1.5, y, xp + s * 2.0, y, W_DIM, "solid", "DIM", tags))
            out.append(tick(xp, y))
        out.append(L(xp, min(y1, y2) - 2, xp, max(y1, y2) + 2, W_DIM, "solid", "DIM", tags))
        out.append(T(xp - 0.8, (y1 + y2) / 2, _fmt(abs(v2 - v1), dec), 2.5, "bc", 90, False, "DIM", tags))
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
            out.append(L(x + nx * s * 1.5, y + ny * s * 1.5, ax + nx * s * 2, ay + ny * s * 2, W_DIM, "solid", "DIM", tags))
            out.append(tick(ax, ay))
        out.append(L(a1[0] - dx / n * 2, a1[1] - dy / n * 2, a2[0] + dx / n * 2, a2[1] + dy / n * 2, W_DIM, "solid", "DIM", tags))
        ang = math.degrees(math.atan2(-dy, dx))
        if ang > 90 or ang <= -90:
            ang += 180 if ang <= -90 else -180
        r = math.radians(ang)
        up = (-math.sin(r), -math.cos(r))
        mx, my = (a1[0] + a2[0]) / 2 + up[0] * 0.8, (a1[1] + a2[1]) / 2 + up[1] * 0.8
        out.append(T(mx, my, _fmt(math.hypot(u2 - u1, v2 - v1), dec), 2.5, "bc", ang, False, "DIM", tags))
    return out


def section_marks(plan, sec, model, ox, oy):
    """Ký hiệu đường cắt trên mặt bằng."""
    k = 1.0 / plan.den
    s = sec.section
    pt, n = tuple(s["point"]), G.unit(tuple(s["normal"]))
    t = G.cross(n, (0, 0, 1))
    if G.length(t) < 1e-6:
        return []
    t = G.unit(t)
    smin = min(G.dot(G.sub(c, pt), t) for c in model.corners())
    smax = max(G.dot(G.sub(c, pt), t) for c in model.corners())
    ext = 8.0 * plan.den
    cam = plan.camera()
    pp = lambda q: (ox + cam.project(q)[0] * k, oy - cam.project(q)[1] * k)
    e1 = pp(G.add(pt, G.mul(t, smin - ext)))
    e2 = pp(G.add(pt, G.mul(t, smax + ext)))
    tg = ("v%d" % plan.id,)
    out = [L(e1[0], e1[1], e2[0], e2[1], 0.25, "dashdot", "SECTION", tg)]
    ux, uy = e2[0] - e1[0], e2[1] - e1[1]
    ul = math.hypot(ux, uy)
    if ul < 1e-6:
        return out
    ux, uy = ux / ul, uy / ul
    look = G.mul(n, -1)
    lx, ly = G.dot(look, cam.right), -G.dot(look, cam.up)
    ll = math.hypot(lx, ly) or 1.0
    lx, ly = lx / ll, ly / ll
    for (ex, ey), sg in ((e1, 1.0), (e2, -1.0)):
        out.append(L(ex, ey, ex + ux * 10 * sg, ey + uy * 10 * sg, 0.8, "solid", "SECTION", tg))
        tx, ty = ex + lx * 9, ey + ly * 9
        out.append(L(ex, ey, tx, ty, 0.8, "solid", "SECTION", tg))
        for deg in (25, -25):
            a = math.radians(deg)
            hx = math.cos(a) * -lx - math.sin(a) * -ly
            hy = math.sin(a) * -lx + math.cos(a) * -ly
            out.append(L(tx, ty, tx + hx * 2.8, ty + hy * 2.8, 0.7, "solid", "SECTION", tg))
        out.append(T(tx + lx * 4, ty + ly * 4, sec.section["label"], 5, "c", 0, True, "SECTION", tg))
    return out


def view_prims(project, sheet, view, model, renderer):
    out = []
    tg = ("v%d" % view.id,)
    ox, oy, k = view.x, view.y, 1.0 / view.den
    res = renderer.get(model, view)
    P = lambda s: (ox + s[0] * k, oy - s[1] * k, ox + s[2] * k, oy - s[3] * k)
    for s in res.visible:
        out.append(L(*P(s), W_VIS, "solid", "VISIBLE", tg))
    for s in res.hidden:
        out.append(L(*P(s), W_HID, "dash", "HIDDEN", tg))
    if view.kind == "section":
        if view.hatch:
            for s in G.hatch_lines(res.cut, 2.5 * view.den):
                out.append(L(*P(s), W_HATCH, "solid", "HATCH", tg))
        for s in res.cut:
            out.append(L(*P(s), W_CUT, "solid", "CUT", tg))
    for i, d in enumerate(view.dims):
        out += dim_prims(view, d, ox, oy, project.decimals, tg + ("d%d_%d" % (view.id, i),))
    if view.kind == "plan":
        for sec in sheet.views():
            if sec.kind == "section":
                out += section_marks(view, sec, model, ox, oy)
    umin, umax, vmin, vmax = res.extent
    ty = oy - vmin * k + (6.0 if view.kind == "axo" else DIM_FAR + 9.0)
    out.append(L(ox - 30, ty - 4.5, ox + 30, ty - 4.5, 0.5, "solid", "TEXT", tg))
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
    out += [L(l, t, r, t, 0.7, "solid", "FRAME"), L(r, t, r, b, 0.7, "solid", "FRAME"),
            L(r, b, l, b, 0.7, "solid", "FRAME"), L(l, b, l, t, 0.7, "solid", "FRAME")]
    # dấu căn giữa
    out += [L(W / 2, 0, W / 2, t + 5, 0.7, "solid", "FRAME"), L(W / 2, H, W / 2, b - 5, 0.7, "solid", "FRAME"),
            L(0, H / 2, l + 5, H / 2, 0.7, "solid", "FRAME"), L(W, H / 2, r - 5, H / 2, 0.7, "solid", "FRAME")]
    # lưới toạ độ (vùng tham chiếu), mỗi vùng khoảng 50 mm
    nx = max(2, int(round((r - l) / 50.0) / 2) * 2)
    ny = max(2, int(round((b - t) / 50.0) / 2) * 2)
    for i in range(nx + 1):
        x = l + (r - l) * i / nx
        out.append(L(x, t, x, t - 5, 0.35, "solid", "FRAME"))
        out.append(L(x, b, x, b + 5, 0.35, "solid", "FRAME"))
        if i < nx:
            xc = x + (r - l) / nx / 2
            out.append(T(xc, t - 2.5, str(i + 1), 2.5, "c", 0, False, "FRAME"))
            out.append(T(xc, b + 2.5, str(i + 1), 2.5, "c", 0, False, "FRAME"))
    for j in range(ny + 1):
        y = t + (b - t) * j / ny
        out.append(L(l, y, l - 5, y, 0.35, "solid", "FRAME"))
        out.append(L(r, y, r + 5, y, 0.35, "solid", "FRAME"))
        if j < ny:
            yc = y + (b - t) / ny / 2
            ch = chr(65 + j)
            out.append(T(l - 2.5, yc, ch, 2.5, "c", 0, False, "FRAME"))
            out.append(T(r + 2.5, yc, ch, 2.5, "c", 0, False, "FRAME"))
    # khung tên ISO 7200
    x0, y0 = r - TB_W, b - TB_H
    f = sheet.fields
    out += [L(x0, y0, r, y0, 0.7, "solid", "FRAME"), L(x0, y0, x0, b, 0.7, "solid", "FRAME")]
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
        out.append(L(x0 + cx, y0 + cy, x0 + cx + cw, y0 + cy, 0.35, "solid", "FRAME"))
        out.append(L(x0 + cx, y0 + cy, x0 + cx, y0 + cy + ch_, 0.35, "solid", "FRAME"))
        out.append(T(x0 + cx + 1, y0 + cy + 1.8, label, 1.8, "cl", 0, False, "FRAME"))
        out.append(T(x0 + cx + cw / 2, y0 + cy + ch_ * 0.65, val, size, "c", 0, bold, "FRAME"))
    out.append(L(x0, b, r, b, 0.7, "solid", "FRAME"))
    # ký hiệu hình chiếu góc thứ nhất (ISO 5456-2)
    sx, sy = x0 - 36, b - 13
    out += [L(sx, sy + 2, sx + 10, sy + 4, 0.35, "solid", "FRAME"), L(sx, sy + 10, sx + 10, sy + 8, 0.35, "solid", "FRAME"),
            L(sx, sy + 2, sx, sy + 10, 0.35, "solid", "FRAME"), L(sx + 10, sy + 4, sx + 10, sy + 8, 0.35, "solid", "FRAME")]
    for rad in (4.0, 2.0):
        pts = [(sx + 24 + rad * math.cos(a * math.pi / 12), sy + 6 + rad * math.sin(a * math.pi / 12)) for a in range(25)]
        out += [L(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], 0.35, "solid", "FRAME") for i in range(24)]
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
    aw, ah = cw - PAD - DIM_SPACE, vh - PAD - DIM_SPACE
    return cw, ch, area, (aw, ah, PAD + aw / 2.0, PAD + ah / 2.0)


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
        sel = [v for v in tmp if (v.kind == "axo") == (kind == "axo")]
        cw, ch, area, (aw, ah, _, _) = view_region(size, "axo" if kind == "axo" else "x")
        need = 0.0
        for v in sel:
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
            auto_dims(v, model)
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
        if p[0] == "L":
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
    layers = sorted({p[7] if p[0] == "L" else p[8] for p in prims})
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
