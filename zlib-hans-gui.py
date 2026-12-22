#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""GTK4 launcher for the localized Z-Library copy, with account management."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "lib"))
import account as zaccount  # noqa: E402

APP_BIN = ROOT / "build" / "app" / "Z-Library"
BUILD_STATE = ROOT / "state" / "build.json"
LAUNCH_LOG = ROOT / "state" / "gui-launch.log"
ICON = ROOT / "assets" / "icon.png"

MODES = [
    ("current", "沿用软件设置（推荐）", "直接使用 Z-Library 里保存的连接方式，最安全。"),
    ("clearnet", "直连（最快）", "只走直连，不启动 Tor/VLESS；网络封锁镜像时可能失败。"),
    ("vless", "VLESS（直连不稳时）", "只走软件内置 VLESS，启动比直连稍慢。"),
    ("auto", "自动选择", "让软件尝试直连、VLESS 和 Tor，启动可能更慢。"),
    ("tor", "Tor（最慢）", "只走 Tor，启动最慢但更抗封锁。"),
]

CSS = b"""
window { background-color: #0e1117; color: #e6eaf2; }
headerbar { background-color: #11151d; border-bottom: 1px solid #202636; box-shadow: none; min-height: 52px; }
headerbar button { color: #dfe5f0; background: transparent; }
headerbar button:hover { background-color: #222a38; }
.header-title { font-size: 14px; font-weight: 800; color: #f3f6fb; }
.header-status { font-size: 11px; color: #8c97ad; }
.title { font-size: 24px; font-weight: 800; color: #f6f8fc; }
.title-small { font-size: 17px; font-weight: 700; color: #f1f4fa; }
.subtitle { font-size: 13px; color: #96a0b5; }
.hint { font-size: 12px; color: #8792a8; }
.row-title { font-size: 14px; font-weight: 700; color: #e9eef7; }
.section-label { font-size: 13px; font-weight: 700; color: #cbd3e1; }
.ok { color: #34d399; font-weight: 600; }
.warn { color: #fbbf24; font-weight: 600; }
.error { color: #f87171; font-weight: 600; }
.card { background-color: #161b26; border: 1px solid #262f41; border-radius: 14px; padding: 18px; }
.hero { background-image: linear-gradient(135deg, #1a2a4d, #131826); border: 1px solid #2d3e66; border-radius: 16px; padding: 18px; }
.pill { border-radius: 999px; padding: 2px 10px; font-size: 12px; font-weight: 700; background-color: #232c3d; color: #bcc6d9; }
.pill-premium { background-color: #3a2f12; color: #fbbf24; }
.pill-free { background-color: #232c3d; color: #bcc6d9; }
.pill-active { background-color: #153b2d; color: #6ee7b7; }
button.launch { background-image: linear-gradient(135deg, #4f8cff, #2563eb); color: #ffffff; font-size: 17px; font-weight: 800; padding: 14px 20px; border-radius: 14px; border: none; }
button.launch:hover { background-image: linear-gradient(135deg, #5f98ff, #2f6ff0); }
button.launch:disabled { background-image: none; background-color: #23365c; color: #90a7d0; }
stacksidebar { background-color: #11151d; border-right: 1px solid #202636; padding: 10px 8px; }
stacksidebar list { background-color: transparent; }
stacksidebar row { padding: 9px 12px; border-radius: 9px; margin: 1px 0; color: #c2ccdd; }
stacksidebar row:hover { background-color: #1b2331; }
stacksidebar row:selected { background-color: #24365a; color: #ffffff; }
listbox { background-color: transparent; }
listbox row { padding: 8px 10px; border-radius: 10px; }
listbox row:hover { background-color: #1c2331; }
listbox row:selected { background-color: #1e2f50; }
.tool-row { padding: 10px 0; }
"""


def install_css():
    settings = Gtk.Settings.get_default()
    if settings is not None:
        # 原生 GTK 深色外观（Adwaita Dark），不额外堆自定义配色
        settings.set_property("gtk-theme-name", "Adwaita")
        settings.set_property("gtk-application-prefer-dark-theme", True)
    provider = Gtk.CssProvider()
    try:
        provider.load_from_data(CSS)
    except TypeError:
        provider.load_from_data(CSS.decode("utf-8"), len(CSS))
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def open_uri(parent, uri):
    if not uri:
        return False
    def finished(launcher, result):
        try:
            launcher.launch_finish(result)
        except Exception as error:
            print(f"打开链接失败：{error}", file=sys.stderr)
    try:
        # 用 GTK 原生异步 URI 启动，不在 GTK 主线程里 fork/xdg-open，避免卡死
        Gtk.UriLauncher.new(uri).launch(parent, None, finished)
        return True
    except Exception as error:
        print(f"打开链接失败：{error}", file=sys.stderr)
        return False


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


def user_profile_dir():
    return Path.home() / ".config" / "Z-Library"


CACHE_DIR_NAMES = ("Cache", "Code Cache", "GPUCache", "DawnWebGPUCache", "DawnGraphiteCache")
LOG_NAMES = ("logs", "app.logs.txt.zst")


