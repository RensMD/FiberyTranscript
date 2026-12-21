# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec file for Fibery Transcript.
Cross-platform: detects OS and adjusts config accordingly.

Usage:
    pyinstaller build/fibery_transcript.spec
"""

import sys
import os

block_cipher = None

# Paths
PROJECT_ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))

# Platform detection
IS_WINDOWS = sys.platform == 'win32'
IS_MACOS = sys.platform == 'darwin'
IS_LINUX = sys.platform.startswith('linux')


def _app_version():
    import re
    with open(os.path.join(PROJECT_ROOT, 'config', 'constants.py'), encoding='utf-8') as f:
        match = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)', f.read(), re.M)
    return match.group(1) if match else '0.0.0'


def _macos_icns():
    """Build the .app icon from icon.png (Pillow writes .icns on any OS)."""
    from PIL import Image
    icns_path = os.path.join(SPECPATH, 'output', 'icon.icns')
    os.makedirs(os.path.dirname(icns_path), exist_ok=True)
    Image.open(os.path.join(PROJECT_ROOT, 'ui', 'static', 'icon.png')).convert('RGBA').save(icns_path)
    return icns_path

# Hidden imports (platform-dependent)
hidden_imports = [
    # pywebview backends
    'webview',
    # Audio
    'sounddevice',
    'soundfile',
    '_sounddevice_data',
    'pyrnnoise',
    'static_ffmpeg',
    'pydub',
    'audioop',
    # Transcription
    'assemblyai',
    # AI
    'google.genai',
    'google.genai.types',
    'google.auth',
    # Key storage
    'keyring',
    'keyring.backends',
    # System tray
    'pystray',
    'PIL',
    'PIL.Image',
    # Misc
    'scipy.signal',
]

if IS_WINDOWS:
    hidden_imports += [
        'pyaudiowpatch',
        'clr_loader',
        'pythonnet',
        'webview.platforms.winforms',
    ]
elif IS_MACOS:
    hidden_imports += [
        'webview.platforms.cocoa',
        'objc',
        'keyring.backends.macOS',  # Keychain; API keys cannot be stored without it
    ]
else:
    hidden_imports += [
        'webview.platforms.gtk',
        'gi',
    ]

# Data files
binaries = []
datas = [
    (os.path.join(PROJECT_ROOT, 'ui', 'static'), os.path.join('ui', 'static')),
]

# Include static-ffmpeg binaries - REQUIRED for MP3/M4A support
try:
    import static_ffmpeg
    ffmpeg_path, ffprobe_path = static_ffmpeg.run.get_or_fetch_platform_executables_else_raise()
    ffmpeg_bin_dir = os.path.dirname(ffmpeg_path)
    platform_key = os.path.basename(ffmpeg_bin_dir)  # e.g., "win32", "darwin_arm64", "linux"
    ffmpeg_dest = os.path.join('static_ffmpeg', 'bin', platform_key)
    if IS_MACOS:
        # Collect as code, not data: data goes to Contents/Resources, where the
        # bundle signature only seals it as a resource. Apple Silicon refuses to
        # run executables that are not code-signed themselves.
        binaries = [(ffmpeg_path, ffmpeg_dest), (ffprobe_path, ffmpeg_dest)]
    else:
        datas.append((ffmpeg_bin_dir, ffmpeg_dest))
    print(f"Bundling ffmpeg binaries from: {ffmpeg_bin_dir}")
except Exception as e:
    raise RuntimeError(
        f"Cannot locate static-ffmpeg binaries: {e}\n"
        "Run 'python build/build.py' which ensures binaries are downloaded first."
    )

# Exclude config/secrets.py from the bundle — keys come from keyring/env
excludes = [
    'config.secrets',  # dev-only API keys; keystore.py imports it lazily, so analysis would bundle it
    'tkinter',
    'test',
    'tests',
]

a = Analysis(
    [os.path.join(PROJECT_ROOT, 'main.py')],
    pathex=[PROJECT_ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[os.path.join(SPECPATH, 'pyi_rth_sounddevice_arm64.py')],
    excludes=excludes,
    noarchive=False,
    cipher=block_cipher,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FiberyTranscript',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=not IS_MACOS,  # UPX-packed binaries break macOS code signing
    console=False,
    icon=os.path.join(PROJECT_ROOT, 'ui', 'static', 'icon.ico') if IS_WINDOWS else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=not IS_MACOS,  # UPX-packed binaries break macOS code signing
    upx_exclude=[],
    name='FiberyTranscript',
)

# macOS .app bundle
if IS_MACOS:
    APP_VERSION = _app_version()
    app = BUNDLE(
        coll,
        name='FiberyTranscript.app',
        icon=_macos_icns(),
        bundle_identifier='com.fiberytranscript.app',
        info_plist={
            'CFBundleName': 'Fibery Transcript',
            'CFBundleDisplayName': 'Fibery Transcript',
            'CFBundleShortVersionString': APP_VERSION,
            'CFBundleVersion': APP_VERSION,
            # Built on a macOS 15 runner (.github/workflows/macos.yml); the
            # pyrnnoise wheel installed there needs macOS 15 or later.
            'LSMinimumSystemVersion': '15.0',
            'NSHighResolutionCapable': True,
            'NSMicrophoneUsageDescription': 'Fibery Transcript needs microphone access to record meetings.',
        },
    )
