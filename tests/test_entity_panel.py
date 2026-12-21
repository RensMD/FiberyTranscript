from unittest.mock import MagicMock

import ui.entity_panel as entity_panel_module
from ui.entity_panel import EntityPanel


def test_notify_url_change_uses_injected_js_notifier(monkeypatch):
    notify_js = MagicMock()
    panel = EntityPanel(main_window=None, notify_js=notify_js)
    started = []

    class _ImmediateTimer:
        def __init__(self, interval, function, args=None, kwargs=None):
            self._function = function
            self._args = args or ()
            self._kwargs = kwargs or {}
            self.daemon = None
            started.append(self)

        def start(self):
            self._function(*self._args, **self._kwargs)

        def cancel(self):
            pass

    monkeypatch.setattr(entity_panel_module.threading, "Timer", _ImmediateTimer)

    panel._notify_url_change("https://example.fibery.io/General/Internal_Meeting/test-123")

    assert len(started) == 1
    assert started[0].daemon is True
    notify_js.assert_called_once()
    js_code = notify_js.call_args.args[0]
    assert "window.onPanelUrlChanged" in js_code
    assert '"https://example.fibery.io/General/Internal_Meeting/test-123"' in js_code


def test_notify_url_change_ignores_empty_urls():
    notify_js = MagicMock()
    panel = EntityPanel(main_window=None, notify_js=notify_js)

    panel._notify_url_change("")

    notify_js.assert_not_called()


def test_mac_url_poll_reports_each_new_fibery_url_once(monkeypatch):
    import threading

    panel = EntityPanel(main_window=None)
    stop = threading.Event()
    urls = iter([
        None,
        "about:blank",
        "https://example.fibery.io/General/Meeting/a-1",
        "https://example.fibery.io/General/Meeting/a-1",
        "https://example.fibery.io/General/Meeting/b-2",
    ])

    class _Window:
        def get_current_url(self):
            try:
                return next(urls)
            except StopIteration:
                stop.set()
                return None

    reported = []
    monkeypatch.setattr(panel, "_MAC_URL_POLL_S", 0)
    monkeypatch.setattr(panel, "_notify_url_change", reported.append)

    panel._poll_mac_url(_Window(), stop)

    assert reported == [
        "https://example.fibery.io/General/Meeting/a-1",
        "https://example.fibery.io/General/Meeting/b-2",
    ]
