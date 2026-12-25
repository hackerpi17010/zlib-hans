#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""zlib-comb launcher: Tkinter UI, account manager, tools."""

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import font as tkfont
    from tkinter import ttk
except ImportError:
    sys.stderr.write("缺少 tkinter，请先执行：sudo apt install python3-tk\n")
    raise SystemExit(1)

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "lib"))
import account as zaccount  # noqa: E402

BUILD_ASAR = ROOT / "build" / "app.asar"
BUILD_STATE = ROOT / "state" / "build.json"
LAUNCH_LOG = ROOT / "state" / "gui-launch.log"
ICON = ROOT / "assets" / "icon.png"
CLI = ROOT / "zlib-comb"

BG = "#13151a"
SIDEBAR = "#15181e"
PANEL = "#1a1d23"
INPUT = "#15181d"
HOVER = "#232830"
BORDER = "#2c323c"
TEXT = "#d9dee7"
MUTED = "#7f8897"
ACCENT = "#7fa7e8"
ACCENT_HOVER = "#95b8f2"
WARN = "#d7b36a"
OK = "#8bbf95"
ERROR = "#e07a7a"
DANGER_BG = "#332127"

MODES = [
    ("current", "跟随软件设置"),
    ("clearnet", "直连"),
    ("vless", "VLESS"),
    ("auto", "自动"),
    ("tor", "Tor"),
]


def path_size(path):
    path = Path(path)
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
        if not path.is_dir():
            return 0
    except OSError:
        return 0
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                full = os.path.join(root, name)
                if not os.path.islink(full):
                    total += os.lstat(full).st_size
            except OSError:
                pass
    return total


def human_size(num_bytes):
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if value >= 100 or unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


CACHE_DIR_NAMES = ("Cache", "Code Cache", "GPUCache", "DawnWebGPUCache", "DawnGraphiteCache")
LOG_NAMES = ("logs", "app.logs.txt.zst")


def user_profile_dir():
    return Path.home() / ".config" / "Z-Library"


def disk_usage_report():
    try:
        source = Path(json.loads(BUILD_STATE.read_text(encoding="utf-8")).get("sourceDir") or "/opt/Z-Library")
    except Exception:
        source = Path("/opt/Z-Library")
    data = user_profile_dir()
    lines = [f"原版 {human_size(path_size(source))}"]
    for label, rel in (("代理", "resources/proxies"), ("代码包", "resources/app.asar"), ("语言包", "locales")):
        candidate = source / rel
        if candidate.exists():
            lines.append(f"  {label} {human_size(path_size(candidate))}")
    lines.append(f"汉化副本 {human_size(path_size(ROOT / 'build'))}")
    cache_total = sum(path_size(data / name) for name in CACHE_DIR_NAMES + LOG_NAMES)
    lines.append(f"用户数据 {human_size(path_size(data))}")
    lines.append(f"  可清理缓存 {human_size(cache_total)}")
    return "\n".join(lines)


