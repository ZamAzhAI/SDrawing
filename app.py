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
import pdfout
from icons_data import WHITE, DARK

try:
    from PIL import Image, ImageTk
    HAVE_PIL = True
except ImportError:  # noqa
    HAVE_PIL = False

# bảng màu: nền ghi xám, nút cam
BG_DARK, PANEL, PANEL_DK, CANVAS_BG = "#3d4249", "#dcdfe3", "#c4c8ce", "#7d838c"
ORANGE, ORANGE_HI, ORANGE_DK = "#F28C1E", "#FFA43A", "#C96F0B"
TEXT_DK = "#2b2f36"
MODEL_LAYERS = {"VISIBLE", "HIDDEN", "CUT", "HATCH", "DIM", "SECTION"}
VIEW_KINDS = [("Mặt đứng", "front"), ("Mặt sau", "back"), ("Mặt bên trái", "left"),
              ("Mặt bên phải", "right"), ("Mặt bằng", "plan"), ("Phối cảnh trục đo", "axo")]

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
        self.lw_boost = 3.0       # phóng độ dày nét khi xem trên màn hình (không ảnh hưởng bản in)
        self.auto_update = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Sẵn sàng. Mở dữ liệu SketchUp để bắt đầu.")
        self._photos = []
        self._photo_cache = {}
        self.icons = {}
        self._build_ui()
        self._write_app_info()
        self.after(300, self.fit)
        self.after(1000, self.poll_link)

    # ------------------------------------------------------------ giao diện
    def icon(self, name, dark=False):
        key = (name, dark)
        if key not in self.icons:
            self.icons[key] = tk.PhotoImage(data=(DARK if dark else WHITE)[name])
        return self.icons[key]

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=PANEL, foreground=TEXT_DK, font=("Segoe UI", 9))
        st.configure("TFrame", background=PANEL)
        st.configure("TLabel", background=PANEL, foreground=TEXT_DK)
        st.configure("TCheckbutton", background=PANEL, foreground=TEXT_DK)
        st.map("TCheckbutton", background=[("active", PANEL)])
        st.configure("TEntry", fieldbackground="white", padding=3)
        st.configure("TCombobox", fieldbackground="white", padding=3)
        st.configure("TButton", background=ORANGE, foreground="white", font=("Segoe UI", 9, "bold"),
                     padding=(8, 5), borderwidth=0, focusthickness=0)
        st.map("TButton", background=[("active", ORANGE_HI), ("pressed", ORANGE_DK)],
               foreground=[("active", "white")])
        st.configure("Treeview", background="#f1f2f4", fieldbackground="#f1f2f4", foreground=TEXT_DK,
                     rowheight=24, borderwidth=0)
        st.map("Treeview", background=[("selected", ORANGE)], foreground=[("selected", "white")])
        st.configure("TPanedwindow", background=PANEL_DK)
        st.configure("Head.TLabel", background=BG_DARK, foreground="white", font=("Segoe UI", 10, "bold"),
                     padding=(10, 6))

    def _tbtn(self, parent, text, icon, cmd=None, tool=None):
        kw = dict(text=text, image=self.icon(icon), compound="top", bg=ORANGE, fg="white", bd=0,
                  activebackground=ORANGE_HI, activeforeground="white", font=("Segoe UI", 8, "bold"),
                  padx=7, pady=4, cursor="hand2", highlightthickness=0)
        if tool:
            b = tk.Radiobutton(parent, value=tool, variable=self.tool, indicatoron=False, selectcolor=ORANGE_DK,
                               offrelief="flat", relief="flat", command=self.on_tool, **kw)
        else:
            b = tk.Button(parent, command=cmd, relief="flat", **kw)
            b.bind("<Enter>", lambda e: b.config(bg=ORANGE_HI))
            b.bind("<Leave>", lambda e: b.config(bg=ORANGE))
        b.pack(side="left", padx=2)
        return b

    def _group(self, parent, title):
        f = tk.Frame(parent, bg=BG_DARK)
        f.pack(side="left", padx=(8, 4), pady=(6, 2))
        row = tk.Frame(f, bg=BG_DARK)
        row.pack()
        tk.Label(f, text=title, bg=BG_DARK, fg="#aab0b9", font=("Segoe UI", 7, "bold")).pack(pady=(2, 0))
        return row

    def _menu(self, parent, title, items):
        m = tk.Menu(parent, tearoff=0)
        for it in items:
            if it is None:
                m.add_separator()
            elif it[0] == "check":
                m.add_checkbutton(label=it[1], variable=it[2])
            else:
                label, icon, cmd = it[:3]
                kw = {"accelerator": it[3]} if len(it) > 3 else {}
                m.add_command(label=" " + label, image=self.icon(icon, True), compound="left", command=cmd, **kw)
        parent.add_cascade(label=title, menu=m)

    def _build_ui(self):
        self._style()
        self.configure(bg=BG_DARK)
        bar = tk.Menu(self)
        self._menu(bar, "Tệp", [
            ("Mở dữ liệu SketchUp…", "open", self.open_model),
            ("Mở dự án…", "folder", self.open_project, "Ctrl+O"),
            ("Lưu", "save", self.save, "Ctrl+S"),
            ("Lưu thành…", "save", lambda: self.save(True)), None,
            ("Xuất PDF – tờ hiện tại…", "pdf", lambda: self.export_pdf(False)),
            ("Xuất PDF – tất cả các tờ…", "pdf", lambda: self.export_pdf(True)),
            ("Xuất SVG – tờ hiện tại…", "svg", lambda: self.export("svg", False)),
            ("Xuất SVG – tất cả các tờ…", "svg", lambda: self.export("svg", True)),
            ("Xuất DXF – tờ hiện tại…", "dxf", lambda: self.export("dxf", False)),
            ("Xuất DXF – tất cả các tờ…", "dxf", lambda: self.export("dxf", True)), None,
            ("Thoát", "undo", self.destroy)])
        self._menu(bar, "Bản vẽ", [
            ("Tạo bộ bản vẽ tự động – A3", "auto", lambda: self.auto_set("A3")),
            ("Tạo bộ bản vẽ tự động – A4", "auto", lambda: self.auto_set("A4")),
            ("Tạo bộ bản vẽ tự động – A2", "auto", lambda: self.auto_set("A2")),
            ("Tạo bộ bản vẽ tự động – A1", "auto", lambda: self.auto_set("A1")), None,
            ("Thêm tờ mới", "sheetadd", self.add_sheet),
            ("Xóa tờ hiện tại", "sheet", self.del_sheet),
            ("Chèn bảng kê chi tiết", "table", self.add_schedule),
            ("Đổi số lẻ của dim (0 ↔ 1)", "dimh", self.toggle_decimals), None,
            ("Độ dày nét / hatch…", "settings", self.weights_dialog),
            ("Từ khóa thiết bị điện (không dim)…", "equip", self.equip_dialog)])
        self.config(menu=bar)
        km = tk.Menu(bar, tearoff=0)
        km.add_checkbutton(label="Tự cập nhật khi SketchUp gửi dữ liệu mới", variable=self.auto_update)
        km.add_command(label=" Yêu cầu SketchUp xuất lại", image=self.icon("refresh", True), compound="left",
                       command=self.request_export)
        km.add_command(label=" Nạp lại dữ liệu liên kết", image=self.icon("link", True), compound="left",
                       command=lambda: self.load_model(LIVE, True))
        bar.add_cascade(label="Kết nối SketchUp", menu=km)

        head = tk.Frame(self, bg=BG_DARK)
        head.pack(side="top", fill="x")
        g = self._group(head, "TỆP")
        self._tbtn(g, "Mở SketchUp", "open", self.open_model)
        self._tbtn(g, "Mở dự án", "folder", self.open_project)
        self._tbtn(g, "Lưu", "save", self.save)
        g = self._group(head, "BẢN VẼ")
        self._tbtn(g, "Tự động", "auto", lambda: self.auto_set("A3"))
        self._tbtn(g, "Thêm hình", "viewadd", self.add_view)
        self.kind_var = tk.StringVar(value=VIEW_KINDS[0][0])
        ttk.Combobox(g, width=15, state="readonly", textvariable=self.kind_var,
                     values=[n for n, _ in VIEW_KINDS]).pack(side="left", padx=2)
        self._tbtn(g, "Thêm tờ", "sheetadd", self.add_sheet)
        self._tbtn(g, "Bảng kê", "table", self.add_schedule)
        g = self._group(head, "CÔNG CỤ")
        self._tbtn(g, "Chọn", "select", tool="select")
        self._tbtn(g, "Dim ngang", "dimh", tool="dimh")
        self._tbtn(g, "Dim đứng", "dimv", tool="dimv")
        self._tbtn(g, "Dim chéo", "dima", tool="dima")
        self._tbtn(g, "Mặt cắt", "section", tool="section")
        self._tbtn(g, "Chữ", "text", tool="text")
        self._tbtn(g, "Đường", "line", tool="line")
        g = self._group(head, "XUẤT")
        self._tbtn(g, "PDF", "pdf", lambda: self.export_pdf(False))
        self._tbtn(g, "SVG", "svg", lambda: self.export("svg", False))
        self._tbtn(g, "DXF", "dxf", lambda: self.export("dxf", False))
        g = self._group(head, "TIỆN ÍCH")
        self._tbtn(g, "Vừa màn", "fit", self.fit)
        self._tbtn(g, "Hoàn tác", "undo", self.do_undo)
        self._tbtn(g, "Cập nhật", "refresh", self.request_export)
        self._tbtn(g, "Nét vẽ", "settings", self.weights_dialog)
        self._tbtn(g, "Thiết bị", "equip", self.equip_dialog)

        tk.Label(self, textvariable=self.status, anchor="w", bg=BG_DARK, fg="#e5e7ea", padx=10, pady=4,
                 font=("Segoe UI", 9)).pack(side="bottom", fill="x")
        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, width=270)
        ttk.Label(left, text="DỰ ÁN", style="Head.TLabel").pack(fill="x")
        self.tree = ttk.Treeview(left, show="tree")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_tree)
        self.tree.bind("<Double-1>", self.on_tree_dbl)
        body.add(left, weight=0)
        self.cv = tk.Canvas(body, bg=CANVAS_BG, highlightthickness=0)
        body.add(self.cv, weight=1)
        right = ttk.Frame(body, width=300)
        ttk.Label(right, text="THUỘC TÍNH", style="Head.TLabel").pack(fill="x")
        self.props = ttk.Frame(right, padding=8)
        self.props.pack(fill="both", expand=True)
        body.add(right, weight=0)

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
    def get_photo(self, path, bb, w_mm, h_mm):
        if not HAVE_PIL:
            return None
        wp, hp = max(2, int(w_mm * self.zoom)), max(2, int(h_mm * self.zoom))
        try:
            key = (path, os.path.getmtime(path), bb, wp, hp)
        except OSError:
            return None
        ph = self._photo_cache.get(key)
        if ph is None:
            im = Image.open(path).convert("RGBA").crop(bb).resize((wp, hp), Image.BILINEAR)
            ph = ImageTk.PhotoImage(im)
            if len(self._photo_cache) > 12:
                self._photo_cache.clear()
            self._photo_cache[key] = ph
        return ph

    def redraw(self):
        cv = self.cv
        cv.delete("all")
        self._photos = []
        W, H = S.SIZES[self.sheet.size]
        x0, y0 = self.to_px(0, 0)
        x1, y1 = self.to_px(W, H)
        cv.create_rectangle(x0 + 5, y0 + 5, x1 + 5, y1 + 5, fill="#4d525a", outline="")
        cv.create_rectangle(x0, y0, x1, y1, fill="white", outline="")
        try:
            prims = S.render_sheet(self.project, self.sheet, self.model, self.renderer)
        except Exception as ex:  # noqa
            self.say("Lỗi dựng bản vẽ: %s" % ex)
            return
        z = self.zoom
        wt = self.project.weights
        vis_px = max(1, int(round(wt["vis"] * z * self.lw_boost)))
        for p in prims:
            if p[0] == "L":
                _, ax, ay, bx, by, w, st, layer, tags = p
                a, b = self.to_px(ax, ay), self.to_px(bx, by)
                dash = {"solid": None, "dash": (int(3 * z), int(1.5 * z) + 1),
                        "dashdot": (int(8 * z), int(1.5 * z) + 1, 2, int(1.5 * z) + 1)}[st]
                kw = {"dash": dash} if dash else {}
                wpx = max(1, int(round(w * z * (self.lw_boost if layer in MODEL_LAYERS else 1.0))))
                if layer in ("CUT", "SECTION") and w >= wt["cut"] - 1e-9:
                    wpx = max(wpx, vis_px + 1)       # xem trên màn hình: nét cắt luôn đậm hơn nét thấy
                color = "#8c9097" if layer in ("HATCH", "HIDDEN") else "black"
                cv.create_line(a[0], a[1], b[0], b[1], width=wpx, fill=color, capstyle="round", tags=tags, **kw)
            elif p[0] == "I":
                _, cx, cy, w, h, path, bb, tags = p
                ph = self.get_photo(path, bb, w, h)
                if ph:
                    self._photos.append(ph)
                    px, py = self.to_px(cx, cy)
                    cv.create_image(px, py, image=ph, anchor="center", tags=tags)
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
            S.auto_dims(nv, self.model, self.project)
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
                    S.auto_dims(it, self.model, self.project)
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
        v = S.View(self.project.new_id(), dict(VIEW_KINDS)[self.kind_var.get()], 0, 0, 1, self.model.center)
        v.den = S.best_den(self.sheet.size, self.model, v)
        S.free_cell(self.sheet, self.model, v)
        S.auto_dims(v, self.model, self.project)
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
        root = t.insert("", "end", "m", text=" Mô hình SketchUp", image=self.icon("part", True), open=True)
        if self.model:
            sx, sy, sz = self.model.size
            t.insert(root, "end", text=" Tổng thể: %d × %d × %d mm" % (sx, sy, sz))
            if self.model.axo:
                t.insert(root, "end", text=" Có ảnh chụp phối cảnh (vật liệu)", image=self.icon("viewadd", True))
            for i, p in enumerate(self.model.parts):
                x, y, z = p.size
                eq = S.is_equipment(self.project, p)
                t.insert(root, "end", "p%d" % i, text=" %s%s — %d × %d × %d" % ("[Thiết bị] " if eq else "", p.name, x, y, z),
                         image=self.icon("equip" if eq else "part", True))
        r2 = t.insert("", "end", "sh", text=" Tờ bản vẽ", image=self.icon("sheet", True), open=True)
        for i, s_ in enumerate(self.project.sheets):
            t.insert(r2, "end", "s%d" % i, text=" %s (%s) — %d hình" % (s_.name, s_.size, len(s_.views())),
                     image=self.icon("sheet", True))
        self.say_tree_hint = True

    def on_tree_dbl(self, e):
        """Nhấp đúp vào chi tiết: đổi giữa 'nội thất' và 'thiết bị điện' (thiết bị không được dim chi tiết)."""
        iid = self.tree.identify_row(e.y)
        if self.model and iid and re.fullmatch(r"p\d+", iid):
            part = self.model.parts[int(iid[1:])]
            self.push_undo()
            self.project.equip_override[part.name] = not S.is_equipment(self.project, part)
            self.after_equip_change()

    def after_equip_change(self):
        if self.model:
            for sh in self.project.sheets:
                for v in sh.views():
                    if v.auto_dims:
                        S.auto_dims(v, self.model, self.project)
        self.refresh_tree()
        self.redraw()

    def equip_dialog(self):
        top = tk.Toplevel(self)
        top.title("Từ khóa thiết bị điện")
        top.configure(bg=PANEL)
        ttk.Label(top, text="Chi tiết có tên chứa một trong các từ khóa dưới đây (mỗi dòng một từ) được xem là\n"
                            "THIẾT BỊ ĐIỆN và không được dim chi tiết. Nhấp đúp vào chi tiết ở cây dự án để đổi riêng từng cái.",
                  justify="left").pack(padx=10, pady=8)
        txt = tk.Text(top, width=46, height=18)
        txt.pack(padx=10)
        txt.insert("1.0", "\n".join(self.project.equip_keywords))

        def ok():
            self.push_undo()
            self.project.equip_keywords = [k for k in txt.get("1.0", "end").split("\n") if k.strip()]
            top.destroy()
            self.after_equip_change()
        ttk.Button(top, text="Áp dụng", command=ok).pack(pady=10)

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
            flags = [("hidden", "Hiện nét khuất (nét đứt)"), ("hatch", "Gạch mặt cắt"), ("auto_dims", "Dim tự động")]
            if v.kind == "axo" and self.model and self.model.axo:
                flags.append(("use_image", "Dùng ảnh chụp SketchUp (thấy vật liệu)"))
            for attr, label in flags:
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
            S.auto_dims(v, self.model, self.project)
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
            S.auto_dims(sec, self.model, self.project)
        self.redraw()

    def weights_dialog(self):
        w = self.project.weights
        top = tk.Toplevel(self)
        top.title("Độ dày nét")
        top.configure(bg=PANEL)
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
            S.auto_dims(v, self.model, self.project)
        self.redraw()

    def _toggle(self, v, attr, val):
        self.push_undo()
        setattr(v, attr, val)
        if attr == "auto_dims" and val and self.model:
            S.auto_dims(v, self.model, self.project)
        self.redraw()

    def _redim(self, v):
        if self.need_model():
            self.push_undo()
            S.auto_dims(v, self.model, self.project)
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
                        S.auto_dims(v, model, self.project)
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

    def export_pdf(self, all_sheets):
        sheets = self.project.sheets if all_sheets else [self.sheet]
        p = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
                                         initialfile="%s.pdf" % self.project.name)
        if not p:
            return
        try:
            pages = [S.render_sheet(self.project, sh, self.model, self.renderer) for sh in sheets]
            pdfout.to_pdf(pages, p, [S.SIZES[sh.size] for sh in sheets])
        except Exception as ex:  # noqa
            return messagebox.showerror("Xuất PDF", "Không xuất được PDF:\n%s" % ex)
        self.say("Đã xuất PDF (%d trang): %s" % (len(sheets), p))
        if messagebox.askyesno("Xuất PDF", "Đã xuất xong. Mở file PDF?"):
            try:
                os.startfile(p)          # Windows
            except AttributeError:
                import webbrowser
                webbrowser.open("file://" + p)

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