def disk_usage_report():
    try:
        source = Path(json.loads(BUILD_STATE.read_text(encoding="utf-8")).get("sourceDir") or "/opt/Z-Library")
    except Exception:
        source = Path("/opt/Z-Library")
    data = user_profile_dir()
    lines = [f"原版应用 {source}：{human_size(path_size(source))}"]
    for label, rel in (("内置代理（Tor/Xray）", "resources/proxies"),
                       ("应用代码包", "resources/app.asar"),
                       ("界面语言包", "locales")):
        candidate = source / rel
        if candidate.exists():
            lines.append(f"  └ {label}：{human_size(path_size(candidate))}")
    lines.append(f"汉化副本 build/：{human_size(path_size(ROOT / 'build'))}（可用“卸载汉化版”删除）")
    cache_total = sum(path_size(data / name) for name in CACHE_DIR_NAMES + LOG_NAMES)
    lines.append(f"用户数据 {data}：{human_size(path_size(data))}")
    lines.append(f"  └ 可清理的缓存/日志：{human_size(cache_total)}")
    lines.append("")
    lines.append("原版体积主要来自 Electron 运行时、应用代码包和内置代理；")
    lines.append("清理缓存不会删除登录态、账号设置和下载的电子书。")
    return "\n".join(lines)


def clear_user_caches():
    if subprocess.run(["pgrep", "-x", "Z-Library"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        raise RuntimeError("Z-Library 正在运行，请先退出后再清理缓存。")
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


class LauncherWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.set_title("Z-Library 汉化启动器")
        self.set_default_size(960, 680)
        self.set_size_request(820, 580)
        self.set_resizable(True)
        self._proc = None
        self._dialog = None
        self._accounts = zaccount._default_state()
        self._selected_id = None
        self._account_busy = False
        self._launch_started = 0.0

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.stack.add_titled(self._build_launch_page(), "launch", "启动")
        self.stack.add_titled(self._build_account_page(), "account", "账号")
        self.stack.add_titled(self._build_tools_page(), "tools", "工具")
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.stack.connect("notify::visible-child-name", self._on_tab_changed)

        header = Gtk.HeaderBar()
        header.set_show_title_buttons(True)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        title_box.set_valign(Gtk.Align.CENTER)
        app_title = Gtk.Label(label="Z-Library 汉化启动器")
        app_title.add_css_class("header-title")
        title_box.append(app_title)
        self.status = Gtk.Label(label="")
        self.status.add_css_class("header-status")
        title_box.append(self.status)
        header.set_title_widget(title_box)
        self.set_titlebar(header)

        sidebar = Gtk.StackSidebar()
        sidebar.set_stack(self.stack)
        sidebar.set_size_request(196, -1)
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.append(sidebar)
        body.append(self.stack)
        self.set_child(body)
        self.connect("realize", self._attach_window_icon)

        self.on_mode_changed()
        self.refresh_build_status()
        self.reload_accounts()

    # ------------------------------------------------------------------ #
    # launch page
    # ------------------------------------------------------------------ #
    def _build_launch_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        page.set_margin_top(20)
        page.set_margin_bottom(20)
        page.set_margin_start(20)
        page.set_margin_end(20)

        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        hero.add_css_class("hero")
        icon = Gtk.Picture.new_for_filename(str(ICON))
        icon.set_size_request(76, 76)
        icon.set_content_fit(Gtk.ContentFit.CONTAIN)
        icon.set_valign(Gtk.Align.CENTER)
        hero.append(icon)

        hero_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        hero_text.set_hexpand(True)
        title = Gtk.Label(label="Z-Library 汉化版")
        title.set_xalign(0)
        title.add_css_class("title")
        hero_text.append(title)
        subtitle = Gtk.Label(label="简体中文界面 · 独立工作区副本 · 不改原版与系统代理")
        subtitle.set_xalign(0)
        subtitle.set_wrap(True)
        subtitle.add_css_class("subtitle")
        hero_text.append(subtitle)
        hero.append(hero_text)
        page.append(hero)

        account_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        account_card.add_css_class("card")
        account_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        account_label = Gtk.Label(label="启动账号")
        account_label.add_css_class("section-label")
        account_label.set_xalign(0)
        account_row.append(account_label)
        self.launch_account_label = Gtk.Label(label="")
        self.launch_account_label.set_xalign(0)
        self.launch_account_label.set_hexpand(True)
        self.launch_account_label.set_wrap(True)
        account_row.append(self.launch_account_label)
        manage_btn = Gtk.Button(label="管理账号")
        manage_btn.add_css_class("flat")
        manage_btn.connect("clicked", lambda *_: self.stack.set_visible_child_name("account"))
        account_row.append(manage_btn)
        account_card.append(account_row)
        page.append(account_card)

        settings_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        settings_card.add_css_class("card")

        mode_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        mode_label = Gtk.Label(label="连接方式")
        mode_label.set_xalign(0)
        mode_label.set_hexpand(True)
        mode_label.add_css_class("section-label")
        self.mode_dropdown = Gtk.DropDown.new_from_strings([item[1] for item in MODES])
        self.mode_dropdown.set_selected(0)
        self.mode_dropdown.set_size_request(250, -1)
        self.mode_dropdown.connect("notify::selected", self.on_mode_changed)
        mode_row.append(mode_label)
        mode_row.append(self.mode_dropdown)
        settings_card.append(mode_row)

        self.mode_hint = Gtk.Label(label="")
        self.mode_hint.set_xalign(0)
        self.mode_hint.set_wrap(True)
        self.mode_hint.add_css_class("hint")
        settings_card.append(self.mode_hint)

        self.force_zh = Gtk.CheckButton(label="网页强制中文（个别镜像可能变慢）")
        self.force_zh.set_tooltip_text("默认不勾选：沿用原版网页语言。勾选后会让网页走 zh. 子域。")
        settings_card.append(self.force_zh)

        self.use_fast = Gtk.CheckButton(label="使用测速缓存（在“工具”里测速）")
        self.use_fast.set_tooltip_text("只探测测速缓存里的几个镜像；缓存 7 天后过期。")
        settings_card.append(self.use_fast)
        page.append(settings_card)

        self.launch_btn = Gtk.Button(label="启动 Z-Library")
        self.launch_btn.add_css_class("launch")
        self.launch_btn.add_css_class("suggested-action")
        self.launch_btn.set_size_request(-1, 54)
        self.launch_btn.connect("clicked", self.on_launch)
        page.append(self.launch_btn)

        footer = Gtk.Label(label="如果原版 Z-Library 正在运行，请先正常退出。启动成功约 4 秒后本窗口会自动关闭。")
        footer.set_xalign(0)
        footer.set_wrap(True)
        footer.add_css_class("hint")
        page.append(footer)
        return page

    def _build_tools_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_top(24)
        page.set_margin_bottom(24)
        page.set_margin_start(24)
        page.set_margin_end(24)

        heading = Gtk.Label(label="工具与维护")
        heading.set_xalign(0)
        heading.add_css_class("title")
        page.append(heading)
        subtitle = Gtk.Label(label="测速、重建、磁盘占用和卸载都在这里。")
        subtitle.set_xalign(0)
        subtitle.set_wrap(True)
        subtitle.add_css_class("subtitle")
        page.append(subtitle)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("card")

        def add_tool(title_text, desc_text, button_text, callback, danger=False):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            row.add_css_class("tool-row")
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.set_hexpand(True)
            title = Gtk.Label(label=title_text)
            title.set_xalign(0)
            title.add_css_class("row-title")
            text.append(title)
            desc = Gtk.Label(label=desc_text)
            desc.set_xalign(0)
            desc.set_wrap(True)
            desc.add_css_class("hint")
            text.append(desc)
            row.append(text)
            button = Gtk.Button(label=button_text)
            button.set_valign(Gtk.Align.CENTER)
            if danger:
                button.add_css_class("destructive-action")
            button.connect("clicked", callback)
            row.append(button)
            return row, button

        row, self.probe_btn = add_tool("测速并缓存镜像", "每个镜像只发 1 次请求，结果缓存 7 天。", "开始测速", self.on_probe_clicked)
        card.append(row)
        card.append(Gtk.Separator())
        row, self.rebuild_btn = add_tool("重建汉化版", "按当前 Z-Library 版本重新生成工作区副本，只写 build/。", "重建", self.on_rebuild_clicked)
        card.append(row)
        card.append(Gtk.Separator())
        row, self.usage_btn = add_tool("磁盘占用 / 清理缓存", "查看原版、汉化副本和用户数据占用，清理安全的缓存与日志。", "查看", self.on_usage_clicked)
        card.append(row)
        card.append(Gtk.Separator())
        row, self.uninstall_btn = add_tool("卸载汉化版", "只删除 build/ 副本和构建状态，账号管理与原版保留。", "卸载", self.on_uninstall_clicked, danger=True)
        card.append(row)
        card.append(Gtk.Separator())
        row, self.log_btn = add_tool("启动日志", "打开最近一次 zlib-hans 的启动输出。", "查看日志", self.on_open_log)
        card.append(row)
        page.append(card)

        footer = Gtk.Label(label="以上操作不会修改 /opt/Z-Library、~/.config/Z-Library 或系统代理。")
        footer.set_xalign(0)
        footer.set_wrap(True)
        footer.add_css_class("hint")
        page.append(footer)
        return page

    def refresh_build_status(self):
        if APP_BIN.exists() and BUILD_STATE.exists():
            try:
                data = json.loads(BUILD_STATE.read_text(encoding="utf-8"))
                version = data.get("version", "?")
                self.status.set_text(f"汉化版已就绪 · Z-Library {version}")
                self.status.remove_css_class("warn")
                self.status.add_css_class("ok")
                return
            except Exception as error:
                self.status.set_text(f"构建状态读取失败：{error}")
        self.status.set_text("尚未构建 · 可在“工具”中重建")
        self.status.remove_css_class("ok")
        self.status.add_css_class("warn")

    def on_mode_changed(self, *_):
        index = self.mode_dropdown.get_selected()
        if index < 0 or index >= len(MODES):
            index = 0
        self.mode_hint.set_text(MODES[index][2])

    def current_mode(self):
        index = self.mode_dropdown.get_selected()
        if index < 0 or index >= len(MODES):
            index = 0
        return MODES[index][0]

    def _read_launch_log(self):
        try:
            return LAUNCH_LOG.read_text(encoding="utf-8", errors="replace")[-1500:].strip()
        except Exception:
            return ""

    def show_info(self, title, detail):
        try:
            dialog = Gtk.AlertDialog()
            dialog.set_message(title)
            dialog.set_detail((detail or "")[:4000])
            dialog.set_buttons(["知道了"])
            dialog.set_modal(True)
            self._dialog = dialog
            dialog.show(self)
        except Exception as error:
            self.status.set_text(f"{title}：{detail or error}")

    def on_launch(self, *_):
        args = [
            str(ROOT / "zlib-hans"),
            "--net", self.current_mode(),
            "--lang", "zh" if self.force_zh.get_active() else "auto",
        ]
        if self.use_fast.get_active():
            args.append("--fast")
        self._set_launch_busy(True)
        self.status.remove_css_class("ok")
        self.status.remove_css_class("warn")
        self.status.add_css_class("warn")
        self.status.set_text("正在启动 Z-Library…")
        LAUNCH_LOG.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(LAUNCH_LOG, "wb") as log_file:
                self._proc = subprocess.Popen(
                    args,
                    cwd=str(ROOT),
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except Exception as error:
            self._set_launch_busy(False)
            self.status.set_text("启动失败，请查看提示。")
            self.show_info("启动失败", str(error))
            return
        self._launch_started = time.monotonic()
        GLib.timeout_add(800, self._check_launch)

    def _check_launch(self):
        code = self._proc.poll() if self._proc else -1
        if code is not None:
            self._set_launch_busy(False)
            self.status.remove_css_class("ok")
            self.status.remove_css_class("warn")
            self.status.add_css_class("error")
            self.status.set_text("启动失败，请查看提示。")
            self.show_info("启动失败", self._read_launch_log() or f"启动脚本退出码：{code}")
            return False
        if time.monotonic() - self._launch_started < 4.0:
            return True
        self.status.remove_css_class("warn")
        self.status.remove_css_class("error")
        self.status.add_css_class("ok")
        self.status.set_text("已启动。启动器会自动关闭。")
        GLib.timeout_add(700, self._close_after_launch)
        return False

    def _close_after_launch(self):
        self.close()
        return False

    def _set_launch_busy(self, busy):
        for widget in (self.launch_btn, self.mode_dropdown, self.force_zh, self.use_fast,
                       self.probe_btn, self.rebuild_btn, self.usage_btn, self.uninstall_btn, self.log_btn):
            widget.set_sensitive(not busy)

    # ------------------------------------------------------------------ #
    # account page
    # ------------------------------------------------------------------ #
    def _build_account_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_top(20)
        page.set_margin_bottom(20)
        page.set_margin_start(20)
        page.set_margin_end(20)
        page.set_vexpand(True)

        self.account_stack = Gtk.Stack()
        self.account_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.account_stack.set_transition_duration(100)
        self.account_stack.set_vexpand(True)
        self.account_stack.add_named(self._build_account_list(), "list")
        self.account_stack.add_named(self._build_login_form(), "login")
        page.append(self.account_stack)
        return page

    def _build_account_list(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        heading_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        heading_box.set_hexpand(True)
        heading = Gtk.Label(label="账号管理")
        heading.set_xalign(0)
        heading.add_css_class("title-small")
        heading_box.append(heading)
        self.account_summary = Gtk.Label(label="令牌仅保存在本机 state/accounts.json（权限 600），不保存密码。")
        self.account_summary.set_xalign(0)
        self.account_summary.set_wrap(True)
        self.account_summary.add_css_class("hint")
        heading_box.append(self.account_summary)
        top.append(heading_box)

        self.import_btn = Gtk.Button(label="导入桌面版登录")
        self.import_btn.set_tooltip_text("读取桌面版最近一次启动时同步过来的当前账号")
        self.import_btn.connect("clicked", self.on_import_clicked)
        top.append(self.import_btn)

        self.add_btn = Gtk.Button(label="添加账号")
        self.add_btn.add_css_class("suggested-action")
        self.add_btn.connect("clicked", self.on_add_clicked)
        top.append(self.add_btn)
        box.append(top)

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        content.set_vexpand(True)

        list_scroller = Gtk.ScrolledWindow()
        list_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        list_scroller.set_size_request(235, -1)
        list_scroller.set_vexpand(True)
        self.account_list = Gtk.ListBox()
        self.account_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.account_list.connect("row-selected", self._on_account_selected)
        list_scroller.set_child(self.account_list)
        content.append(list_scroller)

        detail_scroller = Gtk.ScrolledWindow()
        detail_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        detail_scroller.set_hexpand(True)
        detail_scroller.set_vexpand(True)
        self.detail_box = self._build_detail_panel()
        detail_scroller.set_child(self.detail_box)
        content.append(detail_scroller)
        box.append(content)
        return box

    def _build_detail_panel(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_hexpand(True)
        outer.set_vexpand(True)

        self.empty_label = Gtk.Label(label="还没有保存的账号\n点击右上角“添加账号”，或先启动一次桌面版再点“导入桌面版登录”。")
        self.empty_label.set_wrap(True)
        self.empty_label.set_xalign(0.5)
        self.empty_label.set_valign(Gtk.Align.CENTER)
        self.empty_label.set_vexpand(True)
        self.empty_label.add_css_class("hint")
        outer.append(self.empty_label)

        self.detail_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.detail_card.add_css_class("card")
        self.detail_card.set_hexpand(True)
        outer.append(self.detail_card)

        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        head_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head_text.set_hexpand(True)
        self.detail_name = Gtk.Label(label="")
        self.detail_name.set_xalign(0)
        self.detail_name.set_wrap(True)
        self.detail_name.add_css_class("title-small")
        head_text.append(self.detail_name)
        self.detail_sub = Gtk.Label(label="")
        self.detail_sub.set_xalign(0)
        self.detail_sub.set_wrap(True)
        self.detail_sub.add_css_class("hint")
        head_text.append(self.detail_sub)
        head.append(head_text)
        self.badge_premium = Gtk.Label(label="")
        self.badge_premium.add_css_class("pill")
        self.badge_premium.set_valign(Gtk.Align.START)
        head.append(self.badge_premium)
        self.badge_active = Gtk.Label(label="当前启动账号")
        self.badge_active.add_css_class("pill")
        self.badge_active.add_css_class("pill-active")
        self.badge_active.set_valign(Gtk.Align.START)
        head.append(self.badge_active)
        self.detail_card.append(head)
        self.detail_card.append(Gtk.Separator())

        self.downloads_label = Gtk.Label(label="")
        self.downloads_label.set_xalign(0)
        self.downloads_label.add_css_class("section-label")
        self.detail_card.append(self.downloads_label)
        self.downloads_bar = Gtk.ProgressBar()
        self.downloads_bar.set_hexpand(True)
        self.detail_card.append(self.downloads_bar)

        self.donations_label = Gtk.Label(label="")
        self.donations_label.set_xalign(0)
        self.detail_card.append(self.donations_label)
        self.expiry_label = Gtk.Label(label="")
        self.expiry_label.set_xalign(0)
        self.expiry_label.set_wrap(True)
        self.detail_card.append(self.expiry_label)

        self.detail_hint = Gtk.Label(label="")
        self.detail_hint.set_xalign(0)
        self.detail_hint.set_wrap(True)
        self.detail_hint.add_css_class("hint")
        self.detail_card.append(self.detail_hint)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_margin_top(4)
        self.refresh_btn = Gtk.Button(label="刷新信息")
        self.refresh_btn.connect("clicked", self.on_refresh_clicked)
        actions.append(self.refresh_btn)
        self.active_btn = Gtk.Button(label="使用此账号启动")
        self.active_btn.connect("clicked", self.on_active_clicked)
        actions.append(self.active_btn)
        self.open_profile_btn = Gtk.Button(label="个人资料")
        self.open_profile_btn.add_css_class("flat")
        self.open_profile_btn.connect("clicked", self.on_open_profile)
        actions.append(self.open_profile_btn)
        self.open_edit_btn = Gtk.Button(label="编辑资料")
        self.open_edit_btn.add_css_class("flat")
        self.open_edit_btn.connect("clicked", self.on_open_edit)
        actions.append(self.open_edit_btn)
        self.remove_btn = Gtk.Button(label="移除")
        self.remove_btn.add_css_class("destructive-action")
        self.remove_btn.connect("clicked", self.on_remove_clicked)
        actions.append(self.remove_btn)
        self.detail_card.append(actions)
        return outer

    def _build_login_form(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_valign(Gtk.Align.START)

        heading = Gtk.Label(label="添加 Z-Library 账号")
        heading.set_xalign(0)
        heading.add_css_class("title-small")
        box.append(heading)
        note = Gtk.Label(label="用 Z-Library 邮箱和密码登录。密码只用于本次登录请求，不会写入磁盘。")
        note.set_xalign(0)
        note.set_wrap(True)
        note.add_css_class("hint")
        box.append(note)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("card")

        email_label = Gtk.Label(label="邮箱")
        email_label.set_xalign(0)
        email_label.add_css_class("section-label")
        card.append(email_label)
        self.email_entry = Gtk.Entry()
        self.email_entry.set_placeholder_text("name@example.com")
        self.email_entry.set_input_purpose(Gtk.InputPurpose.EMAIL)
        card.append(self.email_entry)

        password_label = Gtk.Label(label="密码")
        password_label.set_xalign(0)
        password_label.add_css_class("section-label")
        card.append(password_label)
        self.password_entry = Gtk.PasswordEntry()
        self.password_entry.set_show_peek_icon(True)
        self.password_entry.connect("activate", self.on_login_submit)
        card.append(self.password_entry)

        label_label = Gtk.Label(label="备注名（可选）")
        label_label.set_xalign(0)
        label_label.add_css_class("section-label")
        card.append(label_label)
        self.label_entry = Gtk.Entry()
        self.label_entry.set_placeholder_text("例如：主账号")
        self.label_entry.connect("activate", self.on_login_submit)
        card.append(self.label_entry)
        box.append(card)

        self.login_hint = Gtk.Label(label="")
        self.login_hint.set_xalign(0)
        self.login_hint.set_wrap(True)
        self.login_hint.add_css_class("hint")
        box.append(self.login_hint)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.back_btn = Gtk.Button(label="返回账号列表")
        self.back_btn.connect("clicked", lambda *_: self.account_stack.set_visible_child_name("list"))
        actions.append(self.back_btn)
        self.login_btn = Gtk.Button(label="登录并保存")
        self.login_btn.add_css_class("suggested-action")
        self.login_btn.connect("clicked", self.on_login_submit)
        actions.append(self.login_btn)
        box.append(actions)
        return box

    # ------------------------------------------------------------------ #
    # account data
    # ------------------------------------------------------------------ #
    def _on_tab_changed(self, *_):
        if self.stack.get_visible_child_name() == "account":
            self.reload_accounts(select_id=self._selected_id, auto_login_if_empty=True)

    def reload_accounts(self, select_id=None, auto_login_if_empty=False):
        try:
            self._accounts = zaccount.load_accounts()
        except Exception as error:
            self.account_summary.set_text(f"账号文件读取失败：{error}")
            return
        accounts = self._accounts["accounts"]
        if select_id is None:
            select_id = self._selected_id or self._accounts.get("activeId")
        if select_id is None and accounts:
            select_id = accounts[0]["id"]
        self._selected_id = select_id if any(a["id"] == select_id for a in accounts) else None

        self._rebuild_account_list()
        self._update_account_summary()
        self._update_launch_account_label()
        if self._selected_id:
            self._show_detail(self._selected_id)
        else:
            self._show_empty_detail()
        self.import_btn.set_sensitive(zaccount.desktop_export_credentials() is not None)
        if auto_login_if_empty and not accounts and self.account_stack.get_visible_child_name() == "list":
            self.account_stack.set_visible_child_name("login")

    def _rebuild_account_list(self):
        child = self.account_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self.account_list.remove(child)
            child = next_child
        selected_row = None
        for acc in self._accounts["accounts"]:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            name = Gtk.Label(label=display_name(acc))
            name.set_xalign(0)
            name.set_wrap(True)
            box.append(name)
            sub_text = acc.get("email") or f"ID {acc['id']}"
            if self._accounts.get("activeId") == acc["id"]:
                sub_text += " · 启动账号"
            sub = Gtk.Label(label=sub_text)
            sub.set_xalign(0)
            sub.add_css_class("hint")
            box.append(sub)
            row.set_child(box)
            row.account_id = acc["id"]
            self.account_list.append(row)
            if acc["id"] == self._selected_id:
                selected_row = row
        if selected_row is not None:
            self.account_list.select_row(selected_row)

    def _update_account_summary(self):
        accounts = self._accounts["accounts"]
        active = zaccount.active_account(self._accounts)
        if not accounts:
            self.account_summary.set_text("还没有保存的账号。登录后令牌会保存在本机 state/accounts.json（权限 600），不保存密码。")
        elif active:
            self.account_summary.set_text(f"共 {len(accounts)} 个账号 · 启动时使用：{display_name(active)}")
        else:
            self.account_summary.set_text(f"共 {len(accounts)} 个账号 · 启动时沿用桌面版自身登录")

    def _update_launch_account_label(self):
        active = zaccount.active_account(self._accounts)
        if active:
            self.launch_account_label.set_text(f"{display_name(active)}（由启动器切换）")
        else:
            self.launch_account_label.set_text("沿用桌面版当前登录（可在“账号”里导入并管理）")

    def _selected_account(self):
        for acc in self._accounts["accounts"]:
            if acc["id"] == self._selected_id:
                return acc
        return None

    def _show_empty_detail(self):
        self.detail_card.set_visible(False)
        self.empty_label.set_visible(True)

    def _show_detail(self, account_id):
        acc = next((a for a in self._accounts["accounts"] if a["id"] == account_id), None)
        if acc is None:
            self._show_empty_detail()
            return
        self._selected_id = account_id
        self.empty_label.set_visible(False)
        self.detail_card.set_visible(True)
        info = acc.get("info") or {}
        self.detail_name.set_text(display_name(acc))
        sub_parts = []
        if acc.get("email"):
            sub_parts.append(acc["email"])
        if info.get("user_name") and info["user_name"] != display_name(acc):
            sub_parts.append(info["user_name"])
        sub_parts.append(f"ID {acc['id']}")
        self.detail_sub.set_text(" · ".join(sub_parts))

        premium = bool(info.get("premium"))
        self.badge_premium.set_text("高级会员" if premium else ("普通账号" if info else "信息未刷新"))
        self.badge_premium.remove_css_class("pill-premium")
        self.badge_premium.remove_css_class("pill-free")
        self.badge_premium.add_css_class("pill-premium" if premium else "pill-free")
        self.badge_active.set_visible(self._accounts.get("activeId") == account_id)

        daily = int(info.get("downloads_daily") or 0)
        limit = int(info.get("downloads_limit") or 0)
        if info:
            self.downloads_label.set_text(f"今日下载：{daily} / {limit}" if limit else f"今日下载：{daily}")
            self.downloads_bar.set_visible(limit > 0)
            self.downloads_bar.set_fraction(min(1.0, daily / limit) if limit > 0 else 0.0)
            donations = info.get("donations", 0)
            if isinstance(donations, float) and donations.is_integer():
                donations = int(donations)
            self.donations_label.set_text(f"捐助余额：{donations}")
            expiry = info.get("premium_expiration") or ""
            if expiry:
                self.expiry_label.set_text(f"会员到期：{expiry}")
            elif premium:
                self.expiry_label.set_text("高级会员已生效")
            else:
                self.expiry_label.set_text("")
            fetched = str(info.get("fetchedAt") or "")
            self.detail_hint.set_text(f"信息更新于 {fetched[:19].replace('T', ' ')}" if fetched else "")
        else:
            self.downloads_label.set_text("还没有账号信息")
            self.downloads_bar.set_visible(False)
            self.donations_label.set_text("")
            self.expiry_label.set_text("")
            self.detail_hint.set_text("点击“刷新信息”从 Z-Library 获取账号详情。")

        links = info.get("links") or {}
        self.open_profile_btn.set_sensitive(bool(full_link(links.get("profile"), info)))
        self.open_edit_btn.set_sensitive(bool(full_link(links.get("edit"), info)))
        is_active = self._accounts.get("activeId") == account_id
        self.active_btn.set_label("取消使用此账号" if is_active else "使用此账号启动")

    def _on_account_selected(self, listbox, row):
        if row is None:
            return
        account_id = getattr(row, "account_id", None)
        if account_id:
            self._selected_id = account_id
            self._show_detail(account_id)

    def _set_account_busy(self, busy):
        self._account_busy = busy
        for widget in (self.add_btn, self.refresh_btn, self.active_btn,
                       self.open_profile_btn, self.open_edit_btn, self.remove_btn,
                       self.login_btn, self.back_btn, self.email_entry, self.password_entry,
                       self.label_entry, self.account_list):
            widget.set_sensitive(not busy)
        self.import_btn.set_sensitive(not busy and zaccount.desktop_export_credentials() is not None)

    def _run_account_task(self, message, fn, on_done, on_error=None):
        if self._account_busy:
            return
        self._set_account_busy(True)
        self.detail_hint.set_text(message)
        self.login_hint.set_text(message)

        def worker():
            try:
                result = fn()
            except Exception as error:
                GLib.idle_add(self._account_task_failed, error, on_error)
            else:
                GLib.idle_add(self._account_task_done, result, on_done)
            return False

        threading.Thread(target=worker, daemon=True).start()

    def _account_task_done(self, result, on_done):
        self._set_account_busy(False)
        if on_done:
            on_done(result)
        return False

    def _account_task_failed(self, error, on_error):
        self._set_account_busy(False)
        if on_error:
            on_error(error)
        else:
            self.detail_hint.set_text(f"操作失败：{error}")
            self.show_info("操作失败", str(error))
        return False

    def on_add_clicked(self, *_):
        self.email_entry.set_text("")
        self.password_entry.set_text("")
        self.label_entry.set_text("")
        self.login_hint.set_text("")
        self.account_stack.set_visible_child_name("login")
        self.email_entry.grab_focus()

    def on_login_submit(self, *_):
        email = self.email_entry.get_text().strip()
        password = self.password_entry.get_text()
        label = self.label_entry.get_text().strip()
        if not email or not password:
            self.login_hint.set_text("请输入邮箱和密码。")
            self.login_hint.remove_css_class("ok")
            self.login_hint.add_css_class("error")
            return
        self.login_hint.remove_css_class("error")
        self.login_hint.remove_css_class("ok")

        def task():
            credentials = zaccount.login(email, password)
            info = zaccount.fetch_info(credentials)
            record = zaccount.upsert_account({
                "id": credentials["id"], "key": credentials["key"], "email": email,
                "label": label, "info": info,
            }, source="login")
            return record

        def done(record):
            self.password_entry.set_text("")
            self.email_entry.set_text("")
            self.label_entry.set_text("")
            self.login_hint.set_text(f"已添加账号：{display_name(record)}")
            self.login_hint.add_css_class("ok")
            self.account_stack.set_visible_child_name("list")
            self.reload_accounts(select_id=record["id"])

        def failed(error):
            self.login_hint.add_css_class("error")
            self.login_hint.set_text(f"登录失败：{error}")

        self._run_account_task("正在登录并获取账号信息…", task, done, failed)

    def on_import_clicked(self, *_):
        creds = zaccount.desktop_export_credentials()
        if not creds:
            self.show_info("无法导入", "没有找到桌面版导出的登录信息。请先用本启动器启动一次 Z-Library（原版登录状态会自动同步过来）。")
            return

        def task():
            info = zaccount.fetch_info(creds)
            inferred_label = "桌面版当前账号"
            return zaccount.upsert_account({
                "id": creds["id"], "key": creds["key"], "label": inferred_label, "info": info,
            }, source="desktop")

        def done(record):
            self.detail_hint.set_text(f"已导入账号：{display_name(record)}")
            self.reload_accounts(select_id=record["id"])

        self._run_account_task("正在导入桌面版当前登录…", task, done)

    def on_refresh_clicked(self, *_):
        acc = self._selected_account()
        if acc is None:
            return

        def task():
            return zaccount.refresh_account(acc, update=True)

        def done(_info):
            self.reload_accounts(select_id=acc["id"])
            self.detail_hint.set_text("账号信息已刷新。")

        self._run_account_task("正在刷新账号信息…", task, done)

    def on_active_clicked(self, *_):
        acc = self._selected_account()
        if acc is None:
            return
        try:
            currently_active = self._accounts.get("activeId") == acc["id"]
            zaccount.set_active(None if currently_active else acc["id"])
            self.reload_accounts(select_id=acc["id"])
            self.detail_hint.set_text(
                "已取消：下次启动沿用桌面版自身登录。"
                if currently_active else "已设为启动账号：下次启动 Z-Library 时生效。"
            )
        except Exception as error:
            self.show_info("操作失败", str(error))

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
            self.show_info("链接不可用", "请先点击“刷新信息”，拿到该账号的页面链接。")
            return
        open_uri(self, url)

    def on_remove_clicked(self, *_):
        acc = self._selected_account()
        if acc is None:
            return
        try:
            zaccount.remove_account(acc["id"])
            self._selected_id = None
            self.reload_accounts()
            if not self._accounts["accounts"]:
                self.account_stack.set_visible_child_name("login")
        except Exception as error:
            self.show_info("移除失败", str(error))

    # ------------------------------------------------------------------ #
    # more menu actions
    # ------------------------------------------------------------------ #
    def on_probe_clicked(self, *_):
        self._set_launch_busy(True)
        self.status.remove_css_class("ok")
        self.status.remove_css_class("warn")
        self.status.add_css_class("warn")
        self.status.set_text("正在测速：每个镜像只请求 1 次…")

        def worker():
            try:
                result = subprocess.run(
                    ["node", str(ROOT / "lib" / "probe.js")],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=180,
                )
                code = result.returncode
                output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
            except Exception as error:
                code, output = -1, str(error)
            GLib.idle_add(self._after_probe, code, output)
            return False

        threading.Thread(target=worker, daemon=True).start()

    def _after_probe(self, code, output):
        self._set_launch_busy(False)
        tail = "\n".join(output.splitlines()[-10:])
        if code == 0:
            self.refresh_build_status()
            self.status.set_text("测速完成。勾选“使用测速缓存”后，下次启动会使用最快的几个镜像。")
            self.status.remove_css_class("ok")
            self.status.add_css_class("warn")
            self.show_info("测速完成", tail)
        else:
            self.status.set_text("测速失败，请查看提示。")
            self.show_info("测速失败", tail or output)
        return False

    def on_rebuild_clicked(self, *_):
        self._set_launch_busy(True)
        self.status.remove_css_class("ok")
        self.status.remove_css_class("warn")
        self.status.add_css_class("warn")
        self.status.set_text("正在重建汉化版…")

        def worker():
            try:
                result = subprocess.run(
                    ["node", str(ROOT / "lib" / "build.js")],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=300,
                )
                code = result.returncode
                output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
            except Exception as error:
                code, output = -1, str(error)
            GLib.idle_add(self._after_rebuild, code, output)
            return False

        threading.Thread(target=worker, daemon=True).start()

    def _after_rebuild(self, code, output):
        self._set_launch_busy(False)
        tail = "\n".join(output.splitlines()[-10:])
        if code == 0:
            self.refresh_build_status()
            self.show_info("重建完成", tail)
        else:
            self.status.remove_css_class("ok")
            self.status.add_css_class("error")
            self.status.set_text("重建失败，请查看提示。")
            self.show_info("重建失败", tail or output)
        return False

    def on_uninstall_clicked(self, *_):
        if not (ROOT / "build").exists() and not BUILD_STATE.exists():
            self.show_info("无需卸载", "当前没有已生成的汉化副本。")
            return
        dialog = Gtk.AlertDialog()
        dialog.set_message("卸载汉化版副本？")
        dialog.set_detail(f"将删除 {ROOT / 'build'} 和构建状态。\n账号、令牌、测速缓存与原版 Z-Library 都会保留。")
        dialog.set_buttons(["取消", "卸载"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.set_modal(True)
        self._uninstall_dialog = dialog
        dialog.choose(self, None, self._on_uninstall_choice)

    def _on_uninstall_choice(self, dialog, result):
        try:
            response = dialog.choose_finish(result)
        except Exception as error:
            self.show_info("操作失败", str(error))
            return
        if response != 1:
            return
        self._set_launch_busy(True)
        self.status.remove_css_class("ok")
        self.status.remove_css_class("warn")
        self.status.add_css_class("warn")
        self.status.set_text("正在卸载汉化副本…")

        def worker():
            try:
                proc = subprocess.run(
                    [str(ROOT / "zlib-hans"), "clean"],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=120,
                )
                code = proc.returncode
                output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            except Exception as error:
                code, output = -1, str(error)
            GLib.idle_add(self._after_uninstall, code, output)
            return False

        threading.Thread(target=worker, daemon=True).start()

    def _after_uninstall(self, code, output):
        self._set_launch_busy(False)
        tail = "\n".join(output.splitlines()[-10:])
        if code == 0:
            self.refresh_build_status()
            self.show_info("卸载完成", tail or "已删除汉化副本。")
        else:
            self.status.remove_css_class("ok")
            self.status.add_css_class("error")
            self.status.set_text("卸载失败，请查看提示。")
            self.show_info("卸载失败", tail or output)
        return False

    def on_usage_clicked(self, *_):
        self._set_launch_busy(True)
        self.status.remove_css_class("ok")
        self.status.remove_css_class("warn")
        self.status.add_css_class("warn")
        self.status.set_text("正在统计磁盘占用…")

        def worker():
            try:
                report = disk_usage_report()
                code = 0
            except Exception as error:
                code, report = -1, str(error)
            GLib.idle_add(self._after_usage_scan, code, report)
            return False

        threading.Thread(target=worker, daemon=True).start()

    def _after_usage_scan(self, code, report):
        self._set_launch_busy(False)
        self.refresh_build_status()
        if code != 0:
            self.show_info("统计失败", report)
            return False
        dialog = Gtk.AlertDialog()
        dialog.set_message("Z-Library 磁盘占用")
        dialog.set_detail(report)
        dialog.set_buttons(["关闭", "清理可安全删除的缓存"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.set_modal(True)
        self._usage_dialog = dialog
        dialog.choose(self, None, self._on_usage_choice)
        return False

    def _on_usage_choice(self, dialog, result):
        try:
            response = dialog.choose_finish(result)
        except Exception:
            return
        if response != 1:
            return
        self._set_launch_busy(True)
        self.status.remove_css_class("ok")
        self.status.remove_css_class("warn")
        self.status.add_css_class("warn")
        self.status.set_text("正在清理 Z-Library 缓存…")

        def worker():
            try:
                freed = clear_user_caches()
                code = 0
                report = f"已清理缓存/日志，释放约 {human_size(freed)}。\n\n" + disk_usage_report()
            except Exception as error:
                code, report = -1, str(error)
            GLib.idle_add(self._after_cache_clean, code, report)
            return False

        threading.Thread(target=worker, daemon=True).start()

    def _after_cache_clean(self, code, report):
        self._set_launch_busy(False)
        self.refresh_build_status()
        if code == 0:
            self.show_info("清理完成", report)
        else:
            self.show_info("清理失败", report)
        return False

    def on_open_log(self, *_):
        if not LAUNCH_LOG.exists():
            self.show_info("没有日志", "还没有启动记录。先启动一次 Z-Library。")
            return
        open_uri(self, LAUNCH_LOG.as_uri())

    def _attach_window_icon(self, *_):
        try:
            texture = Gdk.Texture.new_from_filename(str(ICON))
            surface = self.get_surface()
            if surface is not None and hasattr(surface, "set_icon_list"):
                surface.set_icon_list([texture])
        except Exception as error:
            print(f"窗口图标设置失败（不影响使用）：{error}", file=sys.stderr)


class LauncherApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.zlibhans.Launcher", flags=Gio.ApplicationFlags.FLAGS_NONE)

    def do_activate(self):
        install_css()
        window = LauncherWindow(self)
        window.present()


if __name__ == "__main__":
    app = LauncherApp()
    app.run()
