"""Fibery Transcript - Entry point.

Lightweight cross-platform audio transcription tool.
Captures mic + speaker audio, transcribes with speaker diarization,
and integrates with Fibery.io for meeting summarization.
"""

import os
import platform as platform_module
import sys

# Configure ffmpeg PATH before any imports that might use pydub.
# pydub checks PATH at import time, so this must happen first.
_ffmpeg_configured = False
_ffmpeg_error = None


def _get_platform_key():
    """Return platform key matching static-ffmpeg's naming convention."""
    machine = platform_module.machine().lower()
    is_arm = machine in ("arm64", "aarch64")

    if sys.platform == "win32":
        return "win32"
    if sys.platform == "darwin":
        return "darwin_arm64" if is_arm else "darwin"
    # Linux
    return "linux_arm64" if is_arm else "linux"


def _get_bundled_ffmpeg_dir():
    """Find ffmpeg directory in PyInstaller bundle. Returns None if not found."""
    if not getattr(sys, "frozen", False):
        return None

    bundle_dir = sys._MEIPASS  # type: ignore[attr-defined]
    platform_key = _get_platform_key()
    bin_dir = os.path.join(bundle_dir, "static_ffmpeg", "bin", platform_key)
    ffmpeg_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

    if os.path.isfile(os.path.join(bin_dir, ffmpeg_name)):
        return bin_dir
    return None


# Frozen builds: use ONLY bundled ffmpeg, never download
# Dev builds: use static-ffmpeg package (may download on first run)
if getattr(sys, "frozen", False):
    bundled_dir = _get_bundled_ffmpeg_dir()
    if bundled_dir:
        os.environ["PATH"] = bundled_dir + os.pathsep + os.environ.get("PATH", "")
        _ffmpeg_configured = True
    else:
        _ffmpeg_error = "Bundled ffmpeg not found in frozen build"
else:
    try:
        import static_ffmpeg
        ffmpeg_path, _ = static_ffmpeg.run.get_or_fetch_platform_executables_else_raise()
        bin_dir = os.path.dirname(ffmpeg_path)
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
        _ffmpeg_configured = True
    except Exception as e:
        _ffmpeg_error = str(e)

# Frozen macOS builds embed a Python whose OpenSSL looks for CA certificates at
# build-machine paths that do not exist on the user's Mac. Use the bundled
# certifi store so plain urllib/ssl HTTPS calls can verify certificates.
if getattr(sys, "frozen", False) and sys.platform == "darwin":
    try:
        import certifi

        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except ImportError:
        pass

import logging

if sys.platform == "win32":
    import ctypes

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("com.fiberytranscript.app")

from app import FiberyTranscriptApp
from config.settings import Settings
from ui.api_bridge import ApiBridge
from ui.window import create_window, start_webview
from config.constants import APP_VERSION
from utils.logging_config import setup_logging
from utils.platform_utils import get_data_dir
from utils.single_instance import acquire_single_instance_guard
from utils.webview_cache import refresh_main_webview_cache_if_needed


def main():
    if "--self-test" in sys.argv:
        sys.exit(_self_test())

    # Initialize
    data_dir = get_data_dir()
    setup_logging(data_dir)

    logger = logging.getLogger(__name__)
    logger.info("Fibery Transcript starting...")
    if _ffmpeg_configured:
        logger.info("ffmpeg available for MP3/M4A support")
    else:
        logger.error("ffmpeg not available: %s", _ffmpeg_error or "unknown error")
        logger.warning("MP3/M4A/AAC/WMA/WEBM file support will not work")
    logger.info("Data directory: %s", data_dir)

    instance_guard = acquire_single_instance_guard()
    if instance_guard is None:
        logger.info("Duplicate launch detected; exiting without starting a second instance")
        return

    try:
        # Load settings
        settings_path = data_dir / "settings.json"
        settings = Settings.load(settings_path)

        # Merge installer preferences (written by the Windows installer on install/upgrade)
        if settings.merge_installer_prefs(data_dir):
            logger.info("Merged installer preferences into settings")
            settings.save(settings_path)

        refresh_main_webview_cache_if_needed(data_dir, APP_VERSION)

        # Create app
        app = FiberyTranscriptApp(settings, data_dir)

        # Create API bridge
        bridge = ApiBridge(app)

        # Create window
        window = create_window(bridge, confirm_close=False)
        app.window = window

        # Create entity side panel (attached to main window)
        from ui.entity_panel import EntityPanel

        app.entity_panel = EntityPanel(window, settings=app.settings, notify_js=app._notify_js)

        # Start power monitoring for sleep/wake detection
        from utils.power_monitor import create_power_monitor

        power_monitor = create_power_monitor(
            on_sleep=app.on_system_sleep,
            on_wake=app.on_system_wake,
        )
        if power_monitor:
            power_monitor.start()
            app._power_monitor = power_monitor

        def _on_closing():
            """Conditionally show quit confirmation, or minimize to tray."""
            # Consume the tray-quit flag so it does not persist after a cancelled dialog
            tray_quit = getattr(app, "_tray_quit_requested", False)
            app._tray_quit_requested = False

            # Minimize to tray instead of closing, unless shutting down or tray-quit.
            # Not on macOS: there is no tray icon there, and Cmd+Q/logout also
            # arrive here, so hiding would strand the window and block quitting.
            if (
                sys.platform != "darwin"
                and app.settings.minimize_to_tray_on_close
                and not app._is_shutting_down
                and not tray_quit
            ):
                window.hide()
                return False  # Prevent window destruction

            if app.needs_close_confirmation:
                # Enable the native confirm dialog; pywebview checks this
                # right after the closing event, so toggling it here works.
                # Do not begin shutdown yet - user may cancel the dialog.
                window.confirm_close = True
                return  # begin_shutdown will run in _on_closed
            window.confirm_close = False
            app.begin_shutdown()

        def _on_closed():
            """Ensure cleanup runs after the window is actually closed."""
            app.begin_shutdown()

        window.events.closing += _on_closing
        window.events.closed += _on_closed

        # Set up system tray (optional, in background)
        _setup_tray(app, window)
        quit_observer = _install_macos_quit_hook(app)  # noqa: F841 - keep alive

        # Start webview event loop (blocks until window closes)
        logger.info("Starting UI...")
        debug = "--debug" in sys.argv
        start_webview(debug=debug)

        # Ensure cleanup ran (begin_shutdown is also called by the closing event,
        # but call again in case the window was destroyed without firing it).
        app.begin_shutdown()
        app.stop_background_scanning()

        logger.info("FiberyTranscript exiting.")

        # Force-exit once cleanup has run. Windows: the .NET runtime's finalizer
        # thread can race against interpreter teardown and raise a noisy
        # NullReferenceException. macOS: the Cocoa loop has stopped, so a
        # leftover non-daemon thread would leave a frozen app in the Dock.
        # os._exit() skips atexit handlers and finalizers.
        if sys.platform in ("win32", "darwin"):
            instance_guard.release()
            os._exit(0)
    finally:
        instance_guard.release()


