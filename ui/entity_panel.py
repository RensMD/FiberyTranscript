"""Fibery entity panel - embedded as a second WebView2 in the same WinForms form.

Uses a SplitContainer to host two WebView2 controls side-by-side inside the
existing pywebview BrowserForm. This gives a true single OS window with no
sync code needed: minimize/restore/close/maximize all work natively.

Left panel (main app):  fixed width, not resizable by the splitter.
Right panel (Fibery):   fills all remaining space; window expands to fit.

On macOS, Fibery opens in a separate pywebview window instead, and its URL is
polled so "Select Current Meeting" works the same way.
"""

import logging
import os
import sys
import threading

from config.constants import FIBERY_INSTANCE_URL

logger = logging.getLogger(__name__)

_PANEL_DEFAULT_WIDTH = 900
_MIN_PANEL_WIDTH = 900
_DEFAULT_URL = FIBERY_INSTANCE_URL

# Injected into the Fibery panel after each page load.
# Hooks pushState/replaceState and popstate so SPA navigations
# (which do NOT fire WebView2's SourceChanged) are reported back.
_SPA_URL_HOOK_JS = """(function(){
if(window.__ftUrlHook)return;window.__ftUrlHook=true;
var last=location.href;
function n(){var u=location.href;if(u!==last){last=u;window.chrome.webview.postMessage(u);}}
var p=history.pushState;history.pushState=function(){var r=p.apply(this,arguments);n();return r;};
var r=history.replaceState;history.replaceState=function(){var v=r.apply(this,arguments);n();return v;};
window.addEventListener('popstate',n);
})();"""


def _get_winforms_form(main_window):
    """Return the WinForms BrowserForm for the given pywebview window."""
    from webview.platforms.winforms import BrowserView
    return BrowserView.instances[main_window.uid]


def _get_cache_dir():
    """Return the webview cache directory set by start_webview()."""
    try:
        from webview.platforms.winforms import cache_dir
        return cache_dir
    except ImportError:
        return None