def clear_user_caches():
    if subprocess.run(["pgrep", "-x", "Z-Library"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Z-Library 正在运行，请先退出。")
    data = user_profile_dir()
    freed = 0
    for name in CACHE_DIR_NAMES + LOG_NAMES:
        target = data / name
        if not target.exists() or target.is_symlink():
            continue
        freed += path_size(target)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    return freed


def display_name(acc):
    info = acc.get("info") or {}
    return (
        acc.get("label")
        or acc.get("name")
        or acc.get("email")
        or info.get("user_name")
        or f"账号 {acc.get('id', '')}"
    )


def full_link(url, info):
    if not url:
        return ""
    if url.startswith("http://") or url.startswith("https://"):
        return url
    base = (info or {}).get("base") or ""
    if url.startswith("/") and base:
        return base.rstrip("/") + url
    return url


def open_uri(uri):
    try:
        subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as error:
        print(f"打开链接失败：{error}", file=sys.stderr)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("zlibcomb")
        self.geometry("980x640")
        self.minsize(860, 560)
        self.configure(bg=BG)
        families = set(tkfont.families(self))
        self.font_family = next(
            (name for name in ("Noto Sans Mono CJK SC", "Noto Sans Mono", "DejaVu Sans Mono") if name in families),
            "DejaVu Sans Mono",
        )
        self._ui_queue = queue.Queue()
        self._job_busy = False
        self._account_busy = False
        self._accounts = {"version": 1, "activeId": None, "accounts": []}
        self._selected_id = None
        self._row_ids = []
        self._probe_window = None
        self._probe_status = None
        self._probe_canvas = None
        self._probe_fill = None
        self._probe_close_btn = None
        self._launch_proc = None
        self._launch_started = 0.0
        self._account_widgets = []
        self._job_widgets = []
        self._tool_buttons = []
        self._show_icon()
        self._setup_style()
        self._build_sidebar()
        self.main_area = tk.Frame(self, bg=BG)
        self.main_area.pack(side="left", fill="both", expand=True)
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(self.main_area, textvariable=self.status_var, bg=PANEL, fg=MUTED,
                                     anchor="w", font=self._font(9), padx=12, pady=4)
        self.status_label.pack(side="bottom", fill="x")
        self.content = tk.Frame(self.main_area, bg=BG)
        self.content.pack(fill="both", expand=True)
        self.pages = {}
        self.pages["launch"] = self._build_launch_page()
        self.pages["account"] = self._build_account_page()
        self.pages["tools"] = self._build_tools_page()
        self._job_widgets = [self.launch_btn, self.mode_box, self.force_zh, self.use_fast] + self._tool_buttons
        self.show_page("launch")
        self.after(50, self._pump_ui)
        self.refresh_build_status()
        self.reload_accounts()

    # ------------------------------------------------------------------ #
    # basics
    # ------------------------------------------------------------------ #
    def _font(self, size=10, weight="normal"):
        return (self.font_family, size, weight)

    def _show_icon(self):
        try:
            self._icons = []
            for size in (16, 32, 128, 256, 512):
                path = ROOT / "assets" / f"icon-{size}.png"
                if path.exists():
                    self._icons.append(tk.PhotoImage(file=str(path)))
            if self._icons:
                self.iconphoto(True, *self._icons)
                self._icon_small = next((img for img in self._icons if img.width() == 32), self._icons[0])
        except Exception:
            pass

    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", fieldbackground=INPUT, background=PANEL, foreground=TEXT,
                        arrowcolor=ACCENT, bordercolor=BORDER, lightcolor=PANEL, darkcolor=PANEL)
        style.map("TCombobox", fieldbackground=[("readonly", INPUT)], foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", INPUT)], selectforeground=[("readonly", TEXT)])
        style.configure("Vertical.TScrollbar", background=PANEL, troughcolor=BG, bordercolor=BG,
                        arrowcolor=MUTED, lightcolor=PANEL, darkcolor=PANEL)
        self.option_add("*TCombobox*Listbox.background", INPUT)
        self.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", BG)

    def _button(self, parent, text, command, *, accent=False, danger=False, small=False):
        bg = ACCENT if accent else (DANGER_BG if danger else PANEL)
        fg = BG if accent else (ERROR if danger else TEXT)
        b = tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            activebackground=ACCENT_HOVER if accent else HOVER, activeforeground=fg,
            relief="flat", bd=0, highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
            padx=8 if small else 14, pady=3 if small else 7,
            font=self._font(9 if small else 10, "bold" if accent else "normal"), cursor="hand2",
        )
        b._base_bg = bg
        b._base_fg = fg
        b._hover_bg = ACCENT_HOVER if accent else HOVER

        def enter(_event):
            if str(b.cget("state")) != "disabled":
                b.configure(bg=b._hover_bg)

        def leave(_event):
            if str(b.cget("state")) != "disabled":
                b.configure(bg=b._base_bg)

        b.bind("<Enter>", enter)
        b.bind("<Leave>", leave)
        return b

    def _set_state(self, widget, enabled):
        try:
            if isinstance(widget, tk.Button) and hasattr(widget, "_base_bg"):
                widget.configure(state=tk.NORMAL if enabled else tk.DISABLED,
                                 bg=widget._base_bg if enabled else PANEL,
                                 fg=widget._base_fg if enabled else "#4c5563")
            else:
                widget.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        except Exception:
            pass

    def _input(self, parent, show=None):
        return tk.Entry(parent, bg=INPUT, fg=TEXT, insertbackground=TEXT, relief="flat",
                        highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                        font=self._font(10), show=show or "")

    def _ui_call(self, fn, *args):
        self._ui_queue.put((fn, args))

    def _pump_ui(self):
        while True:
            try:
                fn, args = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception as error:
                print(f"UI 回调失败：{error}", file=sys.stderr)
        self.after(50, self._pump_ui)

    def set_status(self, text, tone="muted"):
        self.status_var.set(text)
        self.status_label.configure(fg={"ok": OK, "warn": WARN, "error": ERROR}.get(tone, MUTED))

    def _dialog(self, title, message, actions=(("关闭", None),)):
        top = tk.Toplevel(self)
        top.title(title)
        top.configure(bg=PANEL)
        top.transient(self)
        top.resizable(False, False)
        top.grab_set()
        body = tk.Frame(top, bg=PANEL)
        body.pack(fill="both", expand=True, padx=18, pady=14)
        tk.Label(body, text=title, bg=PANEL, fg=ACCENT, font=self._font(11, "bold"), anchor="w").pack(fill="x")
        tk.Label(body, text=message, bg=PANEL, fg=TEXT, justify="left", wraplength=470,
                 font=self._font(10), anchor="w").pack(fill="x", pady=(8, 14))
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x")
        result = {"index": 0}

        def choose(index):
            result["index"] = index
            try:
                top.grab_release()
            except Exception:
                pass
            top.destroy()

        for index, (label, _cb) in enumerate(actions):
            button = self._button(row, label, lambda i=index: choose(i), small=True,
                                  danger=label in ("卸载", "移除"))
            button.pack(side="right", padx=(8, 0))
        top.bind("<Escape>", lambda _event: choose(0))
        top.update_idletasks()
        width = max(380, top.winfo_reqwidth())
        height = top.winfo_reqheight()
        x = max(0, self.winfo_rootx() + (self.winfo_width() - width) // 2)
        y = max(0, self.winfo_rooty() + (self.winfo_height() - height) // 2)
        top.geometry(f"{width}x{height}+{x}+{y}")
        top.focus_force()
        self.wait_window(top)
        return result["index"]

    # ------------------------------------------------------------------ #
    # header / pages
    # ------------------------------------------------------------------ #
    def _build_sidebar(self):
        bar = tk.Frame(self, bg=SIDEBAR, width=190)
        bar.pack(side="left", fill="y")
        bar.pack_propagate(False)
        brand = tk.Frame(bar, bg=SIDEBAR)
        brand.pack(fill="x", padx=16, pady=(18, 12))
        if hasattr(self, "_icon_small"):
            tk.Label(brand, image=self._icon_small, bg=SIDEBAR).pack(side="left", padx=(0, 8))
        tk.Label(brand, text="zlibcomb", bg=SIDEBAR, fg=ACCENT, font=self._font(16, "bold"),
                 anchor="w").pack(side="left")
        tk.Frame(bar, bg=BORDER, height=1).pack(fill="x", padx=12, pady=(0, 8))
        self.nav_buttons = {}
        for name, label in (("launch", "启动"), ("account", "账号"), ("tools", "工具")):
            button = tk.Button(bar, text=label, command=lambda n=name: self.show_page(n), bg=SIDEBAR, fg=MUTED,
                               activebackground=HOVER, activeforeground=ACCENT, relief="flat", bd=0,
                               highlightthickness=0, anchor="w", padx=16, pady=9,
                               font=self._font(11, "bold"), cursor="hand2")
            button.pack(fill="x", padx=8, pady=1)
            self.nav_buttons[name] = button
        tk.Label(bar, text="zlib-comb", bg=SIDEBAR, fg="#3d4450", font=self._font(8),
                 anchor="w").pack(side="bottom", fill="x", padx=16, pady=12)

    def show_page(self, name):
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        for key, button in self.nav_buttons.items():
            button.configure(fg=ACCENT if key == name else MUTED, bg=HOVER if key == name else SIDEBAR)
        if name == "account":
            self.reload_accounts(select_id=self._selected_id)

    def refresh_build_status(self):
        if BUILD_ASAR.exists() and BUILD_STATE.exists():
            try:
                data = json.loads(BUILD_STATE.read_text(encoding="utf-8"))
                self.set_status(f"已就绪 · Z-Library {data.get('version', '?')}", "ok")
                return
            except Exception as error:
                self.set_status(f"构建状态读取失败：{error}", "error")
                return
        self.set_status("未构建 · 在“工具”里重建", "warn")

    # ------------------------------------------------------------------ #
    # launch page
    # ------------------------------------------------------------------ #
    def _build_launch_page(self):
        page = tk.Frame(self.content, bg=BG)
        inner = tk.Frame(page, bg=BG)
        inner.pack(fill="x", padx=26, pady=22)
        tk.Label(inner, text="启动", bg=BG, fg=TEXT, font=self._font(15, "bold")).pack(anchor="w", pady=(0, 10))
        card = tk.Frame(inner, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x")
        card.grid_columnconfigure(1, weight=1)
        tk.Label(card, text="连接", bg=PANEL, fg=MUTED, font=self._font(10)).grid(row=0, column=0, sticky="w", padx=14, pady=12)
        self.mode_var = tk.StringVar(value=MODES[0][1])
        self.mode_box = ttk.Combobox(card, textvariable=self.mode_var, values=[m[1] for m in MODES],
                                     state="readonly", width=22, font=self._font(10))
        self.mode_box.current(0)
        self.mode_box.grid(row=0, column=1, sticky="w", padx=14, pady=12)
        self.force_zh_var = tk.BooleanVar(value=True)
        self.force_zh = tk.Checkbutton(card, text="强制中文网页", variable=self.force_zh_var,
                                       bg=PANEL, fg=TEXT, selectcolor=INPUT, activebackground=PANEL,
                                       activeforeground=TEXT, highlightthickness=0, bd=0, font=self._font(10))
        self.force_zh.grid(row=1, column=0, columnspan=2, sticky="w", padx=14, pady=4)
        self.use_fast_var = tk.BooleanVar(value=False)
        self.use_fast = tk.Checkbutton(card, text="使用测速缓存", variable=self.use_fast_var,
                                       bg=PANEL, fg=TEXT, selectcolor=INPUT, activebackground=PANEL,
                                       activeforeground=TEXT, highlightthickness=0, bd=0, font=self._font(10))
        self.use_fast.grid(row=2, column=0, columnspan=2, sticky="w", padx=14, pady=(4, 12))
        self.launch_btn = self._button(inner, "启动 Z-Library", self.on_launch, accent=True)
        self.launch_btn.configure(pady=11, font=self._font(12, "bold"))
        self.launch_btn.pack(fill="x", pady=(16, 0))
        return page

    def current_mode(self):
        index = self.mode_box.current()
        return MODES[index][0] if 0 <= index < len(MODES) else MODES[0][0]

    def _set_job_busy(self, busy):
        self._job_busy = busy
        for widget in self._job_widgets:
            if isinstance(widget, ttk.Combobox):
                try:
                    widget.configure(state="disabled" if busy else "readonly")
                except Exception:
                    pass
            else:
                self._set_state(widget, not busy)

    def on_launch(self, *_):
        if self._job_busy:
            return
        args = [str(CLI), "--net", self.current_mode(), "--lang", "zh" if self.force_zh_var.get() else "auto"]
        if self.use_fast_var.get():
            args.append("--fast")
        self._set_job_busy(True)
        self.set_status("启动中…", "warn")
        try:
            LAUNCH_LOG.parent.mkdir(parents=True, exist_ok=True)
            log_file = open(LAUNCH_LOG, "wb")
            self._launch_proc = subprocess.Popen(args, cwd=str(ROOT), stdout=log_file, stderr=subprocess.STDOUT,
                                                 start_new_session=True)
            log_file.close()
        except Exception as error:
            self._set_job_busy(False)
            self.set_status("启动失败", "error")
            self._dialog("启动失败", str(error))
            return
        self._launch_started = time.monotonic()
        self.after(600, self._check_launch)

    def _check_launch(self):
        if self._launch_proc is None:
            return
        code = self._launch_proc.poll()
        if code is not None:
            self._set_job_busy(False)
            self.set_status("启动失败", "error")
            try:
                log = LAUNCH_LOG.read_text(encoding="utf-8", errors="replace")[-1500:].strip()
            except Exception:
                log = ""
            self._dialog("启动失败", log or f"退出码 {code}")
            self._launch_proc = None
            return
        if time.monotonic() - self._launch_started < 4.0:
            self.after(500, self._check_launch)
            return
        self._set_job_busy(False)
        self.set_status("已启动", "ok")
        self.after(700, self.destroy)

    # ------------------------------------------------------------------ #
    # account page
    # ------------------------------------------------------------------ #
    def _build_account_page(self):
        page = tk.Frame(self.content, bg=BG)
        self.account_views = {}
        self.account_views["list"] = self._build_account_list(page)
        self.account_views["login"] = self._build_login_form(page)
        self._show_account_view("list")
        return page

    def _show_account_view(self, name):
        for view in self.account_views.values():
            view.pack_forget()
        self.account_views[name].pack(fill="both", expand=True)

    def _build_account_list(self, parent):
        view = tk.Frame(parent, bg=BG)
        header = tk.Frame(view, bg=BG)
        header.pack(fill="x", padx=26, pady=(18, 10))
        tk.Label(header, text="账号", bg=BG, fg=TEXT, font=self._font(15, "bold")).pack(side="left")
        self.account_summary = tk.Label(header, text="没有账号", bg=BG, fg=MUTED, font=self._font(9))
        self.account_summary.pack(side="left", padx=(12, 0))
        self.import_btn = self._button(header, "导入桌面版", self.on_import_clicked, small=True)
        self.import_btn.pack(side="right", padx=(8, 0))
        self.add_btn = self._button(header, "添加账号", self.on_add_clicked, small=True)
        self.add_btn.pack(side="right")
        body = tk.Frame(view, bg=BG)
        body.pack(fill="both", expand=True, padx=26, pady=(0, 18))
        left = tk.Frame(body, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        left.pack(side="left", fill="y")
        self.account_list = tk.Listbox(left, width=30, height=16, bg=PANEL, fg=TEXT, selectbackground=ACCENT,
                                       selectforeground=BG, activestyle="none", highlightthickness=0, bd=0,
                                       font=self._font(10), exportselection=False)
        self.account_list.pack(side="left", fill="both", expand=True, padx=6, pady=6)
        self.account_list.bind("<<ListboxSelect>>", self._on_account_select)
        scroll = tk.Scrollbar(left, orient=tk.VERTICAL, command=self.account_list.yview, bg=PANEL,
                              troughcolor=INPUT, activebackground=HOVER, highlightthickness=0, bd=0,
                              relief="flat", width=10, elementborderwidth=0)
        scroll.pack(side="right", fill="y")
        self.account_list.configure(yscrollcommand=scroll.set)
        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(18, 0))
        self.detail_name = tk.Label(right, text="没有账号", bg=BG, fg=TEXT, anchor="w", font=self._font(14, "bold"))
        self.detail_name.pack(fill="x")
        self.detail_sub = tk.Label(right, text="", bg=BG, fg=MUTED, anchor="w", font=self._font(9))
        self.detail_sub.pack(fill="x", pady=(2, 10))
        self.detail_premium = tk.Label(right, text="", bg=BG, fg=ACCENT, anchor="w", font=self._font(10, "bold"))
        self.detail_premium.pack(fill="x")
        self.detail_active = tk.Label(right, text="", bg=BG, fg=OK, anchor="w", font=self._font(9))
        self.detail_active.pack(fill="x")
        self.detail_downloads = tk.Label(right, text="", bg=BG, fg=TEXT, anchor="w", font=self._font(10))
        self.detail_downloads.pack(fill="x", pady=(10, 0))
        self.detail_donations = tk.Label(right, text="", bg=BG, fg=TEXT, anchor="w", font=self._font(10))
        self.detail_donations.pack(fill="x")
        self.detail_expiry = tk.Label(right, text="", bg=BG, fg=TEXT, anchor="w", font=self._font(10))
        self.detail_expiry.pack(fill="x")
        self.detail_hint = tk.Label(right, text="", bg=BG, fg=MUTED, anchor="w", justify="left",
                                    wraplength=420, font=self._font(9))
        self.detail_hint.pack(fill="x", pady=(8, 12))
        row1 = tk.Frame(right, bg=BG)
        row1.pack(fill="x")
        self.refresh_btn = self._button(row1, "刷新信息", self.on_refresh_clicked, small=True)
        self.refresh_btn.pack(side="left")
        self.active_btn = self._button(row1, "设为启动账号", self.on_active_clicked, small=True, accent=True)
        self.active_btn.pack(side="left", padx=(8, 0))
        row2 = tk.Frame(right, bg=BG)
        row2.pack(fill="x", pady=(8, 0))
        self.open_profile_btn = self._button(row2, "个人资料", self.on_open_profile, small=True)
        self.open_profile_btn.pack(side="left")
        self.open_edit_btn = self._button(row2, "编辑资料", self.on_open_edit, small=True)
        self.open_edit_btn.pack(side="left", padx=(8, 0))
        self.remove_btn = self._button(row2, "移除", self.on_remove_clicked, small=True, danger=True)
        self.remove_btn.pack(side="right")
        self._account_widgets = [self.add_btn, self.import_btn, self.refresh_btn, self.active_btn,
                                 self.open_profile_btn, self.open_edit_btn, self.remove_btn]
        return view

    def _build_login_form(self, parent):
        view = tk.Frame(parent, bg=BG)
        inner = tk.Frame(view, bg=BG)
        inner.pack(fill="x", padx=26, pady=22)
        tk.Label(inner, text="添加账号", bg=BG, fg=TEXT, font=self._font(15, "bold")).pack(anchor="w")
        tk.Label(inner, text="密码不会保存。", bg=BG, fg=MUTED, font=self._font(9)).pack(anchor="w", pady=(2, 12))
        form = tk.Frame(inner, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        form.pack(fill="x")
        form.grid_columnconfigure(1, weight=1)
        self.email_entry = self._input(form)
        self.password_entry = self._input(form, show="*")
        self.label_entry = self._input(form)
        for row, (text, entry) in enumerate((("邮箱", self.email_entry), ("密码", self.password_entry), ("备注", self.label_entry))):
            tk.Label(form, text=text, bg=PANEL, fg=MUTED, font=self._font(10)).grid(row=row, column=0, sticky="w", padx=14, pady=8)
            entry.grid(row=row, column=1, sticky="ew", padx=14, pady=8)
            entry.bind("<Return>", self.on_login_submit)
        self.login_hint = tk.Label(inner, text="", bg=BG, fg=MUTED, anchor="w", font=self._font(9))
        self.login_hint.pack(fill="x", pady=(10, 0))
        row = tk.Frame(inner, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        self.back_btn = self._button(row, "返回", lambda *_: self._show_account_view("list"), small=True)
        self.back_btn.pack(side="left")
        self.login_btn = self._button(row, "登录", self.on_login_submit, small=True, accent=True)
        self.login_btn.pack(side="right")
        self._account_widgets.extend([self.back_btn, self.login_btn, self.email_entry, self.password_entry, self.label_entry])
        return view

    def reload_accounts(self, select_id=None):
        try:
            self._accounts = zaccount.load_accounts()
        except Exception as error:
            self.set_status(f"账号读取失败：{error}", "error")
            return
        accounts = self._accounts["accounts"]
        if select_id is None:
            select_id = self._selected_id or self._accounts.get("activeId")
        if select_id is None and accounts:
            select_id = accounts[0]["id"]
        self._selected_id = select_id if any(a["id"] == select_id for a in accounts) else None
        self.account_list.delete(0, tk.END)
        self._row_ids = []
        active_id = self._accounts.get("activeId")
        for acc in accounts:
            mark = "●" if acc["id"] == active_id else "○"
            self.account_list.insert(tk.END, f"{mark} {display_name(acc)}")
            self._row_ids.append(acc["id"])
        if not accounts:
            self._update_account_summary()
            self._show_detail(None)
            self._set_account_busy(False)
            return
        index = self._row_ids.index(self._selected_id) if self._selected_id in self._row_ids else 0
        self.account_list.selection_clear(0, tk.END)
        self.account_list.selection_set(index)
        self.account_list.activate(index)
        self._selected_id = self._row_ids[index]
        self._show_detail(self._selected_id)
        self._update_account_summary()
        self._set_account_busy(False)

    def _update_account_summary(self):
        accounts = self._accounts["accounts"]
        active = zaccount.active_account(self._accounts)
        if not accounts:
            self.account_summary.configure(text="没有账号")
        elif active:
            self.account_summary.configure(text=f"{len(accounts)} 个账号 · 启动使用：{display_name(active)}")
        else:
            self.account_summary.configure(text=f"{len(accounts)} 个账号")

    def _selected_account(self):
        for acc in self._accounts["accounts"]:
            if acc["id"] == self._selected_id:
                return acc
        return None

    def _on_account_select(self, _event=None):
        if self._account_busy:
            return
        selection = self.account_list.curselection()
        if selection and selection[0] < len(self._row_ids):
            self._selected_id = self._row_ids[selection[0]]
            self._show_detail(self._selected_id)

    def _show_detail(self, account_id):
        acc = next((a for a in self._accounts["accounts"] if a["id"] == account_id), None) if account_id else None
        if acc is None:
            self.detail_name.configure(text="没有账号")
            for label in (self.detail_sub, self.detail_premium, self.detail_active, self.detail_downloads,
                          self.detail_donations, self.detail_expiry, self.detail_hint):
                label.configure(text="")
            self._sync_account_buttons()
            return
        info = acc.get("info") or {}
        self.detail_name.configure(text=display_name(acc))
        parts = []
        if acc.get("email"):
            parts.append(acc["email"])
        if info.get("user_name") and info["user_name"] != display_name(acc):
            parts.append(info["user_name"])
        parts.append(f"ID {acc['id']}")
        self.detail_sub.configure(text=" · ".join(parts))
        premium = bool(info.get("premium"))
        self.detail_premium.configure(text="高级会员" if premium else ("普通账号" if info else "未刷新"))
        active = self._accounts.get("activeId") == account_id
        self.detail_active.configure(text="当前启动账号" if active else "")
        if info:
            daily, limit = int(info.get("downloads_daily") or 0), int(info.get("downloads_limit") or 0)
            self.detail_downloads.configure(text=f"今日下载：{daily} / {limit}" if limit else f"今日下载：{daily}")
            donations = info.get("donations", 0)
            if isinstance(donations, float) and donations.is_integer():
                donations = int(donations)
            self.detail_donations.configure(text=f"捐助余额：{donations}")
            expiry = info.get("premium_expiration") or ""
            if expiry:
                self.detail_expiry.configure(text=f"会员到期：{expiry}")
            elif premium:
                self.detail_expiry.configure(text="高级会员已生效")
            else:
                self.detail_expiry.configure(text="")
            fetched = str(info.get("fetchedAt") or "")
            self.detail_hint.configure(text=f"更新于 {fetched[:16].replace('T', ' ')}" if fetched else "")
        else:
            self.detail_downloads.configure(text="未刷新")
            self.detail_donations.configure(text="")
            self.detail_expiry.configure(text="")
            self.detail_hint.configure(text="点击“刷新信息”")
        self.active_btn.configure(text="取消启动账号" if active else "设为启动账号")
        self._sync_account_buttons()

    def _set_account_busy(self, busy):
        self._account_busy = busy
        for widget in self._account_widgets:
            self._set_state(widget, not busy)
        self._sync_account_buttons()

    def _sync_account_buttons(self):
        acc = self._selected_account()
        enabled = acc is not None and not self._account_busy
        for button in (self.refresh_btn, self.active_btn, self.remove_btn):
            self._set_state(button, enabled)
        info = (acc or {}).get("info") or {}
        links = info.get("links") or {}
        for button, key in ((self.open_profile_btn, "profile"), (self.open_edit_btn, "edit")):
            self._set_state(button, enabled and bool(full_link(links.get(key), info)))
        self._set_state(self.import_btn, not self._account_busy and zaccount.desktop_export_credentials() is not None)

    def _account_task(self, message, fn, on_done, on_error=None):
        if self._account_busy:
            return
        self._set_account_busy(True)
        self.login_hint.configure(text=message, fg=MUTED)
        self.set_status(message, "warn")

        def worker():
            try:
                result = fn()
            except Exception as error:
                self._ui_call(self._account_failed, error, on_error)
            else:
                self._ui_call(self._account_done, result, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _account_done(self, result, callback):
        self._set_account_busy(False)
        if callback:
            callback(result)

    def _account_failed(self, error, callback):
        self._set_account_busy(False)
        if callback:
            callback(error)
        else:
            self._dialog("操作失败", str(error))

    def on_add_clicked(self, *_):
        if self._account_busy:
            return
        for entry in (self.email_entry, self.password_entry, self.label_entry):
            entry.delete(0, tk.END)
        self.login_hint.configure(text="")
        self._show_account_view("login")
        self.email_entry.focus_set()

    def on_login_submit(self, *_):
        if self._account_busy:
            return
        email = self.email_entry.get().strip()
        password = self.password_entry.get()
        label = self.label_entry.get().strip()
        if not email or not password:
            self.login_hint.configure(text="请输入邮箱和密码。", fg=ERROR)
            return
        self.login_hint.configure(text="", fg=MUTED)

        def task():
            credentials = zaccount.login(email, password)
            info = zaccount.fetch_info(credentials)
            return zaccount.upsert_account({
                "id": credentials["id"], "key": credentials["key"], "email": email, "label": label, "info": info,
            }, source="login")

        def done(record):
            for entry in (self.email_entry, self.password_entry, self.label_entry):
                entry.delete(0, tk.END)
            self._show_account_view("list")
            self.reload_accounts(select_id=record["id"])
            self.set_status(f"已添加：{display_name(record)}", "ok")

        def failed(error):
            self.login_hint.configure(text=f"登录失败：{error}", fg=ERROR)

        self._account_task("登录中…", task, done, failed)

    def on_import_clicked(self, *_):
        if self._account_busy:
            return
        creds = zaccount.desktop_export_credentials()
        if not creds:
            self._dialog("无法导入", "没有找到桌面版登录信息，请先用启动器启动一次 Z-Library。")
            return

        def task():
            info = zaccount.fetch_info(creds)
            return zaccount.upsert_account({
                "id": creds["id"], "key": creds["key"], "label": "桌面版账号", "info": info,
            }, source="desktop")

        def done(record):
            self.reload_accounts(select_id=record["id"])
            self.set_status(f"已导入：{display_name(record)}", "ok")

        self._account_task("导入中…", task, done)

    def on_refresh_clicked(self, *_):
        acc = self._selected_account()
        if acc is None:
            return

        def task():
            return zaccount.refresh_account(acc, update=True)

        def done(_info):
            self.reload_accounts(select_id=acc["id"])
            self.set_status("已刷新", "ok")

        self._account_task("刷新中…", task, done)

    def on_active_clicked(self, *_):
        if self._account_busy:
            return
        acc = self._selected_account()
        if acc is None:
            return
        self._set_account_busy(True)
        try:
            currently_active = self._accounts.get("activeId") == acc["id"]
            zaccount.set_active(None if currently_active else acc["id"])
            self.reload_accounts(select_id=acc["id"])
            self.set_status("已取消启动账号" if currently_active else "已设为启动账号", "ok")
        except Exception as error:
            self._dialog("操作失败", str(error))
        self.after(250, lambda: self._set_account_busy(False))

    def on_open_profile(self, *_):
        self._open_account_link("profile")

    def on_open_edit(self, *_):
        self._open_account_link("edit")

    def _open_account_link(self, key):
        acc = self._selected_account()
        if acc is None:
            return
        info = acc.get("info") or {}
        url = full_link((info.get("links") or {}).get(key), info)
        if not url:
            self._dialog("链接不可用", "请先刷新信息。")
            return
        threading.Thread(target=open_uri, args=(url,), daemon=True).start()

    def on_remove_clicked(self, *_):
        if self._account_busy:
            return
        acc = self._selected_account()
        if acc is None:
            return
        if self._dialog("移除账号", f"移除 {display_name(acc)}？", (("取消", None), ("移除", None))) != 1:
            return
        self._set_account_busy(True)
        try:
            zaccount.remove_account(acc["id"])
            self._selected_id = None
            self.reload_accounts()
            self.set_status("已移除", "ok")
        except Exception as error:
            self._dialog("移除失败", str(error))
        self.after(250, lambda: self._set_account_busy(False))

    # ------------------------------------------------------------------ #
    # tools page
    # ------------------------------------------------------------------ #
    def _build_tools_page(self):
        page = tk.Frame(self.content, bg=BG)
        inner = tk.Frame(page, bg=BG)
        inner.pack(fill="x", padx=26, pady=22)
        tk.Label(inner, text="工具", bg=BG, fg=TEXT, font=self._font(15, "bold")).pack(anchor="w", pady=(0, 10))
        card = tk.Frame(inner, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x")
        rows = [
            ("测速并缓存镜像", "测速", self.on_probe_clicked, False),
            ("重建汉化版", "重建", self.on_rebuild_clicked, False),
            ("磁盘占用", "清理", self.on_usage_clicked, False),
            ("卸载汉化版", "卸载", self.on_uninstall_clicked, True),
            ("启动日志", "打开", self.on_open_log_clicked, False),
        ]
        for index, (title, label, command, danger) in enumerate(rows):
            row = tk.Frame(card, bg=PANEL)
            row.pack(fill="x")
            tk.Label(row, text=title, bg=PANEL, fg=TEXT, font=self._font(10)).pack(side="left", padx=14, pady=10)
            button = self._button(row, label, command, small=True, danger=danger)
            button.pack(side="right", padx=12, pady=6)
            self._tool_buttons.append(button)
            if index < len(rows) - 1:
                tk.Frame(card, bg=BORDER, height=1).pack(fill="x", padx=12)
        return page

    def _probe_worker(self):
        try:
            env = os.environ.copy()
            env["PROBE_PROGRESS"] = "1"
            proc = subprocess.Popen(
                ["node", str(ROOT / "lib" / "probe.js")], cwd=str(ROOT), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1, env=env,
            )
            kept = []
            for line in proc.stdout:
                line = line.rstrip("\n")
                if line.startswith("PROGRESS "):
                    parts = line.split(maxsplit=4)
                    try:
                        done_s, total_s = parts[1].split("/")
                        self._ui_call(self._probe_progress_cb, int(done_s), int(total_s),
                                      parts[4] if len(parts) > 4 else "")
                    except (ValueError, IndexError):
                        pass
                else:
                    kept.append(line)
            code = proc.wait()
            output = "\n".join(kept).strip()
        except Exception as error:
            code, output = -1, str(error)
        self._ui_call(self._after_probe, code, output)

    def _show_probe_window(self):
        win = tk.Toplevel(self)
        win.title("测速")
        win.configure(bg=PANEL)
        win.transient(self)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self._close_probe_window)
        box = tk.Frame(win, bg=PANEL)
        box.pack(padx=18, pady=16, fill="both")
        self._probe_status = tk.Label(box, text="准备中…", bg=PANEL, fg=TEXT, anchor="w", font=self._font(10))
        self._probe_status.pack(fill="x")
        self._probe_canvas = tk.Canvas(box, width=380, height=10, bg=INPUT, highlightthickness=1,
                                       highlightbackground=BORDER)
        self._probe_canvas.pack(fill="x", pady=(12, 0))
        self._probe_fill = self._probe_canvas.create_rectangle(1, 1, 1, 9, fill=ACCENT, outline="")
        self._probe_close_btn = self._button(box, "关闭", self._close_probe_window, small=True)
        self._set_state(self._probe_close_btn, False)
        self._probe_close_btn.pack(anchor="e", pady=(12, 0))
        self._probe_window = win
        win.grab_set()
        win.update_idletasks()
        width, height = max(420, win.winfo_reqwidth()), win.winfo_reqheight()
        x = max(0, self.winfo_rootx() + (self.winfo_width() - width) // 2)
        y = max(0, self.winfo_rooty() + (self.winfo_height() - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.focus_force()

    def _close_probe_window(self):
        if self._job_busy or self._probe_window is None:
            return
        try:
            self._probe_window.grab_release()
        except Exception:
            pass
        self._probe_window.destroy()
        self._probe_window = None

    def _probe_progress_cb(self, done, total, domain):
        if self._probe_window is None or self._probe_canvas is None:
            return
        fraction = min(1.0, done / total) if total else 0.0
        width = max(1, self._probe_canvas.winfo_width() - 2)
        self._probe_canvas.coords(self._probe_fill, 1, 1, 1 + int(width * fraction), 9)
        self._probe_status.configure(text=f"{done}/{total} · {domain}")

    def on_probe_clicked(self, *_):
        if self._job_busy:
            return
        self._set_job_busy(True)
        self.set_status("测速中…", "warn")
        self._show_probe_window()
        threading.Thread(target=self._probe_worker, daemon=True).start()

    def _after_probe(self, code, output):
        self._set_job_busy(False)
        fastest = ""
        for line in output.splitlines():
            if line.startswith("最快可用："):
                fastest = line.split("：", 1)[1].strip()
                break
        if self._probe_canvas is not None and self._probe_window is not None:
            width = max(1, self._probe_canvas.winfo_width() - 2)
            self._probe_canvas.coords(self._probe_fill, 1, 1, 1 + width, 9)
        if code == 0:
            self.set_status("测速完成", "ok")
            if self._probe_status is not None:
                self._probe_status.configure(text="完成 · " + (fastest or "已更新缓存"))
        else:
            self.set_status("测速失败", "error")
            if self._probe_status is not None:
                self._probe_status.configure(text=output.splitlines()[-1] if output else "测速失败")
        if self._probe_close_btn is not None:
            self._set_state(self._probe_close_btn, True)
        if self._probe_window is not None:
            try:
                self._probe_window.grab_release()
            except Exception:
                pass

    def on_rebuild_clicked(self, *_):
        if self._job_busy:
            return
        self._set_job_busy(True)
        self.set_status("重建中…", "warn")

        def worker():
            try:
                result = subprocess.run(["node", str(ROOT / "lib" / "build.js")], cwd=str(ROOT),
                                        capture_output=True, text=True, timeout=300)
                code = result.returncode
                output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
            except Exception as error:
                code, output = -1, str(error)
            self._ui_call(self._after_rebuild, code, output)

        threading.Thread(target=worker, daemon=True).start()

    def _after_rebuild(self, code, output):
        self._set_job_busy(False)
        tail = "\n".join(output.splitlines()[-8:])
        if code == 0:
            self.refresh_build_status()
            self._dialog("重建完成", tail or "已重建。")
        else:
            self.set_status("重建失败", "error")
            self._dialog("重建失败", tail or output)

    def on_usage_clicked(self, *_):
        if self._job_busy:
            return
        self._set_job_busy(True)
        self.set_status("统计占用中…", "warn")

        def worker():
            try:
                report = disk_usage_report()
                code = 0
            except Exception as error:
                code, report = -1, str(error)
            self._ui_call(self._after_usage_scan, code, report)

        threading.Thread(target=worker, daemon=True).start()

    def _after_usage_scan(self, code, report):
        self._set_job_busy(False)
        if code != 0:
            self.set_status("统计失败", "error")
            self._dialog("统计失败", report)
            return
        self.set_status("已就绪", "ok")
        if self._dialog("磁盘占用", report, (("关闭", None), ("清理", None))) == 1:
            self._start_cache_clean()

    def _start_cache_clean(self):
        if self._job_busy:
            return
        self._set_job_busy(True)
        self.set_status("清理缓存中…", "warn")

        def worker():
            try:
                freed = clear_user_caches()
                report = f"已释放 {human_size(freed)}。\n\n" + disk_usage_report()
                code = 0
            except Exception as error:
                code, report = -1, str(error)
            self._ui_call(self._after_cache_clean, code, report)

        threading.Thread(target=worker, daemon=True).start()

    def _after_cache_clean(self, code, report):
        self._set_job_busy(False)
        if code == 0:
            self.set_status("清理完成", "ok")
            self._dialog("清理完成", report)
        else:
            self.set_status("清理失败", "error")
            self._dialog("清理失败", report)

    def on_uninstall_clicked(self, *_):
        if self._job_busy:
            return
        if not (ROOT / "build").exists() and not BUILD_STATE.exists():
            self._dialog("无需卸载", "没有汉化副本。")
            return
        if self._dialog("卸载汉化版？", f"删除 {ROOT / 'build'} 和构建状态，账号与原版保留。",
                        (("取消", None), ("卸载", None))) != 1:
            return
        self._set_job_busy(True)
        self.set_status("卸载中…", "warn")

        def worker():
            try:
                proc = subprocess.run([str(CLI), "clean"], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
                code = proc.returncode
                output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            except Exception as error:
                code, output = -1, str(error)
            self._ui_call(self._after_uninstall, code, output)

        threading.Thread(target=worker, daemon=True).start()

    def _after_uninstall(self, code, output):
        self._set_job_busy(False)
        tail = "\n".join(output.splitlines()[-8:])
        if code == 0:
            self.refresh_build_status()
            self._dialog("卸载完成", tail or "已卸载。")
        else:
            self.set_status("卸载失败", "error")
            self._dialog("卸载失败", tail or output)

    def on_open_log_clicked(self, *_):
        if self._job_busy:
            return
        if not LAUNCH_LOG.exists():
            self._dialog("没有日志", "没有启动记录")
            return
        threading.Thread(target=open_uri, args=(LAUNCH_LOG.as_uri(),), daemon=True).start()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