def _install_macos_quit_hook(app):
    """Run shutdown cleanup when macOS quits the app (Cmd+Q, Dock > Quit, logout).

    On those paths NSApplication exits the process right after the quit is
    approved, so the cleanup after start_webview() never runs. Returns the
    observer token (keep a reference), or None off macOS.
    """
    if sys.platform != "darwin":
        return None
    try:
        from AppKit import NSApplicationWillTerminateNotification
        from Foundation import NSNotificationCenter
    except ImportError:
        return None

    def _on_will_terminate(_notification):
        try:
            app.begin_shutdown()
            app.stop_background_scanning()
        except Exception:
            logging.getLogger(__name__).exception("Shutdown on macOS quit failed")

    return NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
        NSApplicationWillTerminateNotification, None, None, _on_will_terminate
    )


def _self_test() -> int:
    """Check that a (packaged) build can load its native parts. Used by CI.

    Prints one line per check and returns a process exit code.
    """
    import importlib
    import subprocess

    from utils.platform_utils import get_resource_path

    def ffmpeg():
        if not _ffmpeg_configured:
            raise RuntimeError(_ffmpeg_error or "not configured")
        out = subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True, timeout=60)
        return out.stdout.decode(errors="replace").splitlines()[0]

    def audio():
        import sounddevice as sd
        import soundfile

        devices = sd.query_devices()
        return f"{sd.get_portaudio_version()[1]}; {len(devices)} devices; libsndfile {soundfile.__libsndfile_version__}"

    def noise_suppression():
        from audio.noise_suppressor import NoiseSuppressor

        if not NoiseSuppressor(enabled=True).available:
            raise RuntimeError("RNNoise failed to load")
        return "RNNoise loaded"

    def keystore():
        import keyring

        backend = keyring.get_keyring()
        name = f"{type(backend).__module__}.{type(backend).__name__}"
        if "fail" in name:
            raise RuntimeError(f"no usable keyring backend ({name})")
        return name

    def ui_backend():
        gui = {"win32": "winforms", "darwin": "cocoa"}.get(sys.platform, "gtk")
        return importlib.import_module(f"webview.platforms.{gui}").__name__

    def ui_assets():
        path = get_resource_path("ui/static/index.html")
        if not path.is_file():
            raise FileNotFoundError(path)
        return str(path)

    checks = [ffmpeg, audio, noise_suppression, keystore, ui_backend, ui_assets]
    failed = 0
    for check in checks:
        try:
            print(f"ok    {check.__name__}: {check()}", flush=True)
        except Exception as e:
            failed += 1
            print(f"FAIL  {check.__name__}: {type(e).__name__}: {e}", flush=True)
    print(f"{len(checks) - failed}/{len(checks)} checks passed", flush=True)
    return 1 if failed else 0


def _setup_tray(app, window):
    """Set up system tray icon."""
    if sys.platform == "darwin":
        # pystray needs to own the main thread on macOS, which pywebview's Cocoa
        # loop already does. The Dock icon and app menu cover show/quit there.
        logging.getLogger(__name__).info("System tray disabled on macOS")
        return
    try:
        from ui.tray import SystemTray

        def on_show():
            window.show()
            window.restore()

        def on_quit():
            # Set flag so _on_closing() bypasses minimize-to-tray.
            # The flag is consumed (cleared) inside _on_closing() so it
            # does not persist if the user cancels a confirmation dialog.
            app._tray_quit_requested = True

            if app.needs_close_confirmation:
                # Show window so user can see the state before deciding
                window.show()
                window.restore()
            else:
                app.begin_shutdown()

            try:
                window.destroy()
            except Exception:
                pass

        def on_toggle_recording():
            if app.state == FiberyTranscriptApp.STATE_RECORDING:
                app.stop_recording()
            else:
                # Can not start from tray without device selection
                window.show()
                window.restore()

        tray = SystemTray(on_show, on_quit, on_toggle_recording)
        tray.create()
    except Exception as e:
        logging.getLogger(__name__).warning("System tray not available: %s", e)


if __name__ == "__main__":
    main()
