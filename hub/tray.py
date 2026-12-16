"""Native Ubuntu/GNOME System Tray via D-Bus StatusNotifierItem + Canonical DBusMenu.

Zero external C/Python tray libraries needed — speaks directly to Ubuntu's built-in
gnome-shell-extension-appindicator over Gio.DBusConnection.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib  # noqa: E402

from . import APP_ID, APP_NAME

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <signal name="NewToolTip"/>
  </interface>
</node>
"""

DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="Status" type="s" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
  </interface>
</node>
"""

MENU_SHOW = 1
MENU_SEP1 = 2
MENU_CLAUDE_STATUS = 3
MENU_GPT_STATUS = 4
MENU_SEP2 = 5
MENU_REFRESH = 6
MENU_STOP_ALL = 7
MENU_SEP3 = 8
MENU_QUIT = 9


def _load_icon_pixmap(png_path: Path) -> list[tuple[int, int, bytes]]:
    """Convert PNG icon to ARGB32 big-endian bytes expected by org.kde.StatusNotifierItem."""
    if not png_path.is_file():
        return []
    try:
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(png_path), 24, 24, True)
        if not pb.get_has_alpha():
            pb = pb.add_alpha(False, 0, 0, 0)
        w, h = pb.get_width(), pb.get_height()
        rowstride = pb.get_rowstride()
        pixels = pb.get_pixels()
        out = bytearray(w * h * 4)
        idx = 0
        for y in range(h):
            row_start = y * rowstride
            for x in range(w):
                p = row_start + x * 4
                r, g, b, a = pixels[p], pixels[p + 1], pixels[p + 2], pixels[p + 3]
                out[idx] = a
                out[idx + 1] = r
                out[idx + 2] = g
                out[idx + 3] = b
                idx += 4
        return [(w, h, bytes(out))]
    except Exception:
        return []


class SystemTrayIcon:
    """StatusNotifierItem tray controller integrated with GLib main loop."""

    def __init__(
        self,
        icon_png: Path,
        *,
        on_show: Callable[[], None],
        on_refresh: Callable[[], None],
        on_stop_all_prompt: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self._icon_png = icon_png
        self._on_show = on_show
        self._on_refresh = on_refresh
        self._on_stop_all_prompt = on_stop_all_prompt
        self._on_quit = on_quit

        self._conn: Gio.DBusConnection | None = None
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._sni_reg_id = 0
        self._menu_reg_id = 0
        self._owner_id = 0
        self._revision = 1
        self._registered = False

        self._pixmap = _load_icon_pixmap(icon_png)
        self._claude_label = "Claude 调度：检测中…"
        self._gpt_label = "GPT / Codex 调度：检测中…"
        self._tooltip_sub = "本地多平台 AI 账号与调度管理"

    @property
    def active(self) -> bool:
        return self._registered

    def start(self) -> bool:
        try:
            self._conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception:
            return False

        sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML)
        menu_info = Gio.DBusNodeInfo.new_for_xml(DBUSMENU_XML)

        self._sni_reg_id = self._conn.register_object(
            "/StatusNotifierItem",
            sni_info.interfaces[0],
            self._on_sni_call,
            self._on_sni_get_prop,
            None,
        )
        self._menu_reg_id = self._conn.register_object(
            "/MenuBar",
            menu_info.interfaces[0],
            self._on_menu_call,
            self._on_menu_get_prop,
            None,
        )

        self._owner_id = Gio.bus_own_name_on_connection(
            self._conn,
            self._bus_name,
            Gio.BusNameOwnerFlags.NONE,
            self._on_name_acquired,
            None,
        )
        self._register_with_watcher()
        return self._registered

    def _on_name_acquired(self, _conn: Gio.DBusConnection, _name: str) -> None:
        self._register_with_watcher()

    def _register_with_watcher(self) -> None:
        if not self._conn:
            return
        try:
            self._conn.call_sync(
                "org.kde.StatusNotifierWatcher",
                "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher",
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self._bus_name,)),
                None,
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
            self._registered = True
        except Exception:
            self._registered = False

    def stop(self) -> None:
        if self._conn:
            if self._sni_reg_id:
                self._conn.unregister_object(self._sni_reg_id)
                self._sni_reg_id = 0
            if self._menu_reg_id:
                self._conn.unregister_object(self._menu_reg_id)
                self._menu_reg_id = 0
        if self._owner_id:
            Gio.bus_unown_name(self._owner_id)
            self._owner_id = 0
        self._registered = False

    def update_from_snapshot(self, snap: dict[str, Any]) -> None:
        platforms = snap.get("platforms") or {}
        cl = (platforms.get("claude") or {}).get("summary") or {}
        gp = (platforms.get("gpt") or {}).get("summary") or {}
        ov = snap.get("overview") or {}

        cl_st = "运行中" if cl.get("service_running") else "已停止"
        gp_st = "运行中" if gp.get("service_running") else "已停止"
        self._claude_label = f"Claude 调度：{cl_st}（可用 {cl.get('available', 0)}/{cl.get('total', 0)}）"
        self._gpt_label = f"GPT 调度：{gp_st}（可用 {gp.get('available', 0)}/{gp.get('total', 0)}）"
        self._tooltip_sub = (
            f"可用账号 {ov.get('available_accounts', 0)}/{ov.get('total_accounts', 0)} · "
            f"运行中受管服务 {ov.get('running_managed_services', 0)}/{ov.get('total_managed_services', 0)}"
        )
        self._revision += 1
        if self._conn and self._registered:
            try:
                self._conn.emit_signal(
                    None,
                    "/MenuBar",
                    "com.canonical.dbusmenu",
                    "LayoutUpdated",
                    GLib.Variant("(ui)", (self._revision, 0)),
                )
                self._conn.emit_signal(
                    None,
                    "/StatusNotifierItem",
                    "org.kde.StatusNotifierItem",
                    "NewToolTip",
                    None,
                )
            except Exception:
                pass

    def _menu_items(self) -> list[tuple[int, dict[str, GLib.Variant]]]:
        return [
            (MENU_SHOW, {"label": GLib.Variant("s", f"打开 {APP_NAME}"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (MENU_SEP1, {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}),
            (MENU_CLAUDE_STATUS, {"label": GLib.Variant("s", self._claude_label), "enabled": GLib.Variant("b", False), "visible": GLib.Variant("b", True)}),
            (MENU_GPT_STATUS, {"label": GLib.Variant("s", self._gpt_label), "enabled": GLib.Variant("b", False), "visible": GLib.Variant("b", True)}),
            (MENU_SEP2, {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}),
            (MENU_REFRESH, {"label": GLib.Variant("s", "立即刷新状态"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (MENU_STOP_ALL, {"label": GLib.Variant("s", "一键停止全部调度服务…"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
            (MENU_SEP3, {"type": GLib.Variant("s", "separator"), "visible": GLib.Variant("b", True)}),
            (MENU_QUIT, {"label": GLib.Variant("s", "退出管理界面（保留后台服务）"), "enabled": GLib.Variant("b", True), "visible": GLib.Variant("b", True)}),
        ]

    def _on_sni_get_prop(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        prop: str,
    ) -> GLib.Variant:
        if prop == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop == "Id":
            return GLib.Variant("s", APP_ID)
        if prop == "Title":
            return GLib.Variant("s", APP_NAME)
        if prop == "Status":
            return GLib.Variant("s", "Active")
        if prop == "WindowId":
            return GLib.Variant("i", 0)
        if prop == "IconThemePath":
            return GLib.Variant("s", str(Path.home() / ".local/share/icons"))
        if prop == "IconName":
            return GLib.Variant("s", "ai-account-hub" if not self._pixmap else "")
        if prop == "IconPixmap":
            return GLib.Variant("a(iiay)", self._pixmap)
        if prop == "Menu":
            return GLib.Variant("o", "/MenuBar")
        if prop == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", ("", [], APP_NAME, self._tooltip_sub))
        return GLib.Variant("s", "")

    def _on_sni_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        _params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self._on_show)
        invocation.return_value(None)

    def _on_menu_get_prop(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        prop: str,
    ) -> GLib.Variant:
        if prop == "Version":
            return GLib.Variant("u", 3)
        return GLib.Variant("s", "normal")

    def _on_menu_call(
        self,
        _conn: Gio.DBusConnection,
        _sender: str,
        _path: str,
        _iface: str,
        method: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        items = self._menu_items()
        if method == "GetLayout":
            parent_id = params.unpack()[0]
            if parent_id == 0:
                children = [GLib.Variant("(ia{sv}av)", (item_id, props, [])) for item_id, props in items]
                root = (0, {"children-display": GLib.Variant("s", "submenu")}, children)
            else:
                match = next(((iid, pr) for iid, pr in items if iid == parent_id), (parent_id, {}))
                root = (match[0], match[1], [])
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self._revision, root)))
            return
        if method == "GetGroupProperties":
            ids = set(params.unpack()[0])
            res = [(iid, pr) for iid, pr in items if iid in ids]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
            return
        if method == "GetProperty":
            item_id, name = params.unpack()
            props = next((pr for iid, pr in items if iid == item_id), {})
            val = props.get(name, GLib.Variant("s", ""))
            invocation.return_value(GLib.Variant("(v)", (val,)))
            return
        if method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
            return
        if method == "Event":
            item_id, event_id, _data, _ts = params.unpack()
            if event_id == "clicked":
                if item_id == MENU_SHOW:
                    GLib.idle_add(self._on_show)
                elif item_id == MENU_REFRESH:
                    GLib.idle_add(self._on_refresh)
                elif item_id == MENU_STOP_ALL:
                    GLib.idle_add(self._on_stop_all_prompt)
                elif item_id == MENU_QUIT:
                    GLib.idle_add(self._on_quit)
            invocation.return_value(None)
            return
        invocation.return_value(None)
