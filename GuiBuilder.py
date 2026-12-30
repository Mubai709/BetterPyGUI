#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
GuiBuilder - 拖拽搭界面，一键生成 tkinter 代码
==============================================

左边组件面板 -> 拖到中间画布 -> 右边改属性 -> 下面实时出代码。
生成的 .py 直接能跑，也可以把 class App 拷进你自己的项目。

零第三方依赖（只用标准库 + tkinter）。

玩法
----
* 组件面板：点一下添加，或按住拖到画布指定位置
* 画布：单击选中，拖动移动，八个手柄缩放，右键菜单可前移/后移/复制/删除
* 属性：文字、字号、坐标、宽高、选项等，改完设计区和代码同时刷新
* 代码：复制 / 导出 .py / 预览运行（直接弹出生成的真实窗口）
* 设计可存成 .gbproj.json，下次打开继续改

快捷键：Del 删除 · Ctrl+Z 撤销 · Ctrl+D 复制 · Ctrl+S 保存 · Ctrl+E 导出 · 方向键微调
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "GuiBuilder"
APP_TITLE = "界面生成器 - 拖拽搭界面，生成 tkinter 代码"
APP_VERSION = "1.0.0"

IS_WIN = sys.platform == "win32"
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "guibuilder_config.json"

C = {
    "bg":       "#151619",
    "panel":    "#1d1f24",
    "panel2":   "#24272e",
    "border":   "#2f333c",
    "text":     "#e7e9ee",
    "muted":    "#878e9b",
    "accent":   "#4c8dff",
    "ok":       "#3fbf7f",
    "warn":     "#e3b341",
    "err":      "#f06a6a",
    "console":  "#101115",
    "sel":      "#273143",
    "hover":    "#262a33",
}

UI_FONT_NAME = "Microsoft YaHei UI"
MONO_FONT_NAME = "Consolas"

SNAP = 5          # 网格吸附步长
GRID = 20         # 画布网格线间距


# ================================================================== 小工具
def q(text):
    """把字符串变成合法的 Python 字面量（双引号、保留中文）。"""
    return json.dumps(str(text), ensure_ascii=False)


def _to_int(value, default=None):
    try:
        s = str(value).strip()
        if not s:
            return default
        return int(float(s))
    except Exception:
        return default


def pick_font_name(candidates, default="Segoe UI"):
    try:
        from tkinter import font as tkfont
        families = {f.lower() for f in tkfont.families()}
        for name in candidates:
            if name.lower() in families:
                return name
    except Exception:
        pass
    return default


def font_literal(size):
    return "(%s, %d)" % (q(UI_FONT_NAME), int(size))


def split_items(text):
    if not text:
        return []
    parts = re.split(r"[,，\n|\r]+", str(text))
    return [p.strip() for p in parts if p.strip()]


def unescape_text(text):
    """属性框里输入的 \n / \t 当真正的换行、制表符用。"""
    if not isinstance(text, str):
        return text
    return text.replace("\\n", "\n").replace("\\t", "\t")


