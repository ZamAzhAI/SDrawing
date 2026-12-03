# -*- coding: utf-8 -*-
"""Xuất PDF vector (không cần thư viện ngoài, chỉ cần Pillow khi có ảnh phối cảnh).
Nhúng font TrueType (Arial trên Windows) nên hiển thị đủ tiếng Việt."""
import os
import struct
import sys
import zlib

K = 72.0 / 25.4
DASH = {"dash": (3.0, 1.5), "dashdot": (8.0, 1.5, 1.0, 1.5)}


def find_fonts():
    """Trả về (đường dẫn font thường, font đậm)."""
    cands = [
        ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
        ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ("/usr/share/fonts/truetype/msttcorefonts/Arial.ttf", "/usr/share/fonts/truetype/msttcorefonts/Arial_Bold.ttf"),
        ("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for reg, bold in cands:
        if os.path.exists(reg):
            return reg, (bold if os.path.exists(bold) else reg)
    raise RuntimeError("Không tìm thấy font TrueType (Arial) để nhúng vào PDF.")


class TTF:
    def __init__(self, path):
        self.path = path
        self.data = d = open(path, "rb").read()
        if d[:4] == b"ttcf":
            raise RuntimeError("Font .ttc chưa được hỗ trợ: %s" % path)
        n = struct.unpack(">H", d[4:6])[0]
        self.t = {}
        for i in range(n):
            tag, _cs, off, ln = struct.unpack(">4sIII", d[12 + 16 * i:28 + 16 * i])
            self.t[tag.decode("latin1")] = (off, ln)
        h = self.t["head"][0]
        self.upm = struct.unpack(">H", d[h + 18:h + 20])[0]
        self.bbox = struct.unpack(">4h", d[h + 36:h + 44])
        hh = self.t["hhea"][0]
        self.ascent, self.descent = struct.unpack(">2h", d[hh + 4:hh + 8])
        nhm = struct.unpack(">H", d[hh + 34:hh + 36])[0]
        hm = self.t["hmtx"][0]
        self.adv = [struct.unpack(">H", d[hm + 4 * i:hm + 4 * i + 2])[0] for i in range(nhm)]
        self._cmap = self._find_cmap()
        self._cache = {}
        self.used = {}      # gid -> độ rộng (đơn vị 1/1000 em)

    def _find_cmap(self):
        d = self.data
        off = self.t["cmap"][0]
        n = struct.unpack(">H", d[off + 2:off + 4])[0]
        best = None
        for i in range(n):
            pid, eid, so = struct.unpack(">HHI", d[off + 4 + 8 * i:off + 12 + 8 * i])
            fmt = struct.unpack(">H", d[off + so:off + so + 2])[0]
            rank = {(3, 10): 3, (3, 1): 2, (0, 3): 1, (0, 4): 1}.get((pid, eid), 0)
            if fmt in (4, 12) and rank and (best is None or rank > best[0]):
                best = (rank, off + so, fmt)
        if not best:
            raise RuntimeError("Font không có bảng cmap Unicode: %s" % self.path)
        return best[1], best[2]

    def gid(self, ch):
        c = ord(ch)
        if c in self._cache:
            return self._cache[c]
        d = self.data
        off, fmt = self._cmap
        g = 0
        if fmt == 4:
            seg = struct.unpack(">H", d[off + 6:off + 8])[0] // 2
            end = off + 14
            start = end + seg * 2 + 2
            delta = start + seg * 2
            ro = delta + seg * 2
            for i in range(seg):
                e = struct.unpack(">H", d[end + 2 * i:end + 2 * i + 2])[0]
                if c <= e:
                    s = struct.unpack(">H", d[start + 2 * i:start + 2 * i + 2])[0]
                    if c >= s:
                        dl = struct.unpack(">H", d[delta + 2 * i:delta + 2 * i + 2])[0]
                        r = struct.unpack(">H", d[ro + 2 * i:ro + 2 * i + 2])[0]
                        if r == 0:
                            g = (c + dl) & 0xFFFF
                        else:
                            a = ro + 2 * i + r + 2 * (c - s)
                            g0 = struct.unpack(">H", d[a:a + 2])[0]
                            g = (g0 + dl) & 0xFFFF if g0 else 0
                    break
        else:
            ng = struct.unpack(">I", d[off + 12:off + 16])[0]
            for i in range(ng):
                s, e, sg = struct.unpack(">III", d[off + 16 + 12 * i:off + 28 + 12 * i])
                if s <= c <= e:
                    g = sg + c - s
                    break
        self._cache[c] = g
        return g

    def width1000(self, gid):
        a = self.adv[gid] if gid < len(self.adv) else self.adv[-1]
        return a * 1000.0 / self.upm

    def encode(self, s):
        """-> (chuỗi hex glyph, độ rộng theo 1/1000 em)"""
        hx, w = [], 0.0
        for ch in s:
            g = self.gid(ch)
            wd = self.width1000(g)
            self.used[g] = wd
            hx.append("%04X" % g)
            w += wd
        return "".join(hx), w


class _Doc:
    def __init__(self):
        self.objs = []

    def reserve(self):
        self.objs.append(None)
        return len(self.objs)

    def put(self, num, body):
        self.objs[num - 1] = body if isinstance(body, bytes) else body.encode("latin1")

    def add(self, body):
        n = self.reserve()
        self.put(n, body)
        return n

    def stream(self, header, data, compress=True):
        if compress:
            data = zlib.compress(data, 6)
            header += " /Filter /FlateDecode"
        return ("<< %s /Length %d >>\nstream\n" % (header, len(data))).encode("latin1") + data + b"\nendstream"

    def save(self, path, root):
        out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, o in enumerate(self.objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        x = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(self.objs) + 1)
        for o in offs:
            out += b"%010d 00000 n \n" % o
        out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(self.objs) + 1, root, x)
        with open(path, "wb") as f:
            f.write(out)


def _text_op(p, H, fonts):
    _, x, y, s, size, anc, ang, bold, layer, _ = p
    if not s:
        return ""
    f = fonts[1 if bold else 0]
    fs = size * 1.25 * K                       # cùng cỡ chữ với bản SVG
    hx, w1000 = f["ttf"].encode(s)
    w = w1000 * fs / 1000.0
    ax = {"c": 0.5, "bc": 0.5, "cl": 0.0, "cr": 1.0, "tl": 0.0}[anc]
    cap = 0.716 * fs
    vs = {"c": cap / 2.0, "bc": 0.0, "cl": cap / 2.0, "cr": cap / 2.0, "tl": cap}[anc]
    px, py = x * K, (H - y) * K
    import math
    r = math.radians(ang)
    lx, ly = -w * ax, -vs
    ox = px + math.cos(r) * lx - math.sin(r) * ly
    oy = py + math.sin(r) * lx + math.cos(r) * ly
    return "BT /%s %.3f Tf %.5f %.5f %.5f %.5f %.3f %.3f Tm <%s> Tj ET\n" % (
        f["name"], fs, math.cos(r), math.sin(r), -math.sin(r), math.cos(r), ox, oy, hx)


def to_pdf(pages, path, sizes):
    """pages: [prims, ...]; sizes: [(W_mm, H_mm), ...]. Ghi file PDF."""
    doc = _Doc()
    reg, bold = find_fonts()
    fonts = []
    for i, fp in enumerate((reg, bold)):
        if i == 1 and bold == reg:
            fonts.append(fonts[0])
            continue
        fonts.append({"ttf": TTF(fp), "name": "F%d" % (i + 1), "obj": doc.reserve()})
    catalog, pages_obj = doc.reserve(), doc.reserve()
    page_objs = []
    for prims, (W, H) in zip(pages, sizes):
        ops, state, xobjs = [], (None, None), {}
        ops.append("1 J 1 j 0 G\n")
        for p in prims:
            if p[0] == "L":
                _, x1, y1, x2, y2, w, st, layer, _t = p
                if (w, st) != state:
                    d = DASH.get(st)
                    ops.append("%.4f w %s 0 d\n" % (w * K, "[%s]" % " ".join("%.3f" % (v * K) for v in d) if d else "[]"))
                    state = (w, st)
                ops.append("%.3f %.3f m %.3f %.3f l S\n" % (x1 * K, (H - y1) * K, x2 * K, (H - y2) * K))
            elif p[0] == "T":
                ops.append(_text_op(p, H, fonts))
            elif p[0] == "I":
                _, cx, cy, w, h, ipath, bb, _t = p
                try:
                    from PIL import Image
                    im = Image.open(ipath).convert("RGBA").crop(bb)
                    if im.size[0] > 3200:
                        r = 3200.0 / im.size[0]
                        im = im.resize((3200, max(1, int(im.size[1] * r))))
                    alpha = im.split()[3]
                    sm = doc.add(doc.stream("/Type /XObject /Subtype /Image /Width %d /Height %d "
                                            "/ColorSpace /DeviceGray /BitsPerComponent 8" % im.size, alpha.tobytes()))
                    n = doc.add(doc.stream("/Type /XObject /Subtype /Image /Width %d /Height %d "
                                           "/ColorSpace /DeviceRGB /BitsPerComponent 8 /SMask %d 0 R" % (im.size + (sm,)),
                                           im.convert("RGB").tobytes()))
                    name = "Im%d" % (len(xobjs) + 1)
                    xobjs[name] = n
                    ops.append("q %.3f 0 0 %.3f %.3f %.3f cm /%s Do Q\n" % (
                        w * K, h * K, (cx - w / 2) * K, (H - cy - h / 2) * K, name))
                    state = (None, None)
                except Exception as ex:  # noqa
                    print("[THDraft] bỏ qua ảnh trong PDF:", ex)
        content = doc.add(doc.stream("", "".join(ops).encode("latin1")))
        res = "/Font << %s >>" % " ".join("/%s %d 0 R" % (f["name"], f["obj"]) for f in {id(f): f for f in fonts}.values())
        if xobjs:
            res += " /XObject << %s >>" % " ".join("/%s %d 0 R" % (k, v) for k, v in xobjs.items())
        page = doc.add("<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.3f %.3f] /Resources << %s >> /Contents %d 0 R >>" % (
            pages_obj, W * K, H * K, res, content))
        page_objs.append(page)
    # font objects (sau khi đã biết glyph nào được dùng)
    for f in {id(f): f for f in fonts}.values():
        t = f["ttf"]
        ff = doc.add(doc.stream("/Length1 %d" % len(t.data), t.data))
        sc = 1000.0 / t.upm
        desc = doc.add("<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%d %d %d %d] /ItalicAngle 0 "
                       "/Ascent %d /Descent %d /CapHeight %d /StemV 80 /FontFile2 %d 0 R >>" % (
                           f["name"] + "Arial", t.bbox[0] * sc, t.bbox[1] * sc, t.bbox[2] * sc, t.bbox[3] * sc,
                           t.ascent * sc, t.descent * sc, 716, ff))
        wl = " ".join("%d [%.1f]" % (g, w) for g, w in sorted(t.used.items()))
        cid = doc.add("<< /Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) "
                      "/Ordering (Identity) /Supplement 0 >> /FontDescriptor %d 0 R /DW 1000 /W [%s] "
                      "/CIDToGIDMap /Identity >>" % (f["name"] + "Arial", desc, wl))
        doc.put(f["obj"], "<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [%d 0 R] >>" % (
            f["name"] + "Arial", cid))
    doc.put(pages_obj, "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join("%d 0 R" % p for p in page_objs), len(page_objs)))
    doc.put(catalog, "<< /Type /Catalog /Pages %d 0 R >>" % pages_obj)
    doc.save(path, catalog)
