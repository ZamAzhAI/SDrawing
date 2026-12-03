# -*- coding: utf-8 -*-
"""TH Draft - ứng dụng biên tập bản vẽ kỹ thuật (bản rút gọn kiểu Revit) liên kết với SketchUp."""
import json
import math
import os
import re
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import geometry as G
import sheet as S

LINK_DIR = os.path.join(os.path.expanduser("~"), "THDraft")
LIVE = os.path.join(LINK_DIR, "live.thmodel.json")
REQUEST = os.path.join(LINK_DIR, "request.flag")
APP_INFO = os.path.join(LINK_DIR, "app.txt")

TOOLS = [("select", "Chọn / Di chuyển"), ("dimh", "Dim ngang"), ("dimv", "Dim đứng"),
         ("dima", "Dim song song"), ("section", "Mặt cắt (click 2 điểm trên mặt bằng)"),
         ("text", "Chữ"), ("line", "Đường")]
SNAP_MM = 4.0


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TH Draft - Bản vẽ kỹ thuật")
        self.geometry("1380x860")
        self.project = S.Project()
        self.sheet = self.project.sheets[0]
        self.model = None
        self.renderer = S.Renderer()
        self.path = None
        self.zoom, self.pan = 2.0, (40.0, 40.0)
        self.tool = tk.StringVar(value="select")
        self.sel = None            # ('v',id) | ('d',vid,idx) | ('t',id) | ('l',id) | ('s',id)
        self.drag = None
        self.tmp = None            # trạng thái công cụ nhiều bước
        self.undo = []
        self.live_mtime = 0.0
        self.lw_boost = 4.0       # phóng độ dày nét khi xem trên màn hình (không ảnh hưởng bản in)
        self.auto_update = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Sẵn sàng. Mở dữ liệu SketchUp để bắt đầu.")
        self._build_ui()
        self._write_app_info()
        self.after(300, self.fit)
        self.after(1000, self.poll_link)

    # ------------------------------------------------------------ giao diện
    def _build_ui(self):
        m = tk.Menu(self)
        f = tk.Menu(m, tearoff=0)
        f.add_command(label="Mở dữ liệu SketchUp (.thmodel.json)…", command=self.open_model)
        f.add_command(label="Mở dự án (.thdraft)…", command=self.open_project, accelerator="Ctrl+O")
        f.add_command(label="Lưu", command=self.save, accelerator="Ctrl+S")
        f.add_command(label="Lưu thành…", command=lambda: self.save(True))
        f.add_separator()
        f.add_command(label="Xuất SVG – tờ hiện tại…", command=lambda: self.export("svg", False))
        f.add_command(label="Xuất SVG – tất cả các tờ…", command=lambda: self.export("svg", True))
        f.add_command(label="Xuất DXF – tờ hiện tại…", command=lambda: self.export("dxf", False))
        f.add_command(label="Xuất DXF – tất cả các tờ…", command=lambda: self.export("dxf", True))
        f.add_separator()
        f.add_command(label="Thoát", command=self.destroy)
        m.add_cascade(label="Tệp", menu=f)
        b = tk.Menu(m, tearoff=0)
        for sz in ("A3", "A4", "A2", "A1"):
            b.add_command(label="Tạo bộ bản vẽ tự động – khổ %s" % sz, command=lambda s=sz: self.auto_set(s))
        b.add_separator()
        b.add_command(label="Thêm tờ mới", command=self.add_sheet)
        b.add_command(label="Xóa tờ hiện tại", command=self.del_sheet)
        b.add_command(label="Chèn bảng kê chi tiết (kích thước từ SketchUp)", command=self.add_schedule)
        b.add_command(label="Đổi số lẻ của dim (0 ↔ 1)", command=self.toggle_decimals)
        b.add_command(label="Cài đặt độ dày nét / hatch…", command=self.weights_dialog)
        m.add_cascade(label="Bản vẽ", menu=b)
        k = tk.Menu(m, tearoff=0)
        k.add_checkbutton(label="Tự cập nhật khi SketchUp gửi dữ liệu mới", variable=self.auto_update)
        k.add_command(label="Yêu cầu SketchUp xuất lại", command=self.request_export)
        k.add_command(label="Nạp lại dữ liệu liên kết", command=lambda: self.load_model(LIVE, True))
        m.add_cascade(label="Kết nối SketchUp", menu=k)
        self.config(menu=m)

        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x")
        for key, label in TOOLS:
            tk.Radiobutton(bar, text=label.split(" (")[0], value=key, variable=self.tool, indicatoron=False,
                           padx=8, pady=3, command=self.on_tool).pack(side="left", padx=1, pady=2)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=6)
        self.kind_var = tk.StringVar(value="front")
        ttk.Combobox(bar, width=22, state="readonly", textvariable=self.kind_var,
                     values=["front", "back", "left", "right", "plan", "axo"]).pack(side="left")
        ttk.Button(bar, text="Thêm hình chiếu", command=self.add_view).pack(side="left", padx=4)
        ttk.Button(bar, text="Vừa màn hình (F)", command=self.fit).pack(side="left", padx=4)
        ttk.Button(bar, text="Hoàn tác (Ctrl+Z)", command=self.do_undo).pack(side="left", padx=4)

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, width=260)
        self.tree = ttk.Treeview(left, show="tree")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_tree)
        body.add(left, weight=0)
        self.cv = tk.Canvas(body, bg="#8a8f98", highlightthickness=0)
        body.add(self.cv, weight=1)
        self.props = ttk.Frame(body, width=290, padding=6)
        body.add(self.props, weight=0)
        ttk.Label(self, textvariable=self.status, anchor="w", relief="sunken").pack(side="bottom", fill="x")

        cv = self.cv
        cv.bind("<Button-1>", self.on_press)
        cv.bind("<B1-Motion>", self.on_drag)
        cv.bind("<ButtonRelease-1>", self.on_release)
        cv.bind("<Motion>", self.on_move)
        for b in ("<Button-2>", "<Button-3>"):
            cv.bind(b, self.pan_start)
        for b in ("<B2-Motion>", "<B3-Motion>"):
            cv.bind(b, self.pan_move)
        cv.bind("<MouseWheel>", lambda e: self.zoom_at(e.x, e.y, 1.15 if e.delta > 0 else 1 / 1.15))
        cv.bind("<Button-4>", lambda e: self.zoom_at(e.x, e.y, 1.15))
        cv.bind("<Button-5>", lambda e: self.zoom_at(e.x, e.y, 1 / 1.15))
        cv.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Delete>", lambda e: self.delete_sel())
        self.bind("<BackSpace>", lambda e: self.delete_sel())
        self.bind("<Escape>", lambda e: self.set_tool("select"))
        self.bind("<Control-z>", lambda e: self.do_undo())
        self.bind("<Control-s>", lambda e: self.save())
        self.bind("<Control-o>", lambda e: self.open_project())
        self.bind("f", lambda e: self.fit() if isinstance(e.widget, tk.Canvas) or e.widget is self else None)
        self.refresh_tree()
        self.show_props()

    def say(self, s):
        self.status.set(s)

    def set_tool(self, t):
        self.tool.set(t)
        self.on_tool()

    def on_tool(self):
        self.tmp = None
        self.cv.delete("tmp")
        hints = {"select": "Click chọn, kéo để di chuyển hình/dim/chữ.",
                 "dimh": "Dim ngang: click 2 điểm bắt dính trên cùng một hình chiếu.",
                 "dimv": "Dim đứng: click 2 điểm bắt dính trên cùng một hình chiếu.",
                 "dima": "Dim song song: click 2 điểm bắt dính trên cùng một hình chiếu.",
                 "section": "Mặt cắt: click 2 điểm trên MẶT BẰNG (hướng nhìn nằm bên trái chiều vẽ).",
                 "text": "Click vị trí đặt chữ.", "line": "Click 2 điểm để vẽ đường."}
        self.say(hints[self.tool.get()])

    # ------------------------------------------------------------ toạ độ
    def to_px(self, x, y):
        return self.pan[0] + x * self.zoom, self.pan[1] + y * self.zoom

    def to_paper(self, px, py):
        return (px - self.pan[0]) / self.zoom, (py - self.pan[1]) / self.zoom

    def fit(self):
        W, H = S.SIZES[self.sheet.size]
        cw, ch = max(self.cv.winfo_width(), 200), max(self.cv.winfo_height(), 200)
        self.zoom = min(cw / (W + 20), ch / (H + 20))
        self.pan = ((cw - W * self.zoom) / 2, (ch - H * self.zoom) / 2)
        self.redraw()

    def zoom_at(self, px, py, f):
        x, y = self.to_paper(px, py)
        self.zoom = max(0.3, min(40.0, self.zoom * f))
        self.pan = (px - x * self.zoom, py - y * self.zoom)
        self.redraw()

    def pan_start(self, e):
        self._pan0 = (e.x, e.y, self.pan)

    def pan_move(self, e):
        x0, y0, p0 = self._pan0
        self.pan = (p0[0] + e.x - x0, p0[1] + e.y - y0)
        self.redraw()

    # ------------------------------------------------------------ vẽ
    def redraw(self):
        cv = self.cv
        cv.delete("all")
        W, H = S.SIZES[self.sheet.size]
        x0, y0 = self.to_px(0, 0)
        x1, y1 = self.to_px(W, H)
        cv.create_rectangle(x0 + 4, y0 + 4, x1 + 4, y1 + 4, fill="#555", outline="")
        cv.create_rectangle(x0, y0, x1, y1, fill="white", outline="")
        try:
            prims = S.render_sheet(self.project, self.sheet, self.model, self.renderer)
        except Exception as ex:  # noqa
            self.say("Lỗi dựng bản vẽ: %s" % ex)
            return
        z = self.zoom
        for p in prims:
            if p[0] == "L":
                _, ax, ay, bx, by, w, st, layer, tags = p
                a, b = self.to_px(ax, ay), self.to_px(bx, by)
                dash = {"solid": None, "dash": (int(3 * z), int(1.5 * z) + 1),
                        "dashdot": (int(8 * z), int(1.5 * z) + 1, 2, int(1.5 * z) + 1)}[st]
                kw = {"dash": dash} if dash else {}
                cv.create_line(a[0], a[1], b[0], b[1], width=max(1.0, w * z * self.lw_boost), capstyle="round", tags=tags, **kw)
            else:
                _, x, y, s, size, anc, ang, bold, layer, tags = p
                px, py = self.to_px(x, y)
                tk_anchor = {"c": "center", "bc": "s", "cl": "w", "cr": "e", "tl": "nw"}[anc]
                font = ("Arial", -max(5, int(size * 1.15 * z)), "bold" if bold else "normal")
                kw = {"angle": ang} if ang else {}
                try:
                    cv.create_text(px, py, text=s, anchor=tk_anchor, font=font, tags=tags, **kw)
                except tk.TclError:
                    cv.create_text(px, py, text=s, anchor=tk_anchor, font=font, tags=tags)
        self.draw_selection()

    def sel_tag(self):
        s = self.sel
        if not s:
            return None
        if s[0] == "d":
            return "d%d_%d" % (s[1], s[2])
        return {"v": "v%d", "t": "t%d", "l": "l%d", "s": "s%d", "k": "k%d"}[s[0]] % s[1]

    def draw_selection(self):
        tag = self.sel_tag()
        if tag:
            bb = self.cv.bbox(tag)
            if bb:
                self.cv.create_rectangle(bb[0] - 4, bb[1] - 4, bb[2] + 4, bb[3] + 4, outline="#1e66f5",
                                         dash=(4, 3), width=2, tags="selbox")

    # ------------------------------------------------------------ tìm đối tượng
    def find_item(self, id_):
        for it in self.sheet.items:
            if it.id == id_:
                return it
        return None

    def hit(self, px, py):
        for cid in reversed(self.cv.find_overlapping(px - 4, py - 4, px + 4, py + 4)):
            tags = self.cv.gettags(cid)
            for t in tags:
                m = re.fullmatch(r"d(\d+)_(\d+)", t)
                if m:
                    return ("d", int(m.group(1)), int(m.group(2)))
            for t in tags:
                m = re.fullmatch(r"k(\d+)", t)
                if m:
                    return ("k", int(m.group(1)))
            for t in tags:
                m = re.fullmatch(r"([vtls])(\d+)", t)
                if m:
                    return (m.group(1), int(m.group(2)))
        for v in self.sheet.views():
            bb = self.cv.bbox("v%d" % v.id)
            if bb and bb[0] <= px <= bb[2] and bb[1] <= py <= bb[3]:
                return ("v", v.id)
        return None

    def view_at(self, px, py, kind=None):
        for v in self.sheet.views():
            bb = self.cv.bbox("v%d" % v.id)
            if bb and bb[0] - 10 <= px <= bb[2] + 10 and bb[1] - 10 <= py <= bb[3] + 10:
                if kind is None or v.kind == kind:
                    return v
        return None

    def snap(self, px, py):
        """Điểm bắt dính gần nhất (đỉnh nhìn thấy) -> (view, x_giấy, y_giấy, điểm 3D)."""
        if not self.model:
            return None
        X, Y = self.to_paper(px, py)
        best = None
        for v in self.sheet.views():
            k = 1.0 / v.den
            for u, w, p3 in self.renderer.get(self.model, v).snaps:
                x, y = v.x + u * k, v.y - w * k
                d = math.hypot(x - X, y - Y)
                if d * 1.0 < SNAP_MM and (best is None or d < best[0]):
                    best = (d, v, x, y, p3)
        return best[1:] if best else None

    # ------------------------------------------------------------ chuột
    def on_move(self, e):
        t = self.tool.get()
        self.cv.delete("tmp")
        if t in ("dimh", "dimv", "dima"):
            s = self.snap(e.x, e.y)
            if s:
                a = self.to_px(s[1], s[2])
                self.cv.create_oval(a[0] - 5, a[1] - 5, a[0] + 5, a[1] + 5, outline="#e11", width=2, tags="tmp")
            if self.tmp and s:
                a = self.to_px(self.tmp["x"], self.tmp["y"])
                self.cv.create_line(a[0], a[1], self.to_px(s[1], s[2])[0], self.to_px(s[1], s[2])[1],
                                    fill="#e11", dash=(4, 3), tags="tmp")
        elif t in ("section", "line") and self.tmp:
            a = self.to_px(self.tmp["x"], self.tmp["y"])
            self.cv.create_line(a[0], a[1], e.x, e.y, fill="#e11", dash=(4, 3), tags="tmp")

    def on_press(self, e):
        t = self.tool.get()
        X, Y = self.to_paper(e.x, e.y)
        self.cv.focus_set()
        if t == "select":
            self.sel = self.hit(e.x, e.y)
            self.show_props()
            self.redraw()
            if self.sel:
                self.push_undo()
                self.drag = {"sel": self.sel, "x": X, "y": Y, "tx": 0.0, "ty": 0.0, "px": e.x, "py": e.y}
        elif t in ("dimh", "dimv", "dima"):
            s = self.snap(e.x, e.y)
            if not s:
                return self.say("Không bắt được điểm - đưa chuột gần đỉnh của hình chiếu.")
            if not self.tmp:
                self.tmp = {"view": s[0], "x": s[1], "y": s[2], "p": s[3]}
                return self.say("Chọn điểm thứ hai.")
            if s[0] is not self.tmp["view"]:
                return self.say("Hai điểm phải thuộc cùng một hình chiếu.")
            self.push_undo()
            v, kind = s[0], {"dimh": "h", "dimv": "v", "dima": "a"}[t]
            xa, ya, xb, yb = self.tmp["x"], self.tmp["y"], s[1], s[2]
            off = {"h": max(ya, yb) - v.y + 8, "v": max(xa, xb) - v.x + 8, "a": 8.0}[kind]
            v.dims.append(S.Dim(self.tmp["p"], s[3], kind, off, False))
            self.tmp = None
            self.sel = ("d", v.id, len(v.dims) - 1)
            self.show_props()
            self.redraw()
        elif t == "section":
            v = self.view_at(e.x, e.y, "plan")
            if not v:
                return self.say("Hãy click trên một hình MẶT BẰNG.")
            cam, k = v.camera(), 1.0 / v.den
            p = cam.unproject((X - v.x) / k, -(Y - v.y) / k, 0.0)
            p = (p[0], p[1], v.center[2])
            if not self.tmp:
                self.tmp = {"view": v, "x": X, "y": Y, "p": p}
                return self.say("Click điểm cuối của đường cắt.")
            self.push_undo()
            p1 = self.tmp["p"]
            n = G.unit(G.cross(G.sub(p, p1), (0, 0, 1)))
            used = {x.section["label"] for sh in self.project.sheets for x in sh.views() if x.kind == "section"}
            label = next(chr(c) for c in range(65, 91) if chr(c) not in used)
            nv = S.View(self.project.new_id(), "section", 0, 0, v.den, v.center,
                        section={"point": list(p1), "normal": list(n), "label": label})
            S.free_cell(self.sheet, self.model, nv)
            S.auto_dims(nv, self.model)
            self.sheet.items.append(nv)
            self.tmp = None
            self.sel = ("v", nv.id)
            self.say("Đã thêm mặt cắt %s-%s và đưa vào bản vẽ." % (label, label))
            self.show_props()
            self.redraw()
        elif t == "text":
            s = simpledialog.askstring("Chữ ghi chú", "Nội dung:", parent=self)
            if s:
                self.push_undo()
                it = S.Text(self.project.new_id(), X, Y, s)
                self.sheet.items.append(it)
                self.sel = ("t", it.id)
                self.show_props()
                self.redraw()
        elif t == "line":
            if not self.tmp:
                self.tmp = {"x": X, "y": Y}
            else:
                self.push_undo()
                self.sheet.items.append(S.Line(self.project.new_id(), self.tmp["x"], self.tmp["y"], X, Y))
                self.tmp = None
                self.redraw()

    def on_drag(self, e):
        d = self.drag
        if not d:
            return
        X, Y = self.to_paper(e.x, e.y)
        s = d["sel"]
        if s[0] == "d":
            v = self.find_item(s[1])
            dm = v.dims[s[2]]
            if dm.kind == "h":
                dm.off = Y - v.y
            elif dm.kind == "v":
                dm.off = X - v.x
            else:
                cam, k = v.camera(), 1.0 / v.den
                a, b = cam.project(dm.p1), cam.project(dm.p2)
                dx, dy = (b[0] - a[0]) * k, -(b[1] - a[1]) * k
                n = math.hypot(dx, dy) or 1.0
                px, py = v.x + a[0] * k, v.y - a[1] * k
                dm.off = (-dy / n) * (X - px) + (dx / n) * (Y - py)
            self.redraw()
        else:
            dx, dy = (e.x - d["px"]), (e.y - d["py"])
            tag = self.sel_tag()
            self.cv.move(tag, dx, dy)
            self.cv.move("selbox", dx, dy)
            d["tx"] += dx / self.zoom
            d["ty"] += dy / self.zoom
            d["px"], d["py"] = e.x, e.y

    def on_release(self, e):
        d = self.drag
        self.drag = None
        if not d or d["sel"][0] == "d":
            return
        it = self.find_item(d["sel"][1])
        if it is None:
            return
        if d["sel"][0] == "k":
            plan = next((v for v in self.sheet.views() if v.kind == "plan"), None)
            if plan:
                n = G.unit(tuple(it.section["normal"]))
                dm = (d["tx"] * plan.den) * n[0] + (-d["ty"] * plan.den) * n[1]
                it.section["point"] = list(G.add(tuple(it.section["point"]), G.mul(n, dm)))
                if it.auto_dims and self.model:
                    S.auto_dims(it, self.model)
            self.redraw()
            return
        if it.type == "line":
            it.x1 += d["tx"]; it.x2 += d["tx"]; it.y1 += d["ty"]; it.y2 += d["ty"]
        else:
            it.x += d["tx"]
            it.y += d["ty"]
        self.redraw()

    # ------------------------------------------------------------ undo
    def push_undo(self):
        self.undo.append((json.dumps(self.project.to_dict()), self.project.sheets.index(self.sheet)))
        self.undo = self.undo[-40:]

    def do_undo(self):
        if not self.undo:
            return self.say("Không còn gì để hoàn tác.")
        snap, idx = self.undo.pop()
        self.project = S.Project.from_dict(json.loads(snap))
        self.sheet = self.project.sheets[min(idx, len(self.project.sheets) - 1)]
        self.sel = None
        self.refresh_tree()
        self.show_props()
        self.redraw()

    # ------------------------------------------------------------ nội dung dự án
    def need_model(self):
        if not self.model:
            messagebox.showinfo("TH Draft", "Chưa có dữ liệu SketchUp. Hãy mở file .thmodel.json "
                                            "hoặc bấm 'Gửi sang TH Draft' trong SketchUp.")
            return False
        return True

    def auto_set(self, size):
        if not self.need_model():
            return
        if any(s.items for s in self.project.sheets) and not messagebox.askyesno(
                "TH Draft", "Việc này sẽ thay thế toàn bộ các tờ hiện có. Tiếp tục?"):
            return
        self.push_undo()
        S.auto_sheets(self.project, self.model, size)
        self.sheet = self.project.sheets[0]
        self.sel = None
        self.refresh_tree()
        self.show_props()
        self.fit()
        self.say("Đã tạo %d tờ bản vẽ khổ %s." % (len(self.project.sheets), size))

    def add_view(self):
        if not self.need_model():
            return
        self.push_undo()
        v = S.View(self.project.new_id(), self.kind_var.get(), 0, 0, 1, self.model.center)
        v.den = S.best_den(self.sheet.size, self.model, v)
        S.free_cell(self.sheet, self.model, v)
        S.auto_dims(v, self.model)
        self.sheet.items.append(v)
        self.sel = ("v", v.id)
        self.show_props()
        self.redraw()

    def add_sheet(self):
        self.push_undo()
        sh = S.Sheet("Tờ %d" % (len(self.project.sheets) + 1), self.sheet.size)
        sh.fields = dict(self.project.defaults)
        self.project.sheets.append(sh)
        self.sheet = sh
        self.refresh_tree()
        self.show_props()
        self.fit()

    def del_sheet(self):
        if len(self.project.sheets) < 2:
            return self.say("Phải còn ít nhất một tờ.")
        self.push_undo()
        self.project.sheets.remove(self.sheet)
        self.sheet = self.project.sheets[0]
        self.refresh_tree()
        self.show_props()
        self.fit()

    def add_schedule(self):
        if not self.need_model():
            return
        self.push_undo()
        l, t, r, b = S.frame_rect(self.sheet.size)
        it = S.Schedule(self.project.new_id(), l + 6, b - S.TB_H - 70)
        self.sheet.items.append(it)
        self.sel = ("s", it.id)
        self.redraw()

    def toggle_decimals(self):
        self.project.decimals = 1 - self.project.decimals
        self.redraw()

    def delete_sel(self, force=False):
        if not self.sel:
            return
        if not force and not isinstance(self.focus_get(), (tk.Canvas, tk.Tk)):
            return
        self.push_undo()
        s = self.sel
        if s[0] == "d":
            v = self.find_item(s[1])
            del v.dims[s[2]]
        else:
            self.sheet.items = [i for i in self.sheet.items if i.id != s[1]]
        self.sel = None
        self.show_props()
        self.redraw()

    # ------------------------------------------------------------ cây dự án
    def refresh_tree(self):
        t = self.tree
        t.delete(*t.get_children())
        root = t.insert("", "end", "m", text="Mô hình SketchUp", open=True)
        if self.model:
            sx, sy, sz = self.model.size
            t.insert(root, "end", text="Tổng thể: %d × %d × %d mm" % (sx, sy, sz))
            for p in self.model.parts:
                x, y, z = p.size
                t.insert(root, "end", text="%s — %d × %d × %d" % (p.name, x, y, z))
        r2 = t.insert("", "end", "sh", text="Tờ bản vẽ", open=True)
        for i, s in enumerate(self.project.sheets):
            t.insert(r2, "end", "s%d" % i, text="%s (%s) — %d hình" % (s.name, s.size, len(s.views())))

    def on_tree(self, _e):
        sel = self.tree.selection()
        if sel and re.fullmatch(r"s\d+", sel[0]):
            self.sheet = self.project.sheets[int(sel[0][1:])]
            self.sel = None
            self.show_props()
            self.fit()

    # ------------------------------------------------------------ thuộc tính
    def show_props(self):
        for w in self.props.winfo_children():
            w.destroy()
        P = self.props
        s = self.sel
        if s is None:
            ttk.Label(P, text="TỜ BẢN VẼ", font=("Arial", 11, "bold")).pack(anchor="w")
            nv = tk.StringVar(value=self.sheet.name)
            self._entry(P, "Tên tờ", nv, lambda v: setattr(self.sheet, "name", v) or self.refresh_tree())
            cb = ttk.Combobox(P, values=list(S.SIZES), state="readonly")
            cb.set(self.sheet.size)
            cb.bind("<<ComboboxSelected>>", lambda e: (setattr(self.sheet, "size", cb.get()), self.fit(), self.refresh_tree()))
            ttk.Label(P, text="Khổ giấy").pack(anchor="w")
            cb.pack(fill="x")
            ttk.Label(P, text="KHUNG TÊN (ISO 7200)", font=("Arial", 10, "bold")).pack(anchor="w", pady=(10, 0))
            for key, label in S.FIELD_LABELS:
                var = tk.StringVar(value=self.sheet.fields.get(key, self.project.defaults.get(key, "")))
                self._entry(P, label, var, lambda v, k=key: self._set_field(k, v))
            ttk.Button(P, text="Áp dụng khung tên cho mọi tờ", command=self.apply_fields_all).pack(fill="x", pady=6)
            return
        if s[0] == "v":
            v = self.find_item(s[1])
            ttk.Label(P, text="HÌNH CHIẾU: %s" % v.title, font=("Arial", 11, "bold")).pack(anchor="w")
            ttk.Label(P, text="Tỷ lệ").pack(anchor="w")
            cb = ttk.Combobox(P, values=["1:%d" % d for d in S.SCALES])
            cb.set("1:%d" % v.den)
            cb.bind("<<ComboboxSelected>>", lambda e: self._set_den(v, cb.get()))
            cb.pack(fill="x")
            self._entry(P, "Tiêu đề", tk.StringVar(value=v.title), lambda x: setattr(v, "title", x))
            for attr, label in (("hidden", "Hiện nét khuất (nét đứt)"), ("hatch", "Gạch mặt cắt"),
                                ("auto_dims", "Dim tự động")):
                var = tk.BooleanVar(value=getattr(v, attr))
                ttk.Checkbutton(P, text=label, variable=var,
                                command=lambda a=attr, vr=var: self._toggle(v, a, vr.get())).pack(anchor="w")
            ttk.Label(P, text="Mức dim tự động").pack(anchor="w", pady=(6, 0))
            names = ["1 - Chỉ dim tổng", "2 - Chi tiết + tổng", "3 - Chi tiết + cụm + tổng"]
            lv = ttk.Combobox(P, values=names, state="readonly")
            lv.set(names[v.dim_level - 1])
            lv.bind("<<ComboboxSelected>>", lambda e: self._set_dim(v, level=lv.current() + 1))
            lv.pack(fill="x")
            self._entry(P, "Khoảng cách tối thiểu dim chi tiết (mm giấy)", tk.StringVar(value=str(v.dim_gap)),
                        lambda x: self._set_dim(v, gap=x))
            if v.kind == "section":
                ttk.Button(P, text="Tùy chỉnh ký hiệu cắt trên mặt bằng…",
                           command=lambda: self._select(("k", v.id))).pack(fill="x", pady=2)
            ttk.Button(P, text="Dim tự động lại", command=lambda: self._redim(v)).pack(fill="x", pady=2)
            ttk.Button(P, text="Xóa dim thủ công", command=lambda: self._clear_manual(v)).pack(fill="x", pady=2)
            ttk.Button(P, text="Xóa hình chiếu", command=lambda: self.delete_sel(True)).pack(fill="x", pady=2)
        elif s[0] == "d":
            v = self.find_item(s[1])
            d = v.dims[s[2]]
            cam = v.camera()
            a, b = cam.project(d.p1), cam.project(d.p2)
            val = {"h": abs(b[0] - a[0]), "v": abs(b[1] - a[1]), "a": math.hypot(b[0] - a[0], b[1] - a[1])}[d.kind]
            ttk.Label(P, text="DIM", font=("Arial", 11, "bold")).pack(anchor="w")
            ttk.Label(P, text="Giá trị đọc từ SketchUp: %s mm" % S._fmt(val, 1)).pack(anchor="w")
            ttk.Label(P, text="Kéo dim để chỉnh vị trí đường dim.").pack(anchor="w")
            ttk.Button(P, text="Xóa dim", command=lambda: self.delete_sel(True)).pack(fill="x", pady=4)
        elif s[0] == "k":
            self._mark_props(P, self.find_item(s[1]))
        elif s[0] == "t":
            it = self.find_item(s[1])
            ttk.Label(P, text="CHỮ GHI CHÚ", font=("Arial", 11, "bold")).pack(anchor="w")
            self._entry(P, "Nội dung", tk.StringVar(value=it.text), lambda x: setattr(it, "text", x))
            self._entry(P, "Cao chữ (mm)", tk.StringVar(value=str(it.size)),
                        lambda x: setattr(it, "size", float(x) if x.replace(".", "", 1).isdigit() else it.size))
            ttk.Button(P, text="Xóa", command=lambda: self.delete_sel(True)).pack(fill="x", pady=4)
        else:
            ttk.Label(P, text="ĐỐI TƯỢNG", font=("Arial", 11, "bold")).pack(anchor="w")
            ttk.Button(P, text="Xóa", command=lambda: self.delete_sel(True)).pack(fill="x", pady=4)

    def _select(self, sel):
        self.sel = sel
        self.show_props()
        self.redraw()

    def _set_dim(self, v, level=None, gap=None):
        self.push_undo()
        if level:
            v.dim_level = level
        if gap is not None:
            try:
                v.dim_gap = max(0.5, float(str(gap).replace(",", ".")))
            except ValueError:
                pass
        if self.model:
            S.auto_dims(v, self.model)
        self.redraw()

    def _mark_props(self, P, sec):
        mk = dict(S.MARK_DEFAULTS)
        mk.update(sec.section.get("mark", {}))
        ttk.Label(P, text="KÝ HIỆU CẮT – %s" % sec.title, font=("Arial", 11, "bold")).pack(anchor="w")
        ttk.Label(P, text="Kéo ký hiệu trên mặt bằng để dời vị trí mặt cắt.").pack(anchor="w")

        def setmk(key, conv=float):
            def f(x):
                try:
                    sec.section.setdefault("mark", {})[key] = conv(str(x).replace(",", "."))
                except ValueError:
                    pass
            return f

        def setlabel(x):
            old = "MẶT CẮT %s-%s" % (sec.section["label"], sec.section["label"])
            sec.section["label"] = x
            if sec.title == old:
                sec.title = "MẶT CẮT %s-%s" % (x, x)
            self.show_props()

        self._entry(P, "Tên mặt cắt (chữ ở đầu mũi tên)", tk.StringVar(value=sec.section["label"]), setlabel)
        for key, label in (("text_size", "Cỡ chữ (mm)"), ("arrow_len", "Chiều dài mũi tên (mm)"),
                           ("stub_len", "Chiều dài nét đậm đầu đường cắt (mm)"),
                           ("ext", "Đoạn kéo dài ngoài vật thể (mm)"), ("label_gap", "Khoảng cách chữ tới mũi tên (mm)"),
                           ("stub_w", "Độ dày nét đậm / mũi tên (mm)"), ("line_w", "Độ dày nét giữa (mm)")):
            self._entry(P, label, tk.StringVar(value=str(mk[key])), setmk(key))
        ttk.Label(P, text="Kiểu nét giữa").pack(anchor="w")
        cb = ttk.Combobox(P, values=["dashdot", "solid", "none"], state="readonly")
        cb.set(mk["mid"])
        cb.bind("<<ComboboxSelected>>", lambda e: (self.push_undo(), setmk("mid", str)(cb.get()), self.redraw()))
        cb.pack(fill="x")
        for key, label in (("visible", "Hiện ký hiệu trên mặt bằng"), ("bold", "Chữ đậm")):
            var = tk.BooleanVar(value=mk[key])
            ttk.Checkbutton(P, text=label, variable=var, command=lambda k=key, vr=var: (
                self.push_undo(), sec.section.setdefault("mark", {}).__setitem__(k, vr.get()), self.redraw())
            ).pack(anchor="w")
        ttk.Button(P, text="Đảo hướng nhìn", command=lambda: self._flip_section(sec)).pack(fill="x", pady=2)
        ttk.Button(P, text="Chọn hình mặt cắt", command=lambda: self._select(("v", sec.id))).pack(fill="x", pady=2)

    def _flip_section(self, sec):
        self.push_undo()
        sec.section["normal"] = [-c for c in sec.section["normal"]]
        if sec.auto_dims and self.model:
            S.auto_dims(sec, self.model)
        self.redraw()

    def weights_dialog(self):
        w = self.project.weights
        top = tk.Toplevel(self)
        top.title("Độ dày nét")
        top.transient(self)
        rows = [("cut", "Nét cắt (mm)"), ("vis", "Nét thấy (mm)"), ("hid", "Nét khuất (mm)"),
                ("dim", "Nét dim / đường gióng (mm)"), ("hatch_pct", "Hatch = % độ dày nét thấy"),
                ("hatch_gap", "Khoảng cách nét hatch (mm giấy)")]
        vars_ = {}
        for i, (k, label) in enumerate(rows):
            ttk.Label(top, text=label).grid(row=i, column=0, sticky="w", padx=8, pady=3)
            vars_[k] = tk.StringVar(value=str(w[k]))
            ttk.Entry(top, textvariable=vars_[k], width=10).grid(row=i, column=1, padx=8)
        ttk.Label(top, text="Phóng nét khi xem trên màn hình (×)").grid(row=len(rows), column=0, sticky="w", padx=8, pady=3)
        boost = tk.StringVar(value=str(self.lw_boost))
        ttk.Entry(top, textvariable=boost, width=10).grid(row=len(rows), column=1)
        ttk.Label(top, text="Giá trị này chỉ để dễ nhìn trên màn hình, bản in/xuất dùng độ dày thật.",
                  foreground="#555").grid(row=len(rows) + 1, column=0, columnspan=2, padx=8)

        def ok():
            self.push_undo()
            for k, var in vars_.items():
                try:
                    val = float(var.get().replace(",", "."))
                    if val > 0:
                        w[k] = val
                except ValueError:
                    pass
            try:
                self.lw_boost = max(1.0, float(boost.get().replace(",", ".")))
            except ValueError:
                pass
            top.destroy()
            self.redraw()
        ttk.Button(top, text="Áp dụng", command=ok).grid(row=len(rows) + 2, column=0, columnspan=2, pady=8)

    def _entry(self, parent, label, var, setter):
        ttk.Label(parent, text=label).pack(anchor="w")
        e = ttk.Entry(parent, textvariable=var)
        e.pack(fill="x")

        start = var.get()

        def commit(_=None):
            if var.get() == start:
                return
            self.push_undo()
            setter(var.get())
            self.redraw()
        e.bind("<Return>", commit)
        e.bind("<FocusOut>", commit)

    def _set_field(self, k, v):
        self.sheet.fields[k] = v

    def apply_fields_all(self):
        self.push_undo()
        for sh in self.project.sheets:
            for k in ("project", "owner", "created", "approved", "date", "rev"):
                sh.fields[k] = self.sheet.fields.get(k, "")
        self.project.defaults.update({k: self.sheet.fields.get(k, "") for k in
                                      ("project", "owner", "created", "approved", "date", "rev")})
        self.redraw()

    def _set_den(self, v, txt):
        try:
            den = int(txt.split(":")[1])
        except (IndexError, ValueError):
            return
        self.push_undo()
        v.den = den
        if v.auto_dims and self.model:
            S.auto_dims(v, self.model)
        self.redraw()

    def _toggle(self, v, attr, val):
        self.push_undo()
        setattr(v, attr, val)
        if attr == "auto_dims" and val and self.model:
            S.auto_dims(v, self.model)
        self.redraw()

    def _redim(self, v):
        if self.need_model():
            self.push_undo()
            S.auto_dims(v, self.model)
            self.redraw()

    def _clear_manual(self, v):
        self.push_undo()
        v.dims = [d for d in v.dims if d.auto]
        self.sel = ("v", v.id)
        self.redraw()

    # ------------------------------------------------------------ tệp
    def load_model(self, path, link=False):
        try:
            model = G.Model.load(path)
        except Exception as ex:  # noqa
            return self.say("Không đọc được dữ liệu SketchUp: %s" % ex)
        self.model = model
        self.project.model_path = path
        self.renderer.clear()
        empty = not any(s.items for s in self.project.sheets)
        if empty:
            S.auto_sheets(self.project, model)
            self.sheet = self.project.sheets[0]
        else:
            for sh in self.project.sheets:
                for v in sh.views():
                    if v.auto_dims:
                        S.auto_dims(v, model)
        self.refresh_tree()
        self.show_props()
        self.fit()
        self.say("Đã nạp '%s' (%d chi tiết)%s." % (model.name, len(model.parts), " - cập nhật từ SketchUp" if link else ""))

    def open_model(self):
        p = filedialog.askopenfilename(title="Mở dữ liệu SketchUp",
                                       filetypes=[("THMODEL", "*.json"), ("Tất cả", "*.*")])
        if p:
            self.load_model(p)

    def open_project(self):
        p = filedialog.askopenfilename(title="Mở dự án", filetypes=[("TH Draft", "*.thdraft")])
        if not p:
            return
        self.project = S.Project.load(p)
        self.path = p
        self.sheet = self.project.sheets[0]
        self.sel = None
        self.undo = []
        if self.project.model_path and os.path.exists(self.project.model_path):
            try:
                self.model = G.Model.load(self.project.model_path)
                self.renderer.clear()
            except Exception:  # noqa
                self.model = None
        self.refresh_tree()
        self.show_props()
        self.fit()

    def save(self, as_new=False):
        if as_new or not self.path:
            p = filedialog.asksaveasfilename(defaultextension=".thdraft", filetypes=[("TH Draft", "*.thdraft")])
            if not p:
                return
            self.path = p
        self.project.save(self.path)
        self.say("Đã lưu %s" % self.path)

    def export(self, fmt, all_sheets):
        sheets = self.project.sheets if all_sheets else [self.sheet]
        if all_sheets:
            d = filedialog.askdirectory(title="Chọn thư mục xuất")
            if not d:
                return
            targets = [os.path.join(d, "%s_%s.%s" % (self.project.name, s.name, fmt)) for s in sheets]
        else:
            p = filedialog.asksaveasfilename(defaultextension="." + fmt, filetypes=[(fmt.upper(), "*." + fmt)])
            if not p:
                return
            targets = [p]
        for sh, path in zip(sheets, targets):
            prims = S.render_sheet(self.project, sh, self.model, self.renderer)
            data = S.to_svg(prims, sh.size) if fmt == "svg" else S.to_dxf(prims, sh.size)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(data)
        self.say("Đã xuất %d tệp %s." % (len(targets), fmt.upper()))

    # ------------------------------------------------------------ liên kết SketchUp
    def _write_app_info(self):
        try:
            os.makedirs(LINK_DIR, exist_ok=True)
            with open(APP_INFO, "w", encoding="utf-8") as f:
                if getattr(sys, "frozen", False):      # đang chạy dạng .exe
                    f.write(sys.executable + "\n\n")
                else:
                    f.write(sys.executable + "\n" + os.path.abspath(__file__) + "\n")
            if os.path.exists(LIVE):
                self.live_mtime = 0.0
        except OSError:
            pass

    def request_export(self):
        try:
            os.makedirs(LINK_DIR, exist_ok=True)
            open(REQUEST, "w").write("1")
            self.say("Đã gửi yêu cầu; SketchUp sẽ xuất lại trong vài giây (cần bật 'Liên kết trực tiếp').")
        except OSError as ex:
            self.say("Lỗi: %s" % ex)

    def poll_link(self):
        try:
            if os.path.exists(LIVE):
                mt = os.path.getmtime(LIVE)
                if mt > self.live_mtime:
                    first = self.live_mtime == 0.0
                    self.live_mtime = mt
                    if self.auto_update.get() or (first and not self.model):
                        self.load_model(LIVE, link=not first)
        except OSError:
            pass
        self.after(1000, self.poll_link)


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