def load_config():
    try:
        data = json.loads(CONFIG_PATH.read_text("utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def save_config(cfg):
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")
    except Exception:
        pass


def mk_button(parent, text, command, kind="ghost", small=False):
    palette = {
        "primary": (C["accent"], "#0b1220", "#6ea4ff"),
        "danger": ("#3a2326", C["err"], "#4b2c30"),
        "ghost": (C["panel2"], C["text"], C["hover"]),
    }
    bg, fg, hover = palette.get(kind, palette["ghost"])
    font = (UI_FONT_NAME, 9) if small else (UI_FONT_NAME, 10)
    btn = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                    activebackground=hover, activeforeground=fg,
                    relief="flat", bd=0, highlightthickness=0,
                    font=font, cursor="hand2", disabledforeground="#5d6472",
                    padx=10 if small else 14, pady=5 if small else 7)
    btn.bind("<Enter>", lambda e: btn.configure(bg=hover) if str(btn["state"]) != "disabled" else None)
    btn.bind("<Leave>", lambda e: btn.configure(bg=bg))
    return btn


class DarkEntry(tk.Entry):
    def __init__(self, parent, placeholder="", **kw):
        kw.setdefault("bg", C["panel2"])
        kw.setdefault("fg", C["text"])
        kw.setdefault("insertbackground", C["text"])
        kw.setdefault("relief", "flat")
        kw.setdefault("bd", 0)
        kw.setdefault("highlightthickness", 1)
        kw.setdefault("highlightbackground", C["border"])
        kw.setdefault("highlightcolor", C["accent"])
        kw.setdefault("font", (UI_FONT_NAME, 10))
        super().__init__(parent, **kw)
        self._placeholder = placeholder
        self._showing_ph = False
        self.bind("<FocusIn>", self._on_in, add="+")
        self.bind("<FocusOut>", self._on_out, add="+")
        if placeholder:
            self._on_out()

    def _on_in(self, _e=None):
        if self._showing_ph:
            self.delete(0, "end")
            self.configure(fg=C["text"])
            self._showing_ph = False

    def _on_out(self, _e=None):
        if self._showing_ph:
            return
        if not super().get():
            self._showing_ph = True
            self.insert(0, self._placeholder)
            self.configure(fg=C["muted"])

    def value(self):
        return "" if self._showing_ph else super().get()

    def set_value(self, text):
        self._showing_ph = False
        self.delete(0, "end")
        if text:
            self.insert(0, str(text))
            self.configure(fg=C["text"])
        else:
            self._on_out()


class ScrollArea(tk.Frame):
    """深色滚动容器：内容放进 .inner。"""

    def __init__(self, parent, bg=None):
        bg = bg or C["panel"]
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, width=1, height=1)
        self.vsb = ttk.Scrollbar(self, orient="vertical", style="Dark.Vertical.TScrollbar",
                                 command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self._win, width=e.width))

    def scroll(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def bind_wheel(self):
        """让内容区内所有子控件都能滚轮滚动。"""
        def walk(widget):
            widget.bind("<MouseWheel>", self.scroll, add="+")
            for child in widget.winfo_children():
                walk(child)
        walk(self.inner)


# ================================================================== 组件规格
SPEC = {
    "button": dict(label="按钮", hint="tk.Button", w=104, h=34,
                   props=dict(text="按钮", size=10),
                   fields=[("text", "文字", "str"), ("size", "字号", "int")]),
    "label": dict(label="标签", hint="tk.Label", w=96, h=26,
                  props=dict(text="标签", size=10),
                  fields=[("text", "文字", "str"), ("size", "字号", "int")]),
    "entry": dict(label="输入框", hint="tk.Entry", w=170, h=28,
                  props=dict(text="", password=False),
                  fields=[("text", "初始文字", "str"), ("password", "密码框", "bool")]),
    "text": dict(label="多行文本", hint="tk.Text", w=230, h=110,
                 props=dict(text=""),
                 fields=[("text", "初始内容", "str")]),
    "checkbutton": dict(label="复选框", hint="tk.Checkbutton", w=116, h=28,
                        props=dict(text="选项", checked=False),
                        fields=[("text", "文字", "str"), ("checked", "默认选中", "bool")]),
    "radiobutton": dict(label="单选框", hint="tk.Radiobutton", w=116, h=28,
                        props=dict(text="选项", checked=False),
                        fields=[("text", "文字", "str"), ("checked", "默认选中", "bool")]),
    "combobox": dict(label="下拉框", hint="ttk.Combobox", w=170, h=30,
                     props=dict(items="选项A,选项B,选项C", value="选项A"),
                     fields=[("items", "选项(逗号)", "str"), ("value", "默认项", "str")]),
    "listbox": dict(label="列表", hint="tk.Listbox", w=170, h=120,
                    props=dict(items="选项A,选项B,选项C"),
                    fields=[("items", "选项(逗号)", "str")]),
    "scale": dict(label="滑块", hint="tk.Scale", w=190, h=44,
                  props=dict(vmin=0, vmax=100, orient="horizontal"),
                  fields=[("vmin", "最小值", "int"), ("vmax", "最大值", "int"),
                          ("orient", "方向", "choice:horizontal|vertical")]),
    "spinbox": dict(label="数字框", hint="tk.Spinbox", w=110, h=28,
                    props=dict(vmin=0, vmax=100, step=1),
                    fields=[("vmin", "最小值", "int"), ("vmax", "最大值", "int"),
                            ("step", "步长", "int")]),
    "progressbar": dict(label="进度条", hint="ttk.Progressbar", w=190, h=22,
                        props=dict(value=40, orient="horizontal"),
                        fields=[("value", "进度(0-100)", "int"),
                                ("orient", "方向", "choice:horizontal|vertical")]),
    "frame": dict(label="容器", hint="tk.Frame", w=210, h=120,
                  props=dict(bg="#eaeef5"),
                  fields=[("bg", "背景色", "str")]),
    "labelframe": dict(label="分组框", hint="tk.LabelFrame", w=230, h=140,
                       props=dict(text="分组"),
                       fields=[("text", "标题", "str")]),
    "separator": dict(label="分隔线", hint="ttk.Separator", w=210, h=6,
                      props=dict(orient="horizontal"),
                      fields=[("orient", "方向", "choice:horizontal|vertical")]),
}

PREFIX = {
    "button": "btn", "label": "lbl", "entry": "ent", "text": "txt",
    "checkbutton": "ck", "radiobutton": "rd", "combobox": "cbo", "listbox": "lst",
    "scale": "scl", "spinbox": "spn", "progressbar": "prg", "frame": "frm",
    "labelframe": "lf", "separator": "sep",
}

RESERVED = set(dir(tk.Tk)) | {"var_", "self", "tk", "ttk"}


# ================================================================== 预览控件
def build_preview(parent, item):
    """按设计稿造一个“长得像”的预览控件（不绑定真实行为）。"""
    t = item["type"]
    p = {k: (unescape_text(v) if isinstance(v, str) else v)
         for k, v in item["props"].items()}
    size = _to_int(p.get("size"), 10)
    font = (UI_FONT_NAME, size)

    if t == "button":
        w = tk.Button(parent, text=str(p.get("text", "")), font=font)
    elif t == "label":
        w = tk.Label(parent, text=str(p.get("text", "")), font=font,
                     anchor="w", justify="left")
    elif t == "entry":
        w = tk.Entry(parent, font=font)
        if p.get("password"):
            w.configure(show="*")
        if p.get("text"):
            w.insert(0, str(p.get("text")))
    elif t == "text":
        w = tk.Text(parent, wrap="word")
        if p.get("text"):
            w.insert("1.0", str(p.get("text")))
    elif t == "checkbutton":
        var = tk.BooleanVar(value=bool(p.get("checked")))
        w = tk.Checkbutton(parent, text=str(p.get("text", "")), variable=var,
                           font=font, anchor="w")
        w._keep = var
    elif t == "radiobutton":
        var = tk.IntVar(value=1 if p.get("checked") else 0)
        w = tk.Radiobutton(parent, text=str(p.get("text", "")), variable=var,
                           value=1, font=font, anchor="w")
        w._keep = var
    elif t == "combobox":
        values = split_items(p.get("items"))
        w = ttk.Combobox(parent, values=values, state="readonly")
        if values:
            sel = str(p.get("value") or values[0])
            w.set(sel if sel in values else values[0])
    elif t == "listbox":
        w = tk.Listbox(parent)
        for value in split_items(p.get("items")):
            w.insert("end", value)
    elif t == "scale":
        w = tk.Scale(parent, from_=_to_int(p.get("vmin"), 0),
                     to=_to_int(p.get("vmax"), 100),
                     orient=str(p.get("orient", "horizontal")))
    elif t == "spinbox":
        w = tk.Spinbox(parent, from_=_to_int(p.get("vmin"), 0),
                       to=_to_int(p.get("vmax"), 100),
                       increment=_to_int(p.get("step"), 1))
    elif t == "progressbar":
        w = ttk.Progressbar(parent, maximum=100, value=_to_int(p.get("value"), 40),
                            orient=str(p.get("orient", "horizontal")),
                            mode="determinate")
    elif t == "frame":
        w = tk.Frame(parent, bg=str(p.get("bg") or "#eaeef5"))
    elif t == "labelframe":
        w = tk.LabelFrame(parent, text=str(p.get("text") or "分组"))
    elif t == "separator":
        w = ttk.Separator(parent, orient=str(p.get("orient", "horizontal")))
    else:
        w = tk.Label(parent, text="?", bg="#ffecec")

    # 设计态不让用户直接编辑内容（预览控件只负责“长得像”）
    try:
        w.bind("<Key>", lambda e: "break")
    except Exception:
        pass
    return w


# ================================================================== 代码生成
def _widget_lines(item, handlers):
    t = item["type"]
    n = item["name"]
    p = {k: (unescape_text(v) if isinstance(v, str) else v)
         for k, v in item["props"].items()}
    out = []

    if t == "button":
        out.append("self.%s = tk.Button(self, text=%s, font=%s)"
                   % (n, q(p.get("text", "")), font_literal(_to_int(p.get("size"), 10))))
    elif t == "label":
        out.append("self.%s = tk.Label(self, text=%s, font=%s, anchor=\"w\")"
                   % (n, q(p.get("text", "")), font_literal(_to_int(p.get("size"), 10))))
    elif t == "entry":
        extra = ""
        if p.get("password"):
            extra = ", show=\"*\""
        out.append("self.%s = tk.Entry(self, font=%s%s)"
                   % (n, font_literal(_to_int(p.get("size"), 10)), extra))
        if p.get("text"):
            out.append("self.%s.insert(0, %s)" % (n, q(p.get("text"))))
    elif t == "text":
        out.append("self.%s = tk.Text(self, wrap=\"word\")" % n)
        if p.get("text"):
            out.append("self.%s.insert(\"1.0\", %s)" % (n, q(p.get("text"))))
    elif t == "checkbutton":
        out.append("self.var_%s = tk.BooleanVar(value=%s)"
                   % (n, "True" if p.get("checked") else "False"))
        out.append("self.%s = tk.Checkbutton(self, text=%s, variable=self.var_%s, font=%s)"
                   % (n, q(p.get("text", "")), n, font_literal(_to_int(p.get("size"), 10))))
    elif t == "radiobutton":
        out.append("self.var_%s = tk.IntVar(value=%s)"
                   % (n, "1" if p.get("checked") else "0"))
        out.append("self.%s = tk.Radiobutton(self, text=%s, variable=self.var_%s, value=1, font=%s)"
                   % (n, q(p.get("text", "")), n, font_literal(_to_int(p.get("size"), 10))))
    elif t == "combobox":
        values = split_items(p.get("items"))
        out.append("self.%s = ttk.Combobox(self, values=[%s], state=\"readonly\")"
                   % (n, ", ".join(q(v) for v in values)))
        if values:
            sel = str(p.get("value") or values[0])
            out.append("self.%s.set(%s)" % (n, q(sel if sel in values else values[0])))
    elif t == "listbox":
        out.append("self.%s = tk.Listbox(self)" % n)
        values = split_items(p.get("items"))
        if values:
            out.append("for _item in [%s]:" % ", ".join(q(v) for v in values))
            out.append("    self.%s.insert(\"end\", _item)" % n)
    elif t == "scale":
        out.append("self.%s = tk.Scale(self, from_=%d, to=%d, orient=%s)"
                   % (n, _to_int(p.get("vmin"), 0), _to_int(p.get("vmax"), 100),
                      q(p.get("orient", "horizontal"))))
    elif t == "spinbox":
        out.append("self.%s = tk.Spinbox(self, from_=%d, to=%d, increment=%d)"
                   % (n, _to_int(p.get("vmin"), 0), _to_int(p.get("vmax"), 100),
                      _to_int(p.get("step"), 1)))
    elif t == "progressbar":
        out.append("self.%s = ttk.Progressbar(self, maximum=100, value=%d, orient=%s, mode=\"determinate\")"
                   % (n, _to_int(p.get("value"), 40), q(p.get("orient", "horizontal"))))
    elif t == "frame":
        out.append("self.%s = tk.Frame(self, bg=%s)" % (n, q(p.get("bg") or "#eaeef5")))
    elif t == "labelframe":
        out.append("self.%s = tk.LabelFrame(self, text=%s)"
                   % (n, q(p.get("text") or "分组")))
    elif t == "separator":
        out.append("self.%s = ttk.Separator(self, orient=%s)"
                   % (n, q(p.get("orient", "horizontal"))))
    else:
        out.append("# 未知控件类型：%s" % t)
        return out

    out.append("self.%s.place(x=%d, y=%d, width=%d, height=%d)"
               % (n, item["x"], item["y"], item["w"], item["h"]))

    if t == "button":
        handler = "on_%s_click" % n
        out.append("self.%s.configure(command=self.%s)" % (n, handler))
        handlers.append(handler)
    return out


def generate_code(doc):
    width = _to_int(doc.get("width"), 700)
    height = _to_int(doc.get("height"), 460)
    title = doc.get("title") or "我的窗口"
    bg = doc.get("bg") or "#f5f6f8"

    lines = [
        "# -*- coding: utf-8 -*-",
        "# 由 GuiBuilder %s 生成 · %s" % (APP_VERSION, time.strftime("%Y-%m-%d %H:%M")),
        '"""%s —— 界面代码，可直接运行，也可以把 App 类搬进现有项目。"""' % title.replace('"""', "'''"),
        "",
        "import tkinter as tk",
        "from tkinter import ttk",
        "",
        "",
        "class App(tk.Tk):",
        "    def __init__(self):",
        "        super().__init__()",
        "        self.title(%s)" % q(title),
        '        self.geometry("%dx%d")' % (width, height),
        "        self.configure(bg=%s)" % q(bg),
        "        self._build()",
        "",
        "    def _build(self):",
    ]

    handlers = []
    widgets = doc.get("widgets") or []
    if not widgets:
        lines.append("        pass")
    for item in widgets:
        lines.append("        # %s：%s" % (SPEC.get(item["type"], {}).get("label", "控件"),
                                          item["name"]))
        for chunk in _widget_lines(item, handlers):
            lines.append("        " + chunk)
        lines.append("")

    if handlers:
        lines.append("    # ---------------- 事件处理 ----------------")
        for handler in handlers:
            lines.append("    def %s(self):" % handler)
            lines.append("        pass")
            lines.append("")

    lines.append("")
    lines.append('if __name__ == "__main__":')
    lines.append("    App().mainloop()")
    return "\n".join(lines) + "\n"


# ================================================================== 主程序
class BuilderApp:
    def __init__(self, root):
        self.root = root
        try:
            dpi = float(root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        self.k = max(1.0, min(dpi / 96.0, 2.0))

        self.font_small = (UI_FONT_NAME, 9)
        self.font_bold = (UI_FONT_NAME, 11, "bold")
        self.font_name = (UI_FONT_NAME, 10, "bold")
        self.font_mono = (MONO_FONT_NAME, 10)

        self.doc = self._new_doc()
        self._sel = None
        self._widgets = {}
        self._drag = None
        self._undo = []
        self._ghost = None
        self._code_job = None
        self._next_uid = 1
        self._cascade = 0
        self._last_undo_key = None
        self._last_undo_time = 0.0
        self.var_snap = tk.BooleanVar(value=bool(load_config().get("snap", True)))

        self._setup_style()
        self._build()
        self._bind_keys()
        self.rebuild_surface()
        self._refresh_props()
        self._refresh_code(immediate=True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------------------------------------------------------- 文档
    def _new_doc(self):
        return {"title": "我的窗口", "width": 700, "height": 460,
                "bg": "#f5f6f8", "widgets": []}

    def _current(self):
        for item in self.doc["widgets"]:
            if item["id"] == self._sel:
                return item
        return None

    def _unique_name(self, wtype):
        prefix = PREFIX.get(wtype, "wid")
        used = {item["name"] for item in self.doc["widgets"]}
        i = 1
        while True:
            name = "%s_%d" % (prefix, i)
            if name not in used and name not in RESERVED:
                return name
            i += 1

    # ---------------------------------------------------------- 样式
    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        for orient in ("Vertical", "Horizontal"):
            style.configure("Dark.%s.TScrollbar" % orient,
                            background=C["panel2"], troughcolor=C["bg"],
                            bordercolor=C["bg"], darkcolor=C["panel2"],
                            lightcolor=C["panel2"], arrowcolor=C["muted"],
                            gripcount=0, arrowsize=12)
        style.configure("Dark.TCombobox",
                        fieldbackground=C["panel2"], background=C["panel2"],
                        foreground=C["text"], arrowcolor=C["muted"],
                        bordercolor=C["border"], lightcolor=C["panel2"],
                        darkcolor=C["panel2"], selectbackground=C["panel2"],
                        selectforeground=C["text"], padding=3)
        style.map("Dark.TCombobox",
                  fieldbackground=[("readonly", C["panel2"])],
                  foreground=[("readonly", C["text"])],
                  background=[("active", C["hover"])])
        self.root.option_add("*TCombobox*Listbox.background", C["panel2"])
        self.root.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    # ---------------------------------------------------------- 布局
    def _build(self):
        root = self.root
        root.title(APP_TITLE)
        root.configure(bg=C["bg"])

        bar = tk.Frame(root, bg=C["panel"])
        bar.pack(fill="x", side="top")
        bb = tk.Frame(bar, bg=C["panel"])
        bb.pack(fill="x", padx=14, pady=9)

        tk.Label(bb, text="GUI", bg=C["accent"], fg="#0b1220",
                 font=(UI_FONT_NAME, 12, "bold"), width=4, pady=1).pack(side="left")
        tbox = tk.Frame(bb, bg=C["panel"])
        tbox.pack(side="left", padx=10)
        tk.Label(tbox, text="界面生成器", bg=C["panel"], fg=C["text"],
                 font=(UI_FONT_NAME, 14, "bold")).pack(anchor="w")
        tk.Label(tbox, text="拖组件 → 调属性 → 生成 tkinter 代码", bg=C["panel"],
                 fg=C["muted"], font=self.font_small).pack(anchor="w")

        right = tk.Frame(bb, bg=C["panel"])
        right.pack(side="right")
        mk_button(right, "导出 .py", self.export_code, "ghost", True).pack(side="left")
        mk_button(right, "预览运行", self.preview_run, "primary", True).pack(side="left", padx=6)
        mk_button(right, "撤销", self.undo, "ghost", True).pack(side="left", padx=(10, 6))
        tk.Checkbutton(right, text="网格吸附", variable=self.var_snap,
                       command=self._on_snap, bg=C["panel"], fg=C["muted"],
                       selectcolor=C["panel2"], activebackground=C["panel"],
                       activeforeground=C["text"], bd=0, highlightthickness=0,
                       font=self.font_small).pack(side="left", padx=(0, 12))

        leftbar = tk.Frame(bb, bg=C["panel"])
        leftbar.pack(side="left", padx=(18, 0))
        mk_button(leftbar, "新建", self.new_project, "ghost", True).pack(side="left")
        mk_button(leftbar, "打开", self.open_project, "ghost", True).pack(side="left", padx=6)
        mk_button(leftbar, "保存", self.save_project, "ghost", True).pack(side="left")

        status = tk.Frame(root, bg=C["panel"])
        status.pack(fill="x", side="bottom")
        self.lbl_status = tk.Label(status, text="准备就绪：从左侧拖组件到画布", bg=C["panel"],
                                   fg=C["muted"], font=self.font_small, anchor="w")
        self.lbl_status.pack(side="left", padx=14, pady=6)
        self.lbl_env = tk.Label(status, text="", bg=C["panel"], fg=C["muted"],
                                font=self.font_small, anchor="e")
        self.lbl_env.pack(side="right", padx=14, pady=6)

        body = tk.Frame(root, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        body.columnconfigure(0, weight=0, minsize=int(168 * self.k))
        body.columnconfigure(1, weight=1)
        body.columnconfigure(2, weight=0, minsize=int(384 * self.k))
        body.rowconfigure(0, weight=1)

        # ----- 组件面板
        pal = tk.Frame(body, bg=C["panel"], width=int(168 * self.k),
                       highlightbackground=C["border"], highlightthickness=1)
        pal.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        pal.pack_propagate(False)
        head = tk.Frame(pal, bg=C["panel"])
        head.pack(fill="x", padx=12, pady=(12, 6))
        tk.Label(head, text="组件", bg=C["panel"], fg=C["text"],
                 font=self.font_bold).pack(side="left")
        tk.Label(head, text="拖到画布", bg=C["panel"], fg=C["muted"],
                 font=self.font_small).pack(side="right")
        self.pal_scroll = ScrollArea(pal, C["panel"])
        self.pal_scroll.pack(fill="both", expand=True, pady=(0, 8))
        self._build_palette()

        # ----- 设计视图
        viewwrap = tk.Frame(body, bg=C["panel"], highlightbackground=C["border"],
                            highlightthickness=1)
        viewwrap.grid(row=0, column=1, sticky="nsew")
        viewwrap.rowconfigure(0, weight=1)
        viewwrap.columnconfigure(0, weight=1)
        self.view = tk.Canvas(viewwrap, bg="#22252b", highlightthickness=0, bd=0)
        self.view.grid(row=0, column=0, sticky="nsew")
        vvs = ttk.Scrollbar(viewwrap, orient="vertical", style="Dark.Vertical.TScrollbar",
                            command=self.view.yview)
        vvs.grid(row=0, column=1, sticky="ns")
        vhs = ttk.Scrollbar(viewwrap, orient="horizontal", style="Dark.Horizontal.TScrollbar",
                            command=self.view.xview)
        vhs.grid(row=1, column=0, sticky="ew")
        self.view.configure(yscrollcommand=vvs.set, xscrollcommand=vhs.set)
        self.view.bind("<MouseWheel>", self._on_view_wheel)

        self.surface = tk.Canvas(self.view, bg="#ffffff", highlightthickness=0, bd=0,
                                 width=self.doc["width"], height=self.doc["height"])
        self._surface_item = self.view.create_window((16, 16), window=self.surface, anchor="nw")
        self._sync_view()
        self.surface.bind("<Button-1>", lambda e: self._select(None))

        self._build_overlay()

        # ----- 右侧：属性 + 代码
        rightp = tk.Frame(body, bg=C["panel"], width=int(384 * self.k),
                          highlightbackground=C["border"], highlightthickness=1)
        rightp.grid(row=0, column=2, sticky="ns")
        rightp.pack_propagate(False)

        paned = tk.PanedWindow(rightp, orient="vertical", bg=C["bg"], sashwidth=6,
                               bd=0, sashrelief="flat")
        paned.pack(fill="both", expand=True)

        props_box = tk.Frame(paned, bg=C["panel"])
        ph = tk.Frame(props_box, bg=C["panel"])
        ph.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(ph, text="属性", bg=C["panel"], fg=C["text"],
                 font=self.font_bold).pack(side="left")
        self.lbl_props = tk.Label(ph, text="", bg=C["panel"], fg=C["muted"],
                                  font=self.font_small)
        self.lbl_props.pack(side="right")
        self.props_scroll = ScrollArea(props_box, C["panel"])
        self.props_scroll.pack(fill="both", expand=True, pady=(0, 6))

        code_box = tk.Frame(paned, bg=C["panel"])
        ch = tk.Frame(code_box, bg=C["panel"])
        ch.pack(fill="x", padx=12, pady=(8, 4))
        tk.Label(ch, text="生成的代码", bg=C["panel"], fg=C["text"],
                 font=self.font_bold).pack(side="left")
        mk_button(ch, "复制", self.copy_code, "ghost", True).pack(side="right")
        mk_button(ch, "导出", self.export_code, "ghost", True).pack(side="right", padx=6)

        cwrap = tk.Frame(code_box, bg=C["console"])
        cwrap.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        cwrap.rowconfigure(0, weight=1)
        cwrap.columnconfigure(0, weight=1)
        self.code_text = tk.Text(cwrap, bg=C["console"], fg=C["text"], bd=0,
                                 highlightthickness=0, font=self.font_mono,
                                 insertbackground=C["text"], wrap="none",
                                 width=1, height=1, padx=10, pady=8, state="disabled")
        self.code_text.grid(row=0, column=0, sticky="nsew")
        cvs = ttk.Scrollbar(cwrap, orient="vertical", style="Dark.Vertical.TScrollbar",
                            command=self.code_text.yview)
        cvs.grid(row=0, column=1, sticky="ns")
        chs = ttk.Scrollbar(cwrap, orient="horizontal", style="Dark.Horizontal.TScrollbar",
                            command=self.code_text.xview)
        chs.grid(row=1, column=0, sticky="ew")
        self.code_text.configure(yscrollcommand=cvs.set, xscrollcommand=chs.set)
        self.code_text.tag_configure("kw", foreground="#7aa2f7")
        self.code_text.tag_configure("str", foreground="#9ece6a")
        self.code_text.tag_configure("com", foreground="#6f7684")

        paned.add(props_box, minsize=int(200 * self.k))
        paned.add(code_box, minsize=int(240 * self.k))

        self._update_env_label()

    def _update_env_label(self):
        try:
            self.lbl_env.configure(text="Python %s · v%s" % (sys.version.split()[0], APP_VERSION))
        except Exception:
            pass

    # ---------------------------------------------------------- 组件面板
    def _build_palette(self):
        inner = self.pal_scroll.inner
        for wtype, spec in SPEC.items():
            card = tk.Frame(inner, bg=C["panel2"], cursor="hand2")
            card.pack(fill="x", padx=10, pady=2)
            box = tk.Frame(card, bg=C["panel2"], cursor="hand2")
            box.pack(fill="x", padx=10, pady=6)
            lbl = tk.Label(box, text=spec["label"], bg=C["panel2"], fg=C["text"],
                           font=self.font_name, anchor="w", cursor="hand2")
            lbl.pack(fill="x")
            sub = tk.Label(box, text=spec["hint"], bg=C["panel2"], fg=C["muted"],
                           font=(UI_FONT_NAME, 8), anchor="w", cursor="hand2")
            sub.pack(fill="x")

            widgets = [card, box, lbl, sub]
            for w in widgets:
                w.bind("<Enter>", lambda e, ws=widgets: [x.configure(bg=C["hover"]) for x in ws])
                w.bind("<Leave>", lambda e, ws=widgets: [x.configure(bg=C["panel2"]) for x in ws])
                w.bind("<ButtonPress-1>", lambda e, t=wtype: self._palette_press(e, t))
                w.bind("<B1-Motion>", self._palette_motion)
                w.bind("<ButtonRelease-1>", lambda e, t=wtype: self._palette_release(e, t))
        self.pal_scroll.bind_wheel()

    def _palette_press(self, event, wtype):
        self._palette_type = wtype
        self._palette_moved = False
        try:
            ghost = tk.Toplevel(self.root)
            ghost.overrideredirect(True)
            ghost.attributes("-topmost", True)
            tk.Label(ghost, text=SPEC[wtype]["label"], bg=C["accent"], fg="#0b1220",
                     font=(UI_FONT_NAME, 9, "bold"), padx=10, pady=4).pack()
            ghost.geometry("+%d+%d" % (event.x_root + 14, event.y_root + 12))
            self._ghost = ghost
        except Exception:
            self._ghost = None

    def _palette_motion(self, event):
        self._palette_moved = True
        if self._ghost is not None:
            try:
                self._ghost.geometry("+%d+%d" % (event.x_root + 14, event.y_root + 12))
            except Exception:
                pass

    def _palette_release(self, event, wtype):
        if self._ghost is not None:
            try:
                self._ghost.destroy()
            except Exception:
                pass
            self._ghost = None
        spec = SPEC[wtype]
        sx = event.x_root - self.surface.winfo_rootx()
        sy = event.y_root - self.surface.winfo_rooty()
        inside = (0 <= sx <= self.doc["width"]) and (0 <= sy <= self.doc["height"])
        if inside:
            x = sx - spec["w"] // 2
            y = sy - spec["h"] // 2
        else:
            self._cascade = (self._cascade + 1) % 8
            x = 24 + self._cascade * 16
            y = 24 + self._cascade * 16
        self.add_widget(wtype, x, y)

    # ---------------------------------------------------------- 画布
    def _sync_view(self):
        w = int(self.doc["width"])
        h = int(self.doc["height"])
        self.surface.configure(width=w, height=h)
        self.view.configure(scrollregion=(0, 0, w + 36, h + 36))

    def _on_view_wheel(self, event):
        if event.state & 0x0004:  # Ctrl
            return "break"
        self.view.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def _build_overlay(self):
        self._ol = {}
        cursors = {"nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw",
                   "sw": "size_ne_sw", "n": "size_ns", "s": "size_ns",
                   "e": "size_we", "w": "size_we"}
        for name in ("top", "bottom", "left", "right"):
            self._ol[name] = tk.Frame(self.surface, bg=C["accent"])
        for edge in ("nw", "n", "ne", "e", "se", "s", "sw", "w"):
            handle = tk.Frame(self.surface, bg=C["accent"], highlightthickness=1,
                              highlightbackground="#ffffff")
            try:
                handle.configure(cursor=cursors[edge])
            except Exception:
                pass
            handle.bind("<ButtonPress-1>", lambda e, ed=edge: self._on_handle_press(e, ed))
            handle.bind("<B1-Motion>", self._on_handle_motion)
            handle.bind("<ButtonRelease-1>", self._on_handle_release)
            self._ol[edge] = handle

    def _hide_overlay(self):
        for w in self._ol.values():
            try:
                w.place_forget()
            except Exception:
                pass

    def _update_overlay(self):
        item = self._current()
        if item is None:
            self._hide_overlay()
            return
        x, y, w, h = item["x"], item["y"], item["w"], item["h"]
        self._ol["top"].place(x=x - 1, y=y - 1, width=w + 2, height=2)
        self._ol["bottom"].place(x=x - 1, y=y + h - 1, width=w + 2, height=2)
        self._ol["left"].place(x=x - 1, y=y - 1, width=2, height=h + 2)
        self._ol["right"].place(x=x + w - 1, y=y - 1, width=2, height=h + 2)
        spots = {
            "nw": (x, y), "n": (x + w // 2, y), "ne": (x + w, y),
            "e": (x + w, y + h // 2), "se": (x + w, y + h),
            "s": (x + w // 2, y + h), "sw": (x, y + h), "w": (x, y + h // 2),
        }
        size = 8
        for edge, (hx, hy) in spots.items():
            self._ol[edge].place(x=hx - size // 2, y=hy - size // 2, width=size, height=size)
        for w_ in self._ol.values():
            try:
                w_.lift()
            except Exception:
                pass

    def _draw_grid(self):
        self.surface.delete("grid")
        if not self.var_snap.get():
            return
        try:
            w, h = int(self.doc["width"]), int(self.doc["height"])
            for x in range(0, w + 1, GRID):
                self.surface.create_line(x, 0, x, h, fill="#eef1f6", tags="grid")
            for y in range(0, h + 1, GRID):
                self.surface.create_line(0, y, w, y, fill="#eef1f6", tags="grid")
            self.surface.tag_lower("grid")
        except Exception:
            pass

    def _draw_hint(self):
        self.surface.delete("hint")
        if self.doc["widgets"]:
            return
        try:
            self.surface.create_text(int(self.doc["width"]) // 2, int(self.doc["height"]) // 2,
                                     text="把左侧组件拖到这里", fill="#a9b2c0",
                                     font=(UI_FONT_NAME, 12), tags="hint")
            self.surface.tag_raise("hint")
        except Exception:
            pass

    def rebuild_surface(self):
        for w in self._widgets.values():
            try:
                w.destroy()
            except Exception:
                pass
        self._widgets.clear()
        for item in self.doc["widgets"]:
            try:
                widget = build_preview(self.surface, item)
            except Exception as exc:
                widget = tk.Label(self.surface, text="预览失败：%s" % exc, bg="#ffecec")
            widget.place(x=item["x"], y=item["y"], width=item["w"], height=item["h"])
            self._bind_item(widget, item)
            self._widgets[item["id"]] = widget
        self._draw_grid()
        self._draw_hint()
        self._update_overlay()
        self._sync_view()
        self._refresh_code()

    def _bind_item(self, widget, item):
        widget.bind("<ButtonPress-1>", lambda e, it=item: self._on_item_press(e, it))
        widget.bind("<B1-Motion>", lambda e, it=item: self._on_item_motion(e, it))
        widget.bind("<ButtonRelease-1>", lambda e, it=item: self._on_item_release(e, it))
        widget.bind("<Button-3>", lambda e, it=item: self._item_menu(e, it))

    # ---------------------------------------------------------- 选中 / 拖动
    def _select(self, wid):
        if wid == self._sel:
            self._update_overlay()
            return
        self._sel = wid
        self._update_overlay()
        self._refresh_props()

    def _on_item_press(self, event, item):
        self._select(item["id"])
        self._push_undo("move:%s" % item["id"])
        self._drag = {"mode": "move", "id": item["id"],
                      "px": event.x_root, "py": event.y_root,
                      "x": item["x"], "y": item["y"],
                      "w": item["w"], "h": item["h"]}
        return "break"

    def _on_item_motion(self, event, item):
        drag = self._drag
        if not drag or drag["mode"] != "move" or drag["id"] != item["id"]:
            return "break"
        dx = event.x_root - drag["px"]
        dy = event.y_root - drag["py"]
        nx = drag["x"] + dx
        ny = drag["y"] + dy
        if self.var_snap.get():
            nx = int(round(nx / SNAP)) * SNAP
            ny = int(round(ny / SNAP)) * SNAP
        nx = max(0, min(nx, int(self.doc["width"]) - item["w"]))
        ny = max(0, min(ny, int(self.doc["height"]) - item["h"]))
        if (nx, ny) != (item["x"], item["y"]):
            item["x"], item["y"] = nx, ny
            widget = self._widgets.get(item["id"])
            if widget is not None:
                widget.place_configure(x=nx, y=ny)
            self._update_overlay()
        return "break"

    def _on_item_release(self, event, item):
        if self._drag and self._drag["mode"] == "move":
            self._drag = None
            self._refresh_props()
            self._refresh_code()
        return "break"

    def _on_handle_press(self, event, edge):
        item = self._current()
        if item is None:
            return "break"
        self._push_undo("resize:%s" % item["id"])
        self._drag = {"mode": "resize", "edge": edge,
                      "px": event.x_root, "py": event.y_root,
                      "x": item["x"], "y": item["y"],
                      "w": item["w"], "h": item["h"]}
        return "break"

    def _on_handle_motion(self, event):
        drag = self._drag
        if not drag or drag["mode"] != "resize":
            return "break"
        item = self._current()
        if item is None:
            return "break"
        dx = event.x_root - drag["px"]
        dy = event.y_root - drag["py"]
        x, y, w, h = drag["x"], drag["y"], drag["w"], drag["h"]
        edge = drag["edge"]
        if "w" in edge:
            x += dx
            w -= dx
        if "e" in edge:
            w += dx
        if "n" in edge:
            y += dy
            h -= dy
        if "s" in edge:
            h += dy
        if w < 20:
            if "w" in edge:
                x = drag["x"] + drag["w"] - 20
            w = 20
        if h < 16:
            if "n" in edge:
                y = drag["y"] + drag["h"] - 16
            h = 16
        if self.var_snap.get():
            w = int(round(w / SNAP)) * SNAP
            h = int(round(h / SNAP)) * SNAP
        x = max(0, min(x, int(self.doc["width"]) - w))
        y = max(0, min(y, int(self.doc["height"]) - h))
        w = min(w, int(self.doc["width"]) - x)
        h = min(h, int(self.doc["height"]) - y)
        item["x"], item["y"], item["w"], item["h"] = x, y, w, h
        widget = self._widgets.get(item["id"])
        if widget is not None:
            widget.place_configure(x=x, y=y, width=w, height=h)
        self._update_overlay()
        return "break"

    def _on_handle_release(self, event):
        if self._drag and self._drag["mode"] == "resize":
            self._drag = None
            self._refresh_props()
            self._refresh_code()
        return "break"

    def _item_menu(self, event, item):
        self._select(item["id"])
        menu = tk.Menu(self.root, tearoff=0, bg=C["panel2"], fg=C["text"],
                       activebackground=C["accent"], activeforeground="#ffffff",
                       bd=0, font=self.font_small)
        menu.add_command(label="复制组件", command=self.duplicate)
        menu.add_command(label="前移一层", command=lambda: self.reorder(1))
        menu.add_command(label="后移一层", command=lambda: self.reorder(-1))
        menu.add_separator()
        menu.add_command(label="删除", command=self.delete_selected)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def reorder(self, delta):
        item = self._current()
        if item is None:
            return
        widgets = self.doc["widgets"]
        idx = widgets.index(item)
        new = idx + delta
        if not (0 <= new < len(widgets)):
            return
        self._push_undo("order")
        widgets[idx], widgets[new] = widgets[new], widgets[idx]
        self.rebuild_surface()

    # ---------------------------------------------------------- 增删改
    def add_widget(self, wtype, x=None, y=None):
        spec = SPEC.get(wtype)
        if not spec:
            return None
        self._push_undo("add")
        if x is None:
            self._cascade = (self._cascade + 1) % 8
            x = 24 + self._cascade * 16
            y = 24 + self._cascade * 16
        x = max(0, min(int(x), int(self.doc["width"]) - spec["w"]))
        y = max(0, min(int(y), int(self.doc["height"]) - spec["h"]))
        item = {
            "id": self._next_uid,
            "type": wtype,
            "name": self._unique_name(wtype),
            "x": x, "y": y, "w": spec["w"], "h": spec["h"],
            "props": copy.deepcopy(spec["props"]),
        }
        self._next_uid += 1
        self.doc["widgets"].append(item)
        self.rebuild_surface()
        self._select(item["id"])
        self._toast("已添加 %s（%s）" % (spec["label"], item["name"]))
        return item

    def delete_selected(self):
        item = self._current()
        if item is None:
            self._toast("先选中一个组件")
            return
        self._push_undo("delete")
        self.doc["widgets"].remove(item)
        self._sel = None
        self.rebuild_surface()
        self._refresh_props()
        self._toast("已删除 %s" % item["name"])

    def duplicate(self):
        item = self._current()
        if item is None:
            return
        self._push_undo("dup")
        copy_item = copy.deepcopy(item)
        copy_item["id"] = self._next_uid
        self._next_uid += 1
        copy_item["name"] = self._unique_name(item["type"])
        copy_item["x"] = min(item["x"] + 16, int(self.doc["width"]) - item["w"])
        copy_item["y"] = min(item["y"] + 16, int(self.doc["height"]) - item["h"])
        self.doc["widgets"].append(copy_item)
        self.rebuild_surface()
        self._select(copy_item["id"])
        self._toast("已复制为 %s" % copy_item["name"])

    def nudge(self, dx, dy):
        item = self._current()
        if item is None:
            return
        nx = max(0, min(item["x"] + dx, int(self.doc["width"]) - item["w"]))
        ny = max(0, min(item["y"] + dy, int(self.doc["height"]) - item["h"]))
        if (nx, ny) == (item["x"], item["y"]):
            return
        self._push_undo("nudge")
        item["x"], item["y"] = nx, ny
        widget = self._widgets.get(item["id"])
        if widget is not None:
            widget.place_configure(x=nx, y=ny)
        self._update_overlay()
        self._refresh_code()
        self._refresh_props()

    # ---------------------------------------------------------- 属性面板
    def _refresh_props(self):
        for w in self.props_scroll.inner.winfo_children():
            w.destroy()
        parent = self.props_scroll.inner
        item = self._current()
        if item is None:
            self.lbl_props.configure(text="窗口")
            self._section(parent, "窗口")
            self._text_field(parent, "标题", self.doc["title"],
                             lambda v: self._set_doc("title", v), live=False)
            self._int_field(parent, "宽度", self.doc["width"],
                            lambda v: self._set_doc_size(v, None), minimum=200)
            self._int_field(parent, "高度", self.doc["height"],
                            lambda v: self._set_doc_size(None, v), minimum=150)
            self._text_field(parent, "背景色", self.doc["bg"],
                             lambda v: self._set_doc("bg", v), live=False)
            tk.Label(parent, text="选中画布里的组件即可编辑它的属性。\n从左侧把组件拖进来开始设计。",
                     bg=C["panel"], fg=C["muted"], font=self.font_small,
                     justify="left").pack(anchor="w", padx=14, pady=(14, 6))
        else:
            spec = SPEC.get(item["type"], {})
            self.lbl_props.configure(text="%s · %s" % (spec.get("label", "?"), item["name"]))
            self._section(parent, spec.get("label", "组件"))
            self._text_field(parent, "名称", item["name"],
                             lambda v: self._set_name(item, v), live=False)
            self._int_field(parent, "X", item["x"],
                            lambda v: self._set_geom(item, "x", v))
            self._int_field(parent, "Y", item["y"],
                            lambda v: self._set_geom(item, "y", v))
            self._int_field(parent, "宽度", item["w"],
                            lambda v: self._set_geom(item, "w", v), minimum=20)
            self._int_field(parent, "高度", item["h"],
                            lambda v: self._set_geom(item, "h", v), minimum=16)
            for key, label, kind in spec.get("fields", []):
                self._prop_field(parent, item, key, label, kind)
        self.props_scroll.bind_wheel()

    def _section(self, parent, title):
        tk.Label(parent, text=title, bg=C["panel"], fg=C["text"],
                 font=self.font_bold).pack(anchor="w", padx=14, pady=(8, 2))

    def _row(self, parent, label):
        row = tk.Frame(parent, bg=C["panel"])
        row.pack(fill="x", padx=14, pady=3)
        tk.Label(row, text=label, bg=C["panel"], fg=C["muted"], font=self.font_small,
                 width=9, anchor="w").pack(side="left")
        return row

    def _text_field(self, parent, label, value, on_change, live=True):
        row = self._row(parent, label)
        entry = DarkEntry(row)
        entry.set_value(str(value))
        entry.pack(side="left", fill="x", expand=True)
        if live:
            entry.bind("<KeyRelease>", lambda e: on_change(entry.value()))
        else:
            entry.bind("<Return>", lambda e: on_change(entry.value()))
            entry.bind("<FocusOut>", lambda e: on_change(entry.value()))
        return entry

    def _int_field(self, parent, label, value, on_change, minimum=None):
        row = self._row(parent, label)
        entry = DarkEntry(row)
        entry.set_value(str(value))
        entry.pack(side="left", fill="x", expand=True)

        def apply(_e=None):
            raw = entry.value()
            num = _to_int(raw)
            if num is None:
                return
            if minimum is not None and num < minimum:
                num = minimum
            on_change(num)
        entry.bind("<KeyRelease>", apply)
        entry.bind("<Return>", apply)
        entry.bind("<FocusOut>", apply)
        return entry

    def _prop_field(self, parent, item, key, label, kind):
        value = item["props"].get(key)
        if kind == "bool":
            row = self._row(parent, label)
            var = tk.BooleanVar(value=bool(value))
            cb = tk.Checkbutton(row, variable=var, bg=C["panel"],
                                activebackground=C["panel"], selectcolor=C["panel2"],
                                bd=0, highlightthickness=0,
                                command=lambda: self._set_prop(item, key, var.get()))
            cb.pack(side="left")
        elif kind.startswith("choice:"):
            options = kind.split(":", 1)[1].split("|")
            row = self._row(parent, label)
            box = ttk.Combobox(row, values=options, state="readonly",
                               style="Dark.TCombobox", width=12)
            box.set(str(value if value in options else options[0]))
            box.pack(side="left")
            box.bind("<<ComboboxSelected>>",
                     lambda e: self._set_prop(item, key, box.get()))
        elif kind == "int":
            self._int_field(parent, label, value if value is not None else 0,
                            lambda v: self._set_prop(item, key, v))
        else:
            self._text_field(parent, label, "" if value is None else value,
                             lambda v: self._set_prop(item, key, v))

    # ---------------------------------------------------------- 属性写回
    def _set_doc(self, key, value):
        value = str(value)
        if self.doc.get(key) == value:
            return
        self._push_undo("doc:%s" % key)
        self.doc[key] = value
        if key == "bg":
            self.surface.configure(bg=value)
        self._refresh_code()

    def _set_doc_size(self, width, height):
        changed = False
        if width is not None and int(width) != int(self.doc["width"]):
            self._push_undo("doc:width")
            self.doc["width"] = int(width)
            changed = True
        if height is not None and int(height) != int(self.doc["height"]):
            self._push_undo("doc:height")
            self.doc["height"] = int(height)
            changed = True
        if not changed:
            return
        self._sync_view()
        self._draw_grid()
        self._draw_hint()
        for item in self.doc["widgets"]:
            nx = max(0, min(item["x"], int(self.doc["width"]) - item["w"]))
            ny = max(0, min(item["y"], int(self.doc["height"]) - item["h"]))
            if (nx, ny) != (item["x"], item["y"]):
                item["x"], item["y"] = nx, ny
                widget = self._widgets.get(item["id"])
                if widget is not None:
                    widget.place_configure(x=nx, y=ny)
        self._update_overlay()
        self._refresh_code()

    def _set_geom(self, item, key, value):
        value = int(value)
        if key in ("w", "h"):
            value = max(20, value)
        else:
            value = max(0, value)
        if item[key] == value:
            return
        self._push_undo("geom:%s:%s" % (item["id"], key))
        item[key] = value
        if key in ("x", "y"):
            item[key] = min(value, int(self.doc["width" if key == "x" else "height"])
                            - item["w" if key == "x" else "h"])
        widget = self._widgets.get(item["id"])
        if widget is not None:
            widget.place_configure(x=item["x"], y=item["y"],
                                   width=item["w"], height=item["h"])
        self._update_overlay()
        self._refresh_code()

    def _set_prop(self, item, key, value):
        if isinstance(value, str) and key in ("vmin", "vmax", "step", "value", "size"):
            num = _to_int(value)
            if num is None:
                return
            value = num
        if item["props"].get(key) == value:
            return
        self._push_undo("prop:%s:%s" % (item["id"], key))
        item["props"][key] = value
        self.rebuild_surface()
        self._refresh_props_label(item)

    def _refresh_props_label(self, item):
        spec = SPEC.get(item["type"], {})
        try:
            self.lbl_props.configure(text="%s · %s" % (spec.get("label", "?"), item["name"]))
        except Exception:
            pass

    def _set_name(self, item, raw):
        name = re.sub(r"[^0-9A-Za-z_]", "_", str(raw)).strip("_")
        if not name:
            return
        if name[0].isdigit():
            name = "w_" + name
        used = {it["name"] for it in self.doc["widgets"] if it is not item}
        base = name
        i = 2
        while name in used or name in RESERVED:
            name = "%s_%d" % (base, i)
            i += 1
        if item["name"] == name:
            return
        self._push_undo("name:%s" % item["id"])
        item["name"] = name
        self._refresh_props_label(item)
        self._refresh_code()
        self._refresh_props()

    # ---------------------------------------------------------- 撤销
    def _push_undo(self, key=None):
        now = time.time()
        if key and key == self._last_undo_key and now - self._last_undo_time < 1.2:
            self._last_undo_time = now
            return
        snap = copy.deepcopy(self.doc)
        if self._undo and self._undo[-1] == snap:
            self._last_undo_key = key
            self._last_undo_time = now
            return
        self._undo.append(snap)
        if len(self._undo) > 50:
            self._undo.pop(0)
        self._last_undo_key = key
        self._last_undo_time = now

    def undo(self):
        if not self._undo:
            self._toast("没有可撤销的操作")
            return
        self.doc = self._undo.pop()
        self._last_undo_key = None
        self._sel = None
        self._sync_view()
        self.rebuild_surface()
        self._refresh_props()
        self._toast("已撤销")

    # ---------------------------------------------------------- 代码
    def _refresh_code(self, immediate=False):
        if self._code_job:
            try:
                self.root.after_cancel(self._code_job)
            except Exception:
                pass
            self._code_job = None
        if immediate:
            self._update_code()
        else:
            self._code_job = self.root.after(120, self._update_code)

    def _update_code(self):
        self._code_job = None
        code = generate_code(self.doc)
        try:
            self.code_text.configure(state="normal")
            self.code_text.delete("1.0", "end")
            self.code_text.insert("1.0", code)
            self._colorize()
            self.code_text.configure(state="disabled")
        except Exception:
            pass

    def _colorize(self):
        """极简高亮：注释 / 字符串 / 关键字。"""
        try:
            self.code_text.tag_remove("com", "1.0", "end")
            self.code_text.tag_remove("kw", "1.0", "end")
            self.code_text.tag_remove("str", "1.0", "end")
            text = self.code_text.get("1.0", "end-1c")
            for m in re.finditer(r'"[^"\n]*"', text):
                self._tag_span("str", m.start(), m.end(), text)
            for m in re.finditer(r"(?m)^\s*#.*$", text):
                self._tag_span("com", m.start(), m.end(), text)
            for m in re.finditer(r"\b(import|from|class|def|self|return|if|else|for|in|True|False|None)\b", text):
                self._tag_span("kw", m.start(), m.end(), text)
        except Exception:
            pass

    def _tag_span(self, tag, start, end, text):
        try:
            self.code_text.tag_add(tag, "1.0+%dc" % start, "1.0+%dc" % end)
        except Exception:
            pass

    def copy_code(self):
        code = generate_code(self.doc)
        self.root.clipboard_clear()
        self.root.clipboard_append(code)
        self._toast("代码已复制到剪贴板")

    def _code_or_warn(self):
        code = generate_code(self.doc)
        try:
            compile(code, "<generated>", "exec")
        except SyntaxError as exc:
            messagebox.showerror(APP_NAME, "生成的代码有语法错误：\n%s" % exc)
            return None
        return code

    def export_code(self):
        code = self._code_or_warn()
        if code is None:
            return
        path = filedialog.asksaveasfilename(
            title="导出 Python 代码", defaultextension=".py",
            initialfile=(self.doc.get("title") or "app") + ".py",
            initialdir=str(BASE_DIR),
            filetypes=[("Python 文件", "*.py"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            Path(path).write_text(code, "utf-8")
            self._toast("已导出：%s" % Path(path).name)
        except Exception as exc:
            messagebox.showerror(APP_NAME, "导出失败：\n%s" % exc)

    def preview_run(self):
        code = self._code_or_warn()
        if code is None:
            return
        tmp = Path(tempfile.gettempdir()) / "guibuilder_preview.py"
        try:
            tmp.write_text(code, "utf-8")
        except Exception as exc:
            messagebox.showerror(APP_NAME, "写入临时文件失败：\n%s" % exc)
            return
        exe = sys.executable
        candidate = exe.replace("python.exe", "pythonw.exe")
        if os.path.exists(candidate):
            exe = candidate
        kwargs = {}
        if IS_WIN:
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:
            subprocess.Popen([exe, str(tmp)], **kwargs)
            self._toast("已弹出预览窗口（改完代码再点一次）")
        except Exception as exc:
            messagebox.showerror(APP_NAME, "启动预览失败：\n%s" % exc)

    # ---------------------------------------------------------- 项目
    def new_project(self):
        if self.doc["widgets"] and not messagebox.askyesno(APP_NAME, "新建会清空当前设计，继续？"):
            return
        self.doc = self._new_doc()
        self._sel = None
        self._undo.clear()
        self._next_uid = 1
        self.surface.configure(bg=self.doc["bg"])
        self._sync_view()
        self.rebuild_surface()
        self._refresh_props()
        self._toast("已新建空白设计")

    def save_project(self):
        path = filedialog.asksaveasfilename(
            title="保存设计", defaultextension=".gbproj.json",
            initialfile=(self.doc.get("title") or "design") + ".gbproj.json",
            initialdir=str(BASE_DIR),
            filetypes=[("GuiBuilder 设计", "*.gbproj.json"), ("JSON", "*.json")])
        if not path:
            return
        try:
            Path(path).write_text(json.dumps(self.doc, ensure_ascii=False, indent=2), "utf-8")
            self._toast("设计已保存：%s" % Path(path).name)
        except Exception as exc:
            messagebox.showerror(APP_NAME, "保存失败：\n%s" % exc)

    def open_project(self):
        path = filedialog.askopenfilename(
            title="打开设计", initialdir=str(BASE_DIR),
            filetypes=[("GuiBuilder 设计", "*.gbproj.json"), ("JSON", "*.json")])
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text("utf-8"))
        except Exception as exc:
            messagebox.showerror(APP_NAME, "读取失败：\n%s" % exc)
            return
        if not isinstance(data, dict) or "widgets" not in data:
            messagebox.showerror(APP_NAME, "这不是 GuiBuilder 设计文件")
            return
        doc = self._new_doc()
        doc.update({k: data.get(k, doc[k]) for k in ("title", "width", "height", "bg")})
        doc["width"] = _to_int(doc["width"], 700)
        doc["height"] = _to_int(doc["height"], 460)
        widgets = []
        max_id = 0
        for raw in data.get("widgets") or []:
            if not isinstance(raw, dict) or raw.get("type") not in SPEC:
                continue
            spec = SPEC[raw["type"]]
            wid = _to_int(raw.get("id"), 0) or (len(widgets) + 1)
            max_id = max(max_id, wid)
            item = {
                "id": wid,
                "type": raw["type"],
                "name": str(raw.get("name") or "%s_%d" % (PREFIX[raw["type"]], wid)),
                "x": max(0, _to_int(raw.get("x"), 20)),
                "y": max(0, _to_int(raw.get("y"), 20)),
                "w": max(20, _to_int(raw.get("w"), spec["w"])),
                "h": max(16, _to_int(raw.get("h"), spec["h"])),
                "props": copy.deepcopy(spec["props"]),
            }
            for k, v in (raw.get("props") or {}).items():
                item["props"][k] = v
            widgets.append(item)
        doc["widgets"] = widgets
        self.doc = doc
        self._next_uid = max_id + 1
        self._sel = None
        self._undo.clear()
        self.surface.configure(bg=doc["bg"])
        self._sync_view()
        self.rebuild_surface()
        self._refresh_props()
        self._toast("已打开：%s" % Path(path).name)

    # ---------------------------------------------------------- 杂项
    def _on_snap(self):
        self._draw_grid()
        self._toast("网格吸附：%s" % ("开" if self.var_snap.get() else "关"))

    def _typing_focus(self):
        try:
            w = self.root.focus_get()
        except Exception:
            w = None
        return isinstance(w, (tk.Entry, tk.Text, ttk.Combobox))

    def _bind_keys(self):
        self.root.bind("<Delete>", lambda e: None if self._typing_focus() else self.delete_selected())
        self.root.bind("<Control-z>", lambda e: self.undo())
        self.root.bind("<Control-d>", lambda e: self.duplicate())
        self.root.bind("<Control-s>", lambda e: self.save_project())
        self.root.bind("<Control-e>", lambda e: self.export_code())
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.root.bind("<%s>" % key,
                           lambda e, dx=dx, dy=dy: None if self._typing_focus() else self.nudge(dx, dy))
            self.root.bind("<Shift-%s>" % key,
                           lambda e, dx=dx, dy=dy: None if self._typing_focus() else self.nudge(dx * 10, dy * 10))

    def _toast(self, msg, ms=2600):
        try:
            self.lbl_status.configure(text=msg)
            if getattr(self, "_toast_job", None):
                self.root.after_cancel(self._toast_job)
            self._toast_job = self.root.after(
                ms, lambda: self.lbl_status.configure(text="准备就绪：从左侧拖组件到画布"))
        except Exception:
            pass

    def on_close(self):
        cfg = {"geometry": self.root.geometry(), "snap": bool(self.var_snap.get())}
        save_config(cfg)
        try:
            if self._ghost is not None:
                self._ghost.destroy()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass


# ================================================================== 启动
def init_scaling(root):
    try:
        dpi = float(root.winfo_fpixels("1i"))
    except Exception:
        dpi = 96.0
    if not (72.0 <= dpi <= 400.0):
        dpi = 96.0
    try:
        root.tk.call("tk", "scaling", dpi / 72.0)
    except Exception:
        pass
    return dpi


def apply_geometry(root, cfg):
    geo = cfg.get("geometry")
    if isinstance(geo, str) and re.match(r"^\d+x\d+([+-]-?\d+[+-]-?\d+)?$", geo):
        try:
            root.geometry(geo)
            return
        except Exception:
            pass
    try:
        dpi = float(root.winfo_fpixels("1i"))
    except Exception:
        dpi = 96.0
    k = max(1.0, min(dpi / 96.0, 2.0))
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    w = min(int(1360 * k), int(sw * 0.95))
    h = min(int(840 * k), int(sh * 0.93))
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 2 - int(16 * k))
    root.geometry("%dx%d+%d+%d" % (w, h, x, y))
    root.minsize(int(1140 * k), int(700 * k))


def main():
    global UI_FONT_NAME, MONO_FONT_NAME
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                import ctypes
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    root = tk.Tk()
    root.withdraw()
    UI_FONT_NAME = pick_font_name(
        ["Microsoft YaHei UI", "Microsoft YaHei", "微软雅黑", "Segoe UI"], "Segoe UI")
    MONO_FONT_NAME = pick_font_name(
        ["Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New"], "Courier New")
    init_scaling(root)
    apply_geometry(root, load_config())
    BuilderApp(root)
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