class EntityPanel:
    _URL_NOTIFY_DEBOUNCE_S = 0.2

    def __init__(self, main_window, settings=None, notify_js=None):
        self._main = main_window
        self._settings = settings
        self._notify_js = notify_js
        self._split = None          # WinForms SplitContainer
        self._panel_wv = None       # second WebView2 control
        self._original_width = None
        self._original_min_width = None
        self._url_notify_lock = threading.Lock()
        self._url_notify_timer = None  # debounce timer for SourceChanged → JS
        # macOS: Fibery opens in its own pywebview window (WebView2 docking is
        # Windows-only). Its URL is polled to drive "Select Current Meeting".
        self._mac_window = None
        self._mac_lock = threading.Lock()
        if sys.platform == "darwin" and main_window is not None:
            # A leftover Fibery window would keep the app running after the
            # main window closes, so close it together with the main window.
            main_window.events.closed += self.close

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_open(self):
        if sys.platform == "darwin":
            return self._mac_window is not None
        return self._split is not None

    def get_current_url(self) -> str:
        """Return the current URL displayed in the entity panel WebView2."""
        if sys.platform == "darwin":
            return self._mac_current_url(self._mac_window)
        if self._panel_wv is None:
            return ""
        try:
            form = _get_winforms_form(self._main)
            from System import Func, Type
            result = [""]
            def _get():
                try:
                    if self._panel_wv.CoreWebView2 is not None:
                        result[0] = self._panel_wv.CoreWebView2.Source or ""
                except Exception:
                    logger.exception("get_current_url failed")
            form.Invoke(Func[Type](_get))
            return result[0]
        except Exception:
            logger.exception("get_current_url invoke failed")
            return ""

    def open(self, url: str):
        """Open (or navigate) the Fibery panel with the given URL."""
        if sys.platform == "darwin":
            self._open_mac_window(url)
            return
        if sys.platform != "win32":
            logger.warning("EntityPanel only supported on Windows and macOS")
            return

        if self._split is not None:
            # Already open - just navigate
            self._navigate(url)
            return

        form = _get_winforms_form(self._main)
        # Use Func[Type] matching pywebview's own Invoke pattern
        from System import Func, Type
        form.Invoke(Func[Type](lambda: self._build_panel(form, url)))

    def open_default(self):
        """Open the panel with the configured default page, or the workspace root."""
        url = _DEFAULT_URL
        if self._settings and self._settings.default_panel_page:
            url = self._settings.default_panel_page
        self.open(url)
        if sys.platform == "darwin" and self._main is not None:
            # Opened at startup: keep the app window in front of the new Fibery window.
            self._main.show()

    def close(self):
        """Remove the Fibery panel and restore the original window size."""
        if sys.platform == "darwin":
            win, self._mac_window = self._mac_window, None
            if win is not None:
                try:
                    win.destroy()
                except Exception:
                    logger.debug("Closing the Fibery window failed", exc_info=True)
            return
        if sys.platform != "win32":
            return
        if self._split is None:
            return

        form = _get_winforms_form(self._main)
        from System import Func, Type
        form.Invoke(Func[Type](lambda: self._destroy_panel(form)))

    # ------------------------------------------------------------------
    # Internal - macOS separate Fibery window
    # ------------------------------------------------------------------

    _MAC_URL_POLL_S = 1.0

    def _open_mac_window(self, url: str) -> None:
        """Show Fibery in its own window next to the app window."""
        import webview

        with self._mac_lock:  # startup open and a link click can race
            win = self._mac_window
            if win is None:
                win = webview.create_window("Fibery", url, **self._mac_window_geometry())
                if win is not None:
                    self._watch_mac_window(win)
                return
        win.load_url(url)
        win.show()

    def _watch_mac_window(self, win) -> None:
        self._mac_window = win
        stop = threading.Event()

        def _on_closed():
            stop.set()
            if self._mac_window is win:
                self._mac_window = None

        win.events.closed += _on_closed
        threading.Thread(
            target=self._poll_mac_url,
            args=(win, stop),
            daemon=True,
            name="fibery-window-url",
        ).start()

    def _mac_window_geometry(self) -> dict:
        """Match the app window's height and sit to its right when that fits."""
        geometry = {"width": _PANEL_DEFAULT_WIDTH, "height": 800}
        if self._main is None:
            return geometry
        try:
            import webview

            geometry["height"] = self._main.height
            x = self._main.x + self._main.width + 8
            screens = webview.screens
            if not screens or x + _PANEL_DEFAULT_WIDTH <= screens[0].width:
                geometry.update(x=x, y=self._main.y)
        except Exception:
            logger.debug("Could not place the Fibery window", exc_info=True)
        return geometry

    @staticmethod
    def _mac_current_url(win) -> str:
        if win is None:
            return ""
        try:
            url = win.get_current_url() or ""
        except Exception:
            logger.debug("Reading the Fibery window URL failed", exc_info=True)
            return ""
        return url if url.startswith("http") else ""

    def _poll_mac_url(self, win, stop: threading.Event) -> None:
        """Report URL changes (including in-app SPA navigation) to the main UI."""
        last = ""
        while not stop.wait(self._MAC_URL_POLL_S):
            url = self._mac_current_url(win)
            if url and url != last:
                last = url
                self._notify_url_change(url)

    # ------------------------------------------------------------------
    # Internal - UI thread helpers
    # ------------------------------------------------------------------

    def _build_panel(self, form, url: str):
        """Create SplitContainer + second WebView2. Runs on UI thread."""
        try:
            import System.Windows.Forms as WinForms
            import System.Drawing as Drawing

            # Grab the existing WebView2 control (stored directly on form by pywebview)
            wv = form.webview

            # Record original geometry
            self._original_width = form.Width
            self._original_min_width = form.MinimumSize.Width
            chrome_w = form.Width - form.ClientSize.Width

            # Compute left-pane width from the pywebview min_size (logical px).
            # form.MinimumSize is unreliable (WinForms DPI auto-scale can
            # make it equal to form.Width). So we read the logical value and
            # scale it ourselves using the ratio of physical/logical width.
            min_logical_w = self._main.min_size[0]
            initial_logical_w = self._main.initial_width
            if min_logical_w and min_logical_w > 0:
                dpi_scale = self._original_min_width / min_logical_w
            else:
                dpi_scale = form.DeviceDpi / 96.0
            splitter_dist = int(min_logical_w * dpi_scale) - chrome_w

            logger.info(
                "DPI debug: min_logical=%d, initial_logical=%d, form.Width=%d, "
                "form.MinimumSize.Width=%d, DeviceDpi=%d, dpi_scale=%.4f, "
                "chrome_w=%d, splitter_dist=%d",
                min_logical_w, initial_logical_w or 0, self._original_width,
                self._original_min_width, form.DeviceDpi, dpi_scale,
                chrome_w, splitter_dist,
            )

            # Create the second WebView2 BEFORE modifying the form layout,
            # so a failure here leaves the window untouched.
            panel_wv = self._create_webview2(url)
            panel_wv.Dock = WinForms.DockStyle.Fill

            # --- Build SplitContainer ---
            split = WinForms.SplitContainer()
            split.Dock = WinForms.DockStyle.Fill
            split.Orientation = WinForms.Orientation.Vertical
            split.FixedPanel = WinForms.FixedPanel.Panel1
            split.IsSplitterFixed = True
            split.SplitterWidth = 1

            # Move existing WebView2 into Panel1
            form.Controls.Remove(wv)
            wv.Dock = WinForms.DockStyle.Fill
            split.Panel1.Controls.Add(wv)
            split.Panel2.Controls.Add(panel_wv)

            # Add SplitContainer to form so it gets a real size
            form.Controls.Add(split)
            form.Controls.SetChildIndex(split, 0)

            # Expand window BEFORE setting splitter distance
            # (SplitContainer validates these against its current Width)
            new_min_w = splitter_dist + _MIN_PANEL_WIDTH + chrome_w + split.SplitterWidth
            form.MinimumSize = Drawing.Size(
                new_min_w, form.MinimumSize.Height
            )
            form.Width = max(self._original_width + _PANEL_DEFAULT_WIDTH, form.MinimumSize.Width)

            # Now the SplitContainer has a real Width - safe to set constraints.
            # Keep Panel1MinSize low so it doesn't clamp SplitterDistance upward
            # (splitter is fixed anyway so the user can't drag it).
            split.Panel1MinSize = splitter_dist
            split.Panel2MinSize = _MIN_PANEL_WIDTH
            split.SplitterDistance = splitter_dist

            self._split = split
            self._panel_wv = panel_wv

            logger.info(
                "Entity panel opened - original_w: %d, client_w: %d, "
                "new_min: %d, new_w: %d, splitter_dist_set: %d, "
                "panel1_actual: %d, panel2_actual: %d, split_w: %d",
                self._original_width, form.ClientSize.Width,
                form.MinimumSize.Width, form.Width, split.SplitterDistance,
                split.Panel1.Width, split.Panel2.Width, split.Width
            )

        except Exception:
            logger.exception("Failed to build entity panel")

    def _create_webview2(self, url: str):
        """Create and return a new WebView2 control with persistent storage.

        NOTE: CoreWebView2CreationProperties is in WinForms namespace, not Core.
        """
        # These are already loaded by edgechromium.py - just import them
        from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2

        panel_wv = WebView2()

        # Persistent user-data folder so Fibery login survives restarts
        props = CoreWebView2CreationProperties()
        cache = _get_cache_dir()
        if cache:
            props.UserDataFolder = os.path.join(cache, "fibery_panel")
        panel_wv.CreationProperties = props

        # Navigate once the core is ready
        _url = url

        def _fire_url_changed(url):
            """Notify the main webview of a panel URL change (on background thread)."""
            self._notify_url_change(url)

        def on_web_message(sender, args):
            """Handle URL change messages from the injected SPA pushState hook."""
            try:
                import json as _json
                url = _json.loads(args.WebMessageAsJson)
                _fire_url_changed(url)
            except Exception:
                logger.debug("WebMessageReceived callback error", exc_info=True)

        def on_nav_completed(sender, args):
            """Inject SPA URL hook after each page load."""
            try:
                if sender.CoreWebView2:
                    sender.CoreWebView2.ExecuteScriptAsync(_SPA_URL_HOOK_JS)
            except Exception:
                logger.debug("Nav completed script injection error", exc_info=True)

        def on_init_complete(sender, args):
            try:
                if args.IsSuccess:
                    sender.CoreWebView2.WebMessageReceived += on_web_message
                    sender.CoreWebView2.NavigationCompleted += on_nav_completed
                    sender.CoreWebView2.Navigate(_url)
                else:
                    logger.error("WebView2 init failed: %s", args.InitializationException)
            except Exception:
                logger.exception("Navigation after init failed")

        panel_wv.CoreWebView2InitializationCompleted += on_init_complete

        # Track URL changes (real navigations) and notify JS
        def on_source_changed(sender, args):
            try:
                url = sender.CoreWebView2.Source if sender.CoreWebView2 else ""
                _fire_url_changed(url)
            except Exception:
                logger.debug("SourceChanged callback error", exc_info=True)

        panel_wv.SourceChanged += on_source_changed
        panel_wv.EnsureCoreWebView2Async(None)
        return panel_wv

    def _notify_url_change(self, url: str) -> None:
        """Forward a Fibery panel URL change to the main window JS safely.

        Debounced: rapid-fire SourceChanged / SPA pushState events are coalesced
        into a single JS callback after _URL_NOTIFY_DEBOUNCE_S of quiet time.
        This prevents evaluate_js() storms that can destabilise WebView2.
        """
        if not url:
            return

        import json

        js_code = (
            "window.onPanelUrlChanged && "
            f"window.onPanelUrlChanged({json.dumps(url)})"
        )

        def _dispatch():
            if self._notify_js:
                try:
                    self._notify_js(js_code)
                except Exception:
                    logger.debug("Panel URL change via app notifier failed", exc_info=True)
                return

            if not self._main:
                return

            try:
                self._main.evaluate_js(js_code)
            except Exception:
                logger.debug("Panel URL change notify skipped", exc_info=True)

        with self._url_notify_lock:
            if self._url_notify_timer is not None:
                self._url_notify_timer.cancel()
            self._url_notify_timer = threading.Timer(
                self._URL_NOTIFY_DEBOUNCE_S, _dispatch
            )
            self._url_notify_timer.daemon = True
            self._url_notify_timer.start()

    def _navigate(self, url: str):
        """Navigate the already-open panel to a new URL."""
        if self._panel_wv is None:
            return
        try:
            form = _get_winforms_form(self._main)
            from System import Func, Type
            panel_wv = self._panel_wv

            def _do():
                try:
                    if panel_wv.CoreWebView2 is not None:
                        panel_wv.CoreWebView2.Navigate(url)
                except Exception:
                    logger.exception("Navigate failed")

            form.Invoke(Func[Type](_do))
        except Exception:
            logger.exception("_navigate failed")

    def _destroy_panel(self, form):
        """Remove SplitContainer and restore original layout. Runs on UI thread."""
        try:
            import System.Windows.Forms as WinForms
            import System.Drawing as Drawing

            split = self._split
            panel_wv = self._panel_wv

            if split is None:
                return

            # Recover the main WebView2 from Panel1
            wv = None
            if split.Panel1.Controls.Count > 0:
                wv = split.Panel1.Controls[0]
                split.Panel1.Controls.Remove(wv)

            form.Controls.Remove(split)

            # Restore the main WebView2 to the form
            if wv is not None:
                wv.Dock = WinForms.DockStyle.Fill
                form.Controls.Add(wv)
                form.Controls.SetChildIndex(wv, 0)

            # Dispose panel WebView2 and SplitContainer
            try:
                if panel_wv is not None:
                    panel_wv.Dispose()
            except Exception:
                logger.debug("panel_wv dispose error", exc_info=True)

            try:
                split.Dispose()
            except Exception:
                logger.debug("split dispose error", exc_info=True)

            # Restore original window size (min-size first to avoid clamping)
            if self._original_min_width is not None:
                form.MinimumSize = Drawing.Size(
                    self._original_min_width, form.MinimumSize.Height
                )
            if self._original_width is not None:
                form.Width = self._original_width

            self._split = None
            self._panel_wv = None

            logger.info("Entity panel closed")

        except Exception:
            logger.exception("Failed to destroy entity panel")
