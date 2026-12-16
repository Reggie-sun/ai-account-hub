"""Native Ubuntu Wayland/HiDPI GTK4 + Libadwaita + WebKitGTK 6.0 Desktop Shell.

Features:
- OS-enforced single instance via Adw.Application (application_id = io.aurelis.AccountHub)
- Native system tray via D-Bus StatusNotifierItem (hub/tray.py)
- Minimize-to-tray on close without stopping external scheduler services
- Clear separation between closing the window / exiting UI vs stopping scheduler daemons
"""

from __future__ import annotations

import os
from pathlib import Path
import threading
from typing import Any

# Ubuntu 24.04 restricts unprivileged user namespaces needed by WebKit bwrap sandbox.
# This app exclusively loads its own 127.0.0.1 loopback server.
os.environ.setdefault("WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS", "1")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("WebKit", "6.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, WebKit  # noqa: E402

from . import APP_ID, APP_NAME  # noqa: E402
from .server import HubController, HubHTTPServer, PROJECT_ROOT  # noqa: E402
from .tray import SystemTrayIcon  # noqa: E402


class HubWindow(Adw.ApplicationWindow):
    """Main desktop window hosting the React/Vite UI over loopback WebKit 6.0."""

    def __init__(self, app: "HubDesktopApp", url: str) -> None:
        super().__init__(
            application=app,
            title=APP_NAME,
            default_width=1360,
            default_height=860,
        )
        self.app_ref = app
        self.set_size_request(900, 620)
        self._apply_window_theme(app.controller.store.get_settings().get("theme", "dark"))

        self.web = WebKit.WebView()
        self.web.set_vexpand(True)
        self.web.set_hexpand(True)
        settings = self.web.get_settings()
        settings.set_enable_developer_extras(False)
        settings.set_enable_smooth_scrolling(True)
        self._set_webview_bg(app.controller.store.get_settings().get("theme", "dark"))

        # Block external navigations inside WebView — open external links in system browser
        self.web.connect("decide-policy", self._on_decide_policy)
        self.web.load_uri(url)

        header = Adw.HeaderBar(css_classes=["flat"])
        header.set_title_widget(Gtk.Label(label=APP_NAME, css_classes=["title"]))
        view = Adw.ToolbarView(content=self.web)
        view.add_top_bar(header)
        self.set_content(view)

        self.connect("close-request", self._on_close_request)

    def _set_webview_bg(self, theme: str) -> None:
        rgba = Gdk.RGBA()
        if theme == "light":
            rgba.parse("#F6F7F9")
        else:
            rgba.parse("#0D0F12")
        self.web.set_background_color(rgba)

    def _apply_window_theme(self, theme: str) -> None:
        mgr = Adw.StyleManager.get_default()
        if theme == "light":
            mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        elif theme == "dark":
            mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        else:
            mgr.set_color_scheme(Adw.ColorScheme.DEFAULT)
        if hasattr(self, "web"):
            self._set_webview_bg(theme)

    def _on_decide_policy(
        self,
        _web: WebKit.WebView,
        decision: WebKit.PolicyDecision,
        decision_type: WebKit.PolicyDecisionType,
    ) -> bool:
        if decision_type == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
            req = decision.get_navigation_action().get_request()
            uri = req.get_uri() or ""
            if uri.startswith(self.app_ref.base_url):
                decision.use()
                return True
            if uri.startswith(("http://", "https://")):
                decision.ignore()
                Gio.AppInfo.launch_default_for_uri(uri, None)
                return True
        return False

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        close_to_tray = bool(self.app_ref.controller.store.get_settings().get("close_to_tray", True))
        if close_to_tray and self.app_ref.tray and self.app_ref.tray.active and not self.app_ref.quitting:
            self.set_visible(False)
            return True  # Keep running in system tray without stopping managed services
        self.app_ref.quit_app()
        return False

    def navigate_hash(self, hash_route: str) -> None:
        script = f"window.location.hash = {hash_route!r};"
        self.web.evaluate_javascript(script, -1, None, None, None, None, None)


class HubDesktopApp(Adw.Application):
    """Single-instance desktop application managing loopback server, GTK window, and tray."""

    def __init__(self, *, start_minimized: bool = False, port: int = 0) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.FLAGS_NONE,
        )
        self._start_minimized = start_minimized
        self._preferred_port = port
        self.quitting = False
        self.window: HubWindow | None = None
        self.tray: SystemTrayIcon | None = None
        self.http_server: HubHTTPServer | None = None
        self.http_thread: threading.Thread | None = None
        self.base_url: str = ""
        self.controller = HubController(
            on_snapshot=self._on_snapshot,
            on_settings_changed=self._on_settings_changed,
        )

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        # Keep app alive even when window is hidden in system tray
        self.hold()

        self.http_server = HubHTTPServer(
            ("127.0.0.1", self._preferred_port),
            self.controller,
            ui_callback=self._on_ui_callback,
        )
        bound_port = self.http_server.server_address[1]
        self.base_url = f"http://127.0.0.1:{bound_port}"
        self.http_thread = threading.Thread(
            target=self.http_server.serve_forever,
            daemon=True,
            name="hub-http",
        )
        self.http_thread.start()
        self.controller.start_polling()

        icon_png = PROJECT_ROOT / "assets/ai-account-hub-24.png"
        self.tray = SystemTrayIcon(
            icon_png,
            on_show=self.show_window,
            on_refresh=self._trigger_refresh,
            on_stop_all_prompt=self._open_stop_all_confirm,
            on_quit=self.quit_app,
        )
        self.tray.start()

    def do_activate(self) -> None:
        first_launch = self.window is None
        if self.window is None:
            self.window = HubWindow(self, self.base_url + "/")
        if first_launch and self._start_minimized and self.tray and self.tray.active:
            self.window.set_visible(False)
            return
        self.show_window()

    def show_window(self) -> None:
        if self.window is None:
            self.window = HubWindow(self, self.base_url + "/")
        self.window.set_visible(True)
        self.window.present()

    def _trigger_refresh(self) -> None:
        threading.Thread(target=self.controller.refresh, kwargs={"force_refresh": True}, daemon=True).start()

    def _open_stop_all_confirm(self) -> None:
        self.show_window()
        if self.window:
            self.window.navigate_hash("#/scheduler?confirmStopAll=1")

    def _on_snapshot(self, snap: dict[str, Any]) -> None:
        if self.tray:
            GLib.idle_add(self.tray.update_from_snapshot, snap)

    def _on_settings_changed(self, settings: dict[str, Any]) -> None:
        theme = str(settings.get("theme") or "dark")
        if self.window:
            GLib.idle_add(self.window._apply_window_theme, theme)

    def _on_ui_callback(self, action: str) -> None:
        if action == "hide":
            GLib.idle_add(self._hide_window)
        elif action == "quit":
            GLib.idle_add(self.quit_app)

    def _hide_window(self) -> None:
        if self.window and self.tray and self.tray.active:
            self.window.set_visible(False)

    def quit_app(self) -> None:
        if self.quitting:
            return
        self.quitting = True
        self.controller.stop_polling()
        if self.tray:
            self.tray.stop()
        if self.http_server:
            try:
                self.http_server.shutdown()
                self.http_server.server_close()
            except Exception:
                pass
        if self.window:
            self.window.destroy()
            self.window = None
        self.release()
        self.quit()


def run_desktop(*, start_minimized: bool = False, port: int = 0) -> int:
    app = HubDesktopApp(start_minimized=start_minimized, port=port)
    return int(app.run([]))
