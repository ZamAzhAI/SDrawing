# -*- coding: utf-8 -*-
"""Tạo file mẫu sample.thmodel.json (một chiếc bàn) để thử app khi chưa có SketchUp."""
import json
import sys


def box(name, x0, y0, z0, dx, dy, dz):
    x1, y1, z1 = x0 + dx, y0 + dy, z0 + dz
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
         (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    ed = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
    quads = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    tris = []
    for a, b, c, d in quads:
        tris.append(list(v[a] + v[b] + v[c]))
        tris.append(list(v[a] + v[c] + v[d]))
    return {"name": name,
            "bounds": {"min": [x0, y0, z0], "max": [x1, y1, z1]},
            "edges": [list(v[i] + v[j]) for i, j in ed], "tris": tris}


parts = [box("Mặt bàn", 0, 0, 720, 1200, 600, 30)]
for i, (x, y) in enumerate([(30, 30), (1120, 30), (30, 520), (1120, 520)], 1):
    parts.append(box("Chân bàn %d" % i, x, y, 0, 50, 50, 720))
parts.append(box("Thanh giằng trước", 80, 30, 640, 1040, 20, 80))
data = {"format": "THMODEL", "version": 1, "name": "Bàn làm việc", "units": "mm",
        "bounds": {"min": [0, 0, 0], "max": [1200, 600, 750]},
        "parts": parts, "sections": []}
out = sys.argv[1] if len(sys.argv) > 1 else "sample.thmodel.json"
with open(out, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False)
print("Đã tạo", out)
