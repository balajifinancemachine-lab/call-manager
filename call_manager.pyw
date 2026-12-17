from __future__ import annotations

# ── CONSOLE WINDOW SUPPRESSION ────────────────────────────────────────────────
import sys as _sys

if _sys.platform == "win32":
    try:
        import ctypes as _ct
        _hwnd = _ct.windll.kernel32.GetConsoleWindow()
        if _hwnd:
            _ct.windll.user32.ShowWindow(_hwnd, 0)
    except (AttributeError, OSError):
        pass
del _sys
# ──────────────────────────────────────────────────────────────────────────────

"""
================================================================================
📱 ADB MULTI-DEVICE CALL MANAGER — Standalone PyQt6 Edition
================================================================================
A fully autonomous, multi-device Android telephony orchestration suite.
Operates 100% standalone anywhere on any Windows system with dynamic
dependency bootstrapping (PyQt6, Platform-Tools ADB, and Scrcpy).
================================================================================
"""

import ctypes
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

# ==============================================================================
# 1. AUTO-SETUP & DEPENDENCY BOOTSTRAPPER
# ==============================================================================
_REQUIRED = {
    "PyQt6": "PyQt6",
}

def _ensure_packages():
    missing_pkgs = []
    for mod, pkg in _REQUIRED.items():
        try:
            __import__(mod)
        except ImportError:
            if pkg not in missing_pkgs:
                missing_pkgs.append(pkg)

    if missing_pkgs:
        for pkg in missing_pkgs:
            for cmd in [
                [sys.executable, "-m", "pip", "install", "--quiet", pkg],
                [sys.executable, "-m", "pip", "install", "--quiet", "--user", pkg]
            ]:
                try:
                    subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    break
                except subprocess.SubprocessError:
                    continue

_ensure_packages()

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


# ==============================================================================
# 2. AUTO-ELEVATION (ADMINISTRATOR PRIVILEGES)
# ==============================================================================
def is_admin() -> bool:
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False

def require_admin():
    if sys.platform != "win32" or is_admin():
        return
    if "--no-elevation" in sys.argv or "--test-mode" in sys.argv or os.environ.get("SKIP_ELEVATION") == "1":
        return
    try:
        python_exe = Path(sys.executable)
        pythonw = python_exe.with_name("pythonw.exe")
        launcher = str(pythonw if pythonw.exists() else python_exe)
        params = " ".join([f'"{arg}"' for arg in sys.argv])
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", launcher, params, str(Path(__file__).resolve().parent), 1
        )
        if rc > 32:
            sys.exit(0)
    except (AttributeError, OSError):
        pass
    # If elevation failed or was declined, continue in standard mode rather than crashing

# ==============================================================================
# 3. DYNAMIC APPLICATION PATHS & ENGINE BOOTSTRAPPER
# ==============================================================================
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "call_manager_data"
PLATFORM_DIR = DATA_DIR / "platform-tools"
SCRCPY_DIR = DATA_DIR / "scrcpy"
CONFIG_DIR = DATA_DIR / "config"
LOG_DIR = DATA_DIR / "logs"

CONFIG_FILE = CONFIG_DIR / "config.json"
NUMBERS_FILE = BASE_DIR / "numbers.txt"
SAMPLE_NUMBERS_FILE = BASE_DIR / "sample_numbers.txt"
LOG_FILE = LOG_DIR / "manager.log"
LOG_MAX_BYTES = 10 * 1024 * 1024
MAX_DEVICES = 10
WIN_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

for folder in (DATA_DIR, PLATFORM_DIR, SCRCPY_DIR, CONFIG_DIR, LOG_DIR):
    folder.mkdir(parents=True, exist_ok=True)

PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
SCRCPY_URL = "https://github.com/Genymobile/scrcpy/releases/download/v2.4/scrcpy-win64-v2.4.zip"

def setup_binaries() -> tuple[str, str]:
    adb_exe = PLATFORM_DIR / "adb.exe"
    scrcpy_exe = SCRCPY_DIR / "scrcpy.exe"

    socket.setdefaulttimeout(120)

    # Download ADB if not found
    if not adb_exe.exists():
        try:
            zip_path = DATA_DIR / "platform-tools.zip"
            urllib.request.urlretrieve(PLATFORM_TOOLS_URL, zip_path)
            with zipfile.ZipFile(zip_path, "r") as archive:
                archive.extractall(DATA_DIR)
            zip_path.unlink(missing_ok=True)
        except (urllib.error.URLError, zipfile.BadZipFile, OSError):
            pass

    # Download Scrcpy if not found
    if not scrcpy_exe.exists():
        try:
            zip_path = DATA_DIR / "scrcpy.zip"
            urllib.request.urlretrieve(SCRCPY_URL, zip_path)
            with zipfile.ZipFile(zip_path, "r") as archive:
                for member in archive.namelist():
                    fname = os.path.basename(member)
                    if not fname:
                        continue
                    with archive.open(member) as source, (SCRCPY_DIR / fname).open("wb") as target:
                        shutil.copyfileobj(source, target)
            zip_path.unlink(missing_ok=True)
        except (urllib.error.URLError, zipfile.BadZipFile, OSError):
            pass

    final_adb = str(adb_exe) if adb_exe.exists() else "adb"
    final_scrcpy = str(scrcpy_exe) if scrcpy_exe.exists() else "scrcpy"
    return final_adb, final_scrcpy

ADB_PATH, SCRCPY_PATH = setup_binaries()

# ==============================================================================
# 4. THREAD-SAFE LOGGING & CONFIGURATION
# ==============================================================================
_log_lock = threading.Lock()
_config_lock = threading.Lock()
_log_listeners = []

def register_log_listener(fn):
    if fn not in _log_listeners:
        _log_listeners.append(fn)

def unregister_log_listener(fn):
    if fn in _log_listeners:
        _log_listeners.remove(fn)

def write_log(message: str):
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}"
    with _log_lock:
        try:
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    for fn in _log_listeners.copy():
        try:
            fn(line)
        except Exception:  # noqa: BLE001, S110
            pass

DEFAULT_CONFIG = {
    "delay": 10,
    "volume": 70,
    "keep_awake": True,
    "auto_reconnect": True,
    "number_mode": "Rotating",
    "call_duration": 6,
    "numbers_file": "numbers.txt" if NUMBERS_FILE.exists() else "sample_numbers.txt",
    "round_robin_index": 0,
    "speaker_on": True,
    "sim_slot": None,
    "auto_start": True,
    "auto_wifi_reconnect": True,
    "max_devices": MAX_DEVICES,
    "last_wifi_target": "",
}

def load_config() -> dict:
    with _config_lock:
        if not CONFIG_FILE.exists():
            return {"global": DEFAULT_CONFIG.copy(), "wifi_devices": {}}
        try:
            with CONFIG_FILE.open("r", encoding="utf-8") as f:
                cfg = json.load(f)
            if not isinstance(cfg, dict):
                cfg = {}
        except (json.JSONDecodeError, OSError):
            cfg = {}
        cfg.setdefault("global", {})
        for k, v in DEFAULT_CONFIG.items():
            cfg["global"].setdefault(k, v)
        cfg.setdefault("wifi_devices", {})
        return cfg

def save_config(cfg: dict):
    with _config_lock:
        try:
            with CONFIG_FILE.open("w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=4)
        except (TypeError, OSError) as e:
            write_log(f"Config save error: {e}")

def global_config() -> dict:
    return load_config().get("global", DEFAULT_CONFIG.copy())

# ==============================================================================
# 5. CORE ADB & TELEPHONY ENGINE
# ==============================================================================
_ADB_LOCK = threading.RLock()

def adb(arguments: list[str], serial: str | None = None, timeout: int = 15) -> tuple[int, str, str]:
    command = [ADB_PATH]
    if serial:
        command.extend(["-s", serial])
    command.extend(arguments)
    env = os.environ.copy()
    env.setdefault("ADB_MDNS_AUTO_CONNECT", "1")
    try:
        with _ADB_LOCK:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=WIN_CREATION_FLAGS,
                env=env,
                check=False,
            )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", "ADB command timed out."
    except (subprocess.SubprocessError, OSError) as exc:
        return -1, "", str(exc)

def adb_start_server():
    code, out, err = adb(["start-server"], timeout=15)
    if code == 0:
        write_log("ADB server initialized successfully.")
    else:
        write_log(f"ADB server warning: {out or err}")

def adb_server_restart():
    adb(["kill-server"], timeout=10)
    time.sleep(1)
    return adb_start_server()

@dataclass
class DeviceInfo:
    serial: str
    state: str = ""
    model: str = ""
    connection: str = ""
    device: str = ""
    battery: str = ""

def normalize_address(address: str, default_port: int | None = 5555) -> str:
    address = address.strip()
    if not address:
        return address
    if ":" not in address and default_port:
        address = f"{address}:{default_port}"
    return address

def get_wlan_ip(serial: str) -> str | None:
    valid_prefixes = ("192.168.", "10.", "172.")
    code, out, _ = adb(["shell", "ip", "route"], serial=serial, timeout=5)
    if code == 0:
        for line in out.splitlines():
            if "wlan0" in line and "src" in line:
                parts = line.split()
                try:
                    ip = parts[parts.index("src") + 1]
                    if ip.startswith(valid_prefixes):
                        return ip
                except (ValueError, IndexError):
                    pass
    code, out, _ = adb(["shell", "ip", "addr", "show", "wlan0"], serial=serial, timeout=5)
    if code == 0:
        m = re.search(r'inet\s+(192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)', out)
        if m:
            return m.group(1)
    code, out, _ = adb(["shell", "getprop", "dhcp.wlan0.ipaddress"], serial=serial, timeout=5)
    if code == 0 and out.strip().startswith(valid_prefixes):
        return out.strip()
    return None

def list_adb_devices() -> list[DeviceInfo]:
    code, out, _ = adb(["devices", "-l"], timeout=10)
    if code != 0:
        return []
    devices = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if state not in ("device", "offline", "unauthorized"):
            continue
        model, dev_name = "", ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1].replace("_", " ")
            elif token.startswith("device:"):
                dev_name = token.split(":", 1)[1]
        conn = "Wi-Fi" if ":" in serial else "USB"
        info = DeviceInfo(serial=serial, state=state, model=model or "Android", connection=conn, device=dev_name)
        if state == "device":
            b_code, b_out, _ = adb(["shell", "dumpsys battery | grep level"], serial=serial, timeout=2)
            if b_code == 0 and ":" in b_out:
                info.battery = b_out.split(":")[1].strip() + "%"
        devices.append(info)
    return devices

def make_phone_call(serial: str, phone_number: str, speaker_on: bool = True, sim_slot: int | None = None):
    safe_number = phone_number.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if sim_slot is not None and sim_slot in (0, 1):
        try:
            adb(["shell", "cmd", "phone", "set-preferred-sim-for-call", str(sim_slot)], serial=serial, timeout=5)
        except Exception:  # noqa: BLE001, S110
            pass
    adb(["shell", "am", "start", "-a", "android.intent.action.CALL", "-d", f"tel:{safe_number}"], serial=serial, timeout=10)
    time.sleep(2)
    if speaker_on:
        adb(["shell", "cmd", "telecom", "set-speaker", "true"], serial=serial, timeout=5)
        adb(["shell", "input", "keyevent", "KEYCODE_VOLUME_UP"], serial=serial, timeout=3)
    else:
        adb(["shell", "cmd", "telecom", "set-speaker", "false"], serial=serial, timeout=5)

def end_phone_call(serial: str):
    try:
        adb(["shell", "input", "keyevent", "KEYCODE_ENDCALL"], serial=serial, timeout=5)
    except Exception:  # noqa: BLE001, S110
        pass

def keep_awake(serial: str, enabled: bool):
    adb(["shell", "svc", "power", "stayon", "true" if enabled else "false"], serial=serial, timeout=5)

def set_volume(serial: str, percentage: int):
    lvl = round(15 * max(0, min(100, int(percentage))) / 100)
    adb(["shell", "cmd", "media_session", "volume", "--stream", "3", "--set", str(lvl)], serial=serial, timeout=5)

def normalize_phone_number(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    plus = value.startswith("+")
    digits = re.sub(r"\D", "", value)
    if len(digits) < 7:
        return ""
    return ("+" if plus else "") + digits

# ==============================================================================
# 6. THREAD-SAFE NUMBER DISPATCHER & WORKER
# ==============================================================================
class NumberDispatcher:
    def __init__(self):
        self.lock = threading.RLock()
        self.active: set[str] = set()
        self._owners: dict[str, str] = {}
        self.last_index = 0

    def numbers(self, cfg: dict) -> list[str]:
        nf = cfg.get("numbers_file")
        p = None
        if nf:
            p_cand = Path(nf)
            if not p_cand.is_absolute():
                p_cand = BASE_DIR / nf
            if p_cand.exists():
                p = p_cand
        if p is None:
            if NUMBERS_FILE.exists():
                p = NUMBERS_FILE
            else:
                sample_p = BASE_DIR / "sample_numbers.txt"
                if sample_p.exists():
                    p = sample_p
                else:
                    return []
        try:
            raw = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        seen = set()
        res = []
        for line in raw:
            n = normalize_phone_number(line)
            if n and n not in seen:
                seen.add(n)
                res.append(n)
        return res

    def reserve(self, serial: str, cfg: dict) -> str | None:
        with self.lock:
            if serial in self._owners:
                return self._owners[serial]
            nums = self.numbers(cfg)
            if not nums:
                return None
            avail = [n for n in nums if n not in self.active]
            if not avail:
                return None
            mode = cfg.get("number_mode", "Rotating")
            num = None
            if mode == "Random":
                num = random.choice(avail)
            else:
                for off in range(len(nums)):
                    idx = (self.last_index + off) % len(nums)
                    candidate = nums[idx]
                    if candidate in avail:
                        num = candidate
                        self.last_index = (idx + 1) % len(nums)
                        break
            if not num:
                return None
            self.active.add(num)
            self._owners[serial] = num
            return num

    def release(self, number: str):
        with self.lock:
            self.active.discard(number)
            for s, owned in list(self._owners.items()):
                if owned == number:
                    del self._owners[s]

    def active_count(self) -> int:
        with self.lock:
            return len(self.active)

    def active_for_device(self, serial: str) -> str | None:
        with self.lock:
            return self._owners.get(serial)

DISPATCHER = NumberDispatcher()

class DeviceWorker:
    def __init__(self, serial: str, update_cb=None):
        self.serial = serial
        self.update_cb = update_cb
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.call_active = False

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.call_active:
            end_phone_call(self.serial)

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def _notify(self, status: str, log_msg: str = ""):
        if self.update_cb:
            self.update_cb(self.serial, status, log_msg)

    def run(self):
        self._notify("STARTING", "Worker initialized.")
        reserved = None
        try:
            while not self.stop_event.is_set():
                cfg = global_config()
                if cfg.get("keep_awake", True):
                    keep_awake(self.serial, True)
                set_volume(self.serial, cfg.get("volume", 70))

                reserved = DISPATCHER.reserve(self.serial, cfg)
                if not reserved:
                    nums = DISPATCHER.numbers(cfg)
                    if not nums:
                        self._notify("NO NUMBERS", "Shared numbers pool is empty.")
                    else:
                        self._notify("QUEUE WAIT", "All numbers currently in use; waiting.")
                    if self.stop_event.wait(2):
                        break
                    continue

                num = reserved
                self._notify("CALLING", f"Calling {num} (Active calls: {DISPATCHER.active_count()})")
                self.call_active = True
                make_phone_call(self.serial, num, cfg.get("speaker_on", True), cfg.get("sim_slot"))

                dur = max(1, int(cfg.get("call_duration", 6)))
                if self.stop_event.wait(dur):
                    break

                end_phone_call(self.serial)
                self.call_active = False
                self._notify("READY", f"Finished call to {num}")
                DISPATCHER.release(num)
                reserved = None

                delay = max(0, int(cfg.get("delay", 10)))
                if delay > 0:
                    self._notify("WAITING", f"Waiting delay {delay}s...")
                    if self.stop_event.wait(delay):
                        break
        except Exception as e:  # noqa: BLE001
            self._notify("ERROR", f"Worker fault: {e}")
        finally:
            if self.call_active:
                end_phone_call(self.serial)
                self.call_active = False
            if reserved:
                DISPATCHER.release(reserved)
            self._notify("STOPPED", "Worker stopped.")

def _adb_connected_serials() -> set[str]:
    code, out, _ = adb(["devices"], timeout=5)
    if code != 0:
        return set()
    connected = set()
    for line in out.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            connected.add(parts[0])
    return connected

def reconnect_saved_wifi_devices():
    """Reconnect only genuinely disconnected saved Wi-Fi endpoints without log spam."""
    c = load_config()
    if not c.get("global", {}).get("auto_wifi_reconnect", True):
        return
    saved = c.get("wifi_devices", {})
    if not saved:
        return
    connected = _adb_connected_serials()
    for addr, info in list(saved.items()):
        if not isinstance(info, dict):
            continue
        if not info.get("auto_connect", True):
            continue
        target = normalize_address(addr)
        if not target or target in connected:
            continue

        _code, _out, _err = adb(["connect", target], timeout=10)
        time.sleep(1)
        if target in _adb_connected_serials():
            write_log(f"WIFI: Auto-reconnected {target}.")
            c = load_config()
            if target in c.get("wifi_devices", {}):
                c["wifi_devices"][target]["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
                save_config(c)

# ==============================================================================
# 7. PYQT6 DARK THEME, BACKGROUND THREADS & DIALOGS
# ==============================================================================
DARK_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #0f141e;
    color: #f8fafc;
    font-family: "Segoe UI", sans-serif;
    font-size: 10pt;
}
QWidget {
    color: #f8fafc;
    font-family: "Segoe UI", sans-serif;
}
QFrame#Sidebar {
    background-color: #12161f;
    border-right: 1px solid #1e293b;
}
QFrame#Card {
    background-color: #1a202c;
    border: 1px solid #263042;
    border-radius: 10px;
}
QFrame#Divider {
    background-color: #2d3748;
    max-height: 1px;
    min-height: 1px;
}
QLabel#Muted {
    color: #94a3b8;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #111827;
    color: #f8fafc;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 6px 10px;
    min-height: 20px;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #3b82f6;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #1e293b;
    color: #f8fafc;
    selection-background-color: #2563eb;
    border: 1px solid #334155;
}
QPushButton {
    background-color: #2563eb;
    color: #ffffff;
    border: none;
    border-radius: 6px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1d4ed8;
}
QPushButton:pressed {
    background-color: #1e40af;
}
QPushButton:disabled {
    background-color: #334155;
    color: #64748b;
}
QPushButton[variant="success"] {
    background-color: #10b981;
}
QPushButton[variant="success"]:hover {
    background-color: #059669;
}
QPushButton[variant="danger"] {
    background-color: #ef4444;
}
QPushButton[variant="danger"]:hover {
    background-color: #dc2626;
}
QPushButton[variant="indigo"] {
    background-color: #6366f1;
}
QPushButton[variant="indigo"]:hover {
    background-color: #4f46e5;
}
QPushButton[variant="violet"] {
    background-color: #8b5cf6;
}
QPushButton[variant="violet"]:hover {
    background-color: #7c3aed;
}
QPushButton[variant="sky"] {
    background-color: #0284c7;
}
QPushButton[variant="sky"]:hover {
    background-color: #0369a1;
}
QPushButton[variant="neutral"] {
    background-color: #4b5563;
}
QPushButton[variant="neutral"]:hover {
    background-color: #374151;
}
QTableWidget {
    background-color: #171a21;
    alternate-background-color: #1b2029;
    color: #f8fafc;
    gridline-color: #232a36;
    border: 1px solid #263042;
    border-radius: 6px;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
    outline: 0;
}
QTableWidget::item {
    padding: 6px 8px;
}
QHeaderView::section {
    background-color: #222733;
    color: #cbd5e1;
    border: none;
    border-bottom: 1px solid #334155;
    padding: 8px;
    font-weight: 700;
}
QTabWidget::pane {
    background-color: #1a202c;
    border: 1px solid #263042;
    border-radius: 10px;
    top: -1px;
}
QTabBar::tab {
    background-color: #141923;
    color: #94a3b8;
    border: 1px solid #263042;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 8px 18px;
    margin-right: 4px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1a202c;
    color: #f8fafc;
    border-bottom: 2px solid #3b82f6;
}
QTabBar::tab:hover:!selected {
    background-color: #1e2533;
    color: #e2e8f0;
}
QPlainTextEdit {
    background-color: #0d1117;
    color: #e2e8f0;
    border: 1px solid #263042;
    border-radius: 6px;
    padding: 8px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 10pt;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #334155;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #3b82f6;
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
}
QSlider::sub-page:horizontal {
    background: #3b82f6;
    border-radius: 3px;
}
QCheckBox {
    spacing: 8px;
    color: #e2e8f0;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1px solid #475569;
    background-color: #111827;
}
QCheckBox::indicator:checked {
    background-color: #10b981;
    border-color: #10b981;
}
QScrollBar:vertical {
    background: #12161f;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #334155;
    min-height: 24px;
    border-radius: 5px;
}
QScrollBar::handle:vertical:hover {
    background: #475569;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""


def apply_dark_theme(app: QApplication):
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#0f141e"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#f8fafc"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#171a21"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#1b2029"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1e293b"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#f8fafc"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#f8fafc"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#1e293b"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f8fafc"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    app.setStyleSheet(DARK_STYLESHEET)


class LogBridge(QObject):
    log_received = pyqtSignal(str)


class DevicePollerThread(QThread):
    devices_polled = pyqtSignal(list)

    def __init__(self, interval_ms: int = 3000, start_server: bool = True, parent: QObject | None = None):
        super().__init__(parent)
        self.interval_ms = interval_ms
        self.start_server = start_server
        self._stop_flag = threading.Event()

    def run(self):
        if self.start_server and not self._stop_flag.is_set():
            try:
                adb_start_server()
            except Exception:  # noqa: BLE001, S110
                pass
        while not self._stop_flag.is_set():
            try:
                devs = list_adb_devices()
                if not self._stop_flag.is_set():
                    self.devices_polled.emit(devs)
            except Exception:  # noqa: BLE001, S110
                pass
            if self._stop_flag.wait(self.interval_ms / 1000.0):
                break

    def stop(self):
        self._stop_flag.set()


class WifiReconnectorThread(QThread):
    def __init__(self, initial_delay_s: float = 5.0, interval_s: float = 10.0, parent: QObject | None = None):
        super().__init__(parent)
        self.initial_delay_s = initial_delay_s
        self.interval_s = interval_s
        self._stop_flag = threading.Event()

    def run(self):
        if self._stop_flag.wait(self.initial_delay_s):
            return
        while not self._stop_flag.is_set():
            try:
                reconnect_saved_wifi_devices()
            except Exception:  # noqa: BLE001, S110
                pass
            if self._stop_flag.wait(self.interval_s):
                break

    def stop(self):
        self._stop_flag.set()


class AdbTaskThread(QThread):
    result_ready = pyqtSignal(object)

    def __init__(self, fn, parent: QObject | None = None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            res = self._fn()
            self.result_ready.emit(res)
        except Exception as exc:  # noqa: BLE001
            write_log(f"Background task error: {exc}")
            self.result_ready.emit(None)


class SavedDevicesDialog(QDialog):
    def __init__(self, parent=None, on_connect_cb=None):
        super().__init__(parent)
        self.setWindowTitle("📱 Saved Wi-Fi Endpoints")
        self.resize(580, 420)
        self.setMinimumSize(450, 300)
        self.on_connect_cb = on_connect_cb

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        header = QLabel("Saved Wi-Fi ADB Endpoints")
        header.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        layout.addWidget(header)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(8, 8, 8, 8)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Endpoint", "Auto-Connect", "Last Seen"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        card_layout.addWidget(self.table)
        layout.addWidget(card, 1)

        btn_bar = QHBoxLayout()
        btn_bar.setSpacing(8)

        btn_conn = QPushButton("⚡ Connect")
        btn_conn.setProperty("variant", "success")
        btn_conn.clicked.connect(self._connect_selected)
        btn_bar.addWidget(btn_conn)

        btn_edit = QPushButton("✏️ Edit Name")
        btn_edit.clicked.connect(self._edit_selected)
        btn_bar.addWidget(btn_edit)

        btn_del = QPushButton("🗑️ Delete")
        btn_del.setProperty("variant", "danger")
        btn_del.clicked.connect(self._delete_selected)
        btn_bar.addWidget(btn_del)

        btn_bar.addStretch(1)

        btn_close = QPushButton("Close")
        btn_close.setProperty("variant", "neutral")
        btn_close.clicked.connect(self.reject)
        btn_bar.addWidget(btn_close)

        layout.addLayout(btn_bar)
        self._load_devices()

    def _load_devices(self):
        self.table.setRowCount(0)
        devices = load_config().get("wifi_devices", {})
        for addr, dev in devices.items():
            if not isinstance(dev, dict):
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            name = dev.get("name", addr)
            auto = "Yes" if dev.get("auto_connect", True) else "No"
            seen = dev.get("last_seen", "—")
            for col, text in enumerate((name, addr, auto, seen)):
                item = QTableWidgetItem(str(text))
                item.setData(Qt.ItemDataRole.UserRole, addr)
                if col >= 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, col, item)

    def _selected_addr(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 1)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _connect_selected(self):
        addr = self._selected_addr()
        if not addr:
            QMessageBox.information(self, "Saved Devices", "Select a device endpoint first.")
            return
        if self.on_connect_cb:
            self.on_connect_cb(addr)
        self.accept()

    def _edit_selected(self):
        addr = self._selected_addr()
        if not addr:
            QMessageBox.information(self, "Saved Devices", "Select a device to rename.")
            return
        c = load_config()
        cur_name = c.get("wifi_devices", {}).get(addr, {}).get("name", addr)
        new_name, ok = QInputDialog.getText(
            self, "Edit Name", f"Enter friendly name for {addr}:", text=cur_name
        )
        if ok and new_name.strip():
            c.setdefault("wifi_devices", {}).setdefault(addr, {})["name"] = new_name.strip()
            save_config(c)
            self._load_devices()

    def _delete_selected(self):
        addr = self._selected_addr()
        if not addr:
            QMessageBox.information(self, "Saved Devices", "Select a device to delete.")
            return
        reply = QMessageBox.question(
            self, "Confirm Delete", f"Remove saved endpoint {addr}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            c = load_config()
            if "wifi_devices" in c and addr in c["wifi_devices"]:
                del c["wifi_devices"][addr]
                save_config(c)
                self._load_devices()


# ==============================================================================
# 8. MAIN PYQT6 APPLICATION WINDOW
# ==============================================================================
class CallManagerApp(QMainWindow):
    worker_updated = pyqtSignal(str, str, str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("📱 ADB Multi Device Telephony Manager")
        self.resize(1420, 860)
        self.setMinimumSize(1100, 720)

        self.workers: dict[str, DeviceWorker] = {}
        self.devices: dict[str, DeviceInfo] = {}
        self.selected_serial: str | None = None
        self.manual_stops: set[str] = set()
        self._active_tasks: list[AdbTaskThread] = []

        self._log_bridge = LogBridge(self)
        self._log_bridge.log_received.connect(self._append_log)
        self.worker_updated.connect(self._handle_worker_update)

        self._build_ui()
        register_log_listener(self._on_log)

        self._poller = DevicePollerThread(interval_ms=3000, start_server=True, parent=self)
        self._poller.devices_polled.connect(self._update_devices)
        self._poller.start()

        self._wifi_reconnector = WifiReconnectorThread(initial_delay_s=5.0, interval_s=10.0, parent=self)
        self._wifi_reconnector.start()

        self._update_number_pool_info()
        write_log("Call Manager Pro initialized successfully.")

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ----------------- SIDEBAR -----------------
        self.sidebar = QFrame()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(280)
        sb_layout = QVBoxLayout(self.sidebar)
        sb_layout.setContentsMargins(18, 20, 18, 16)
        sb_layout.setSpacing(8)

        title_lbl = QLabel("⚡ CALL MANAGER")
        title_lbl.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        sb_layout.addWidget(title_lbl)

        sub_lbl = QLabel("Autonomous ADB Telephony Suite")
        sub_lbl.setObjectName("Muted")
        sub_lbl.setFont(QFont("Segoe UI", 9))
        sb_layout.addWidget(sub_lbl)
        sb_layout.addSpacing(8)

        self.btn_start_all = QPushButton("▶ Start All Devices")
        self.btn_start_all.setProperty("variant", "success")
        self.btn_start_all.setMinimumHeight(36)
        self.btn_start_all.clicked.connect(self.start_all)
        sb_layout.addWidget(self.btn_start_all)

        self.btn_stop_all = QPushButton("■ Stop All Devices")
        self.btn_stop_all.setProperty("variant", "danger")
        self.btn_stop_all.setMinimumHeight(36)
        self.btn_stop_all.clicked.connect(self.stop_all)
        sb_layout.addWidget(self.btn_stop_all)

        self.btn_restart_adb = QPushButton("🔄 Restart ADB Daemon")
        self.btn_restart_adb.setMinimumHeight(32)
        self.btn_restart_adb.clicked.connect(self.restart_adb)
        sb_layout.addWidget(self.btn_restart_adb)

        sep1 = QFrame()
        sep1.setObjectName("Divider")
        sb_layout.addSpacing(6)
        sb_layout.addWidget(sep1)
        sb_layout.addSpacing(6)

        lbl_wifi = QLabel("Wi-Fi ADB Connection")
        lbl_wifi.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        sb_layout.addWidget(lbl_wifi)

        self.wifi_entry = QLineEdit()
        self.wifi_entry.setPlaceholderText("192.168.0.x:5555")
        saved_target = global_config().get("last_wifi_target", "")
        if saved_target:
            self.wifi_entry.setText(saved_target)
        sb_layout.addWidget(self.wifi_entry)

        wf_btns = QHBoxLayout()
        wf_btns.setSpacing(8)
        btn_conn = QPushButton("Connect")
        btn_conn.setMinimumHeight(30)
        btn_conn.clicked.connect(lambda: self.connect_wifi())
        wf_btns.addWidget(btn_conn)

        btn_disc = QPushButton("Disconnect")
        btn_disc.setProperty("variant", "neutral")
        btn_disc.setMinimumHeight(30)
        btn_disc.clicked.connect(self.disconnect_wifi)
        wf_btns.addWidget(btn_disc)
        sb_layout.addLayout(wf_btns)

        btn_pair = QPushButton("📶 Pair Code Dialog...")
        btn_pair.setProperty("variant", "indigo")
        btn_pair.setMinimumHeight(30)
        btn_pair.clicked.connect(self.pair_dialog)
        sb_layout.addWidget(btn_pair)

        btn_saved = QPushButton("📱 Saved Devices...")
        btn_saved.setProperty("variant", "sky")
        btn_saved.setMinimumHeight(30)
        btn_saved.clicked.connect(self.open_saved_devices)
        sb_layout.addWidget(btn_saved)

        sep2 = QFrame()
        sep2.setObjectName("Divider")
        sb_layout.addSpacing(6)
        sb_layout.addWidget(sep2)
        sb_layout.addSpacing(6)

        lbl_pool = QLabel("Shared Number Pool")
        lbl_pool.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        sb_layout.addWidget(lbl_pool)

        self.lbl_pool_count = QLabel("0 Numbers Loaded")
        self.lbl_pool_count.setStyleSheet("color: #10b981; font-weight: 600;")
        sb_layout.addWidget(self.lbl_pool_count)

        btn_import = QPushButton("📂 Import TXT / CSV...")
        btn_import.setProperty("variant", "violet")
        btn_import.setMinimumHeight(30)
        btn_import.clicked.connect(self.import_numbers)
        sb_layout.addWidget(btn_import)

        sb_layout.addStretch(1)

        self.status_badge = QLabel("● ADB DAEMON ACTIVE")
        self.status_badge.setStyleSheet("color: #10b981; font-size: 9pt; font-weight: 700;")
        sb_layout.addWidget(self.status_badge)

        root_layout.addWidget(self.sidebar)

        # ----------------- MAIN WORKSPACE -----------------
        main_widget = QWidget()
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(10)

        # Header Info Banner
        top_bar = QFrame()
        top_bar.setObjectName("Card")
        top_bar.setFixedHeight(48)
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(16, 0, 16, 0)

        self.dev_count_label = QLabel("Connected Devices: 0")
        self.dev_count_label.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        top_layout.addWidget(self.dev_count_label)

        top_layout.addStretch(1)

        self.active_calls_label = QLabel("Active Telephony Calls: 0")
        self.active_calls_label.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self.active_calls_label.setStyleSheet("color: #38bdf8;")
        top_layout.addWidget(self.active_calls_label)

        main_layout.addWidget(top_bar)

        # Device Table
        table_card = QFrame()
        table_card.setObjectName("Card")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(10, 10, 10, 10)

        cols = ["Serial / IP", "Connection", "Model", "Battery", "Status", "Active Target", "Duration", "Volume"]
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        hdr = self.table.horizontalHeader()
        for idx in range(len(cols)):
            mode = QHeaderView.ResizeMode.Stretch if idx in (0, 2, 5) else QHeaderView.ResizeMode.ResizeToContents
            hdr.setSectionResizeMode(idx, mode)
        self.table.itemSelectionChanged.connect(self._on_table_select)

        table_layout.addWidget(self.table)
        main_layout.addWidget(table_card, 3)

        # Action Toolbar for Selected Device
        sel_bar = QFrame()
        sel_bar.setObjectName("Card")
        sel_bar.setFixedHeight(48)
        sel_layout = QHBoxLayout(sel_bar)
        sel_layout.setContentsMargins(14, 6, 14, 6)
        sel_layout.setSpacing(6)

        self.lbl_selected_dev = QLabel("Selected: None")
        self.lbl_selected_dev.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        sel_layout.addWidget(self.lbl_selected_dev)
        sel_layout.addSpacing(8)

        self.btn_dev_start = QPushButton("▶ Start")
        self.btn_dev_start.setProperty("variant", "success")
        self.btn_dev_start.clicked.connect(self.start_selected_device)
        sel_layout.addWidget(self.btn_dev_start)

        self.btn_dev_stop = QPushButton("■ Stop")
        self.btn_dev_stop.setProperty("variant", "danger")
        self.btn_dev_stop.clicked.connect(self.stop_selected_device)
        sel_layout.addWidget(self.btn_dev_stop)

        self.btn_dev_mirror = QPushButton("🖥 Screen Mirror")
        self.btn_dev_mirror.setProperty("variant", "indigo")
        self.btn_dev_mirror.clicked.connect(self.mirror_selected_device)
        sel_layout.addWidget(self.btn_dev_mirror)

        self.btn_dev_shell = QPushButton("💻 ADB Shell")
        self.btn_dev_shell.setProperty("variant", "neutral")
        self.btn_dev_shell.clicked.connect(self.shell_dialog)
        sel_layout.addWidget(self.btn_dev_shell)

        self.btn_dev_tcpip = QPushButton("🔌 Convert to Wi-Fi")
        self.btn_dev_tcpip.setProperty("variant", "violet")
        self.btn_dev_tcpip.clicked.connect(self.convert_usb_to_wifi)
        sel_layout.addWidget(self.btn_dev_tcpip)

        self.btn_dev_test = QPushButton("📞 Test Call")
        self.btn_dev_test.setProperty("variant", "sky")
        self.btn_dev_test.clicked.connect(self.test_call_selected)
        sel_layout.addWidget(self.btn_dev_test)

        sel_layout.addStretch(1)
        main_layout.addWidget(sel_bar)

        # Tabs: Global Settings & Live System Console
        self.tabs = QTabWidget()
        tab_cfg = QWidget()
        tab_log = QWidget()
        self.tabs.addTab(tab_cfg, "⚙️ Global Settings")
        self.tabs.addTab(tab_log, "📜 Live System Console")

        # Global Settings Layout
        cfg = global_config()
        cfg_layout = QGridLayout(tab_cfg)
        cfg_layout.setContentsMargins(16, 16, 16, 16)
        cfg_layout.setHorizontalSpacing(16)
        cfg_layout.setVerticalSpacing(12)
        cfg_layout.setColumnStretch(1, 1)
        cfg_layout.setColumnStretch(3, 1)

        cfg_layout.addWidget(QLabel("Call Duration (seconds):"), 0, 0)
        self.spin_dur = QSpinBox()
        self.spin_dur.setRange(1, 3600)
        self.spin_dur.setValue(int(cfg.get("call_duration", 6)))
        cfg_layout.addWidget(self.spin_dur, 0, 1)

        cfg_layout.addWidget(QLabel("Delay Between Calls (seconds):"), 0, 2)
        self.spin_delay = QSpinBox()
        self.spin_delay.setRange(0, 3600)
        self.spin_delay.setValue(int(cfg.get("delay", 10)))
        cfg_layout.addWidget(self.spin_delay, 0, 3)

        cfg_layout.addWidget(QLabel("Number Dispatch Mode:"), 1, 0)
        self.mode_menu = QComboBox()
        self.mode_menu.addItems(["Rotating", "Random", "Dedicated"])
        self.mode_menu.setCurrentText(cfg.get("number_mode", "Rotating"))
        cfg_layout.addWidget(self.mode_menu, 1, 1)

        cfg_layout.addWidget(QLabel("Volume Level (%):"), 1, 2)
        vol_wrap = QHBoxLayout()
        self.slider_vol = QSlider(Qt.Orientation.Horizontal)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setValue(int(cfg.get("volume", 70)))
        self.lbl_vol_val = QLabel(f"{self.slider_vol.value()}%")
        self.lbl_vol_val.setFixedWidth(40)
        self.slider_vol.valueChanged.connect(lambda v: self.lbl_vol_val.setText(f"{v}%"))
        vol_wrap.addWidget(self.slider_vol, 1)
        vol_wrap.addWidget(self.lbl_vol_val)
        cfg_layout.addLayout(vol_wrap, 1, 3)

        cfg_layout.addWidget(QLabel("SIM Slot Preference:"), 2, 0)
        self.sim_menu = QComboBox()
        self.sim_menu.addItems(["Auto", "SIM 1", "SIM 2"])
        sim_val = "Auto"
        if cfg.get("sim_slot") == 0:
            sim_val = "SIM 1"
        elif cfg.get("sim_slot") == 1:
            sim_val = "SIM 2"
        self.sim_menu.setCurrentText(sim_val)
        cfg_layout.addWidget(self.sim_menu, 2, 1)

        self.chk_speaker = QCheckBox("Enable Speakerphone Automatically")
        self.chk_speaker.setChecked(bool(cfg.get("speaker_on", True)))
        cfg_layout.addWidget(self.chk_speaker, 2, 2, 1, 2)

        self.chk_awake = QCheckBox("Keep Device Screen Awake (Stay On)")
        self.chk_awake.setChecked(bool(cfg.get("keep_awake", True)))
        cfg_layout.addWidget(self.chk_awake, 3, 0, 1, 2)

        btn_save_cfg = QPushButton("💾 Save Configuration")
        btn_save_cfg.setProperty("variant", "success")
        btn_save_cfg.clicked.connect(self.save_settings)
        cfg_layout.addWidget(btn_save_cfg, 4, 3, Qt.AlignmentFlag.AlignRight)
        cfg_layout.setRowStretch(5, 1)

        # Live Log Console Layout
        log_layout = QVBoxLayout(tab_log)
        log_layout.setContentsMargins(12, 10, 12, 12)
        log_layout.setSpacing(8)

        log_bar = QHBoxLayout()
        lbl_stream = QLabel("Console Stream")
        lbl_stream.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        log_bar.addWidget(lbl_stream)
        log_bar.addStretch(1)

        btn_clear_log = QPushButton("🧹 Clear Log")
        btn_clear_log.setProperty("variant", "neutral")
        btn_clear_log.clicked.connect(self.clear_log)
        log_bar.addWidget(btn_clear_log)

        btn_save_log = QPushButton("💾 Save Log As...")
        btn_save_log.clicked.connect(self.save_log_as)
        log_bar.addWidget(btn_save_log)

        log_layout.addLayout(log_bar)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(5000)
        log_layout.addWidget(self.log_box, 1)

        main_layout.addWidget(self.tabs, 2)
        root_layout.addWidget(main_widget, 1)

    # ----------------- UI / THREAD HELPERS -----------------
    def _run_bg_task(self, fn, on_done=None):
        task = AdbTaskThread(fn, parent=self)
        self._active_tasks.append(task)

        def _cleanup(res):
            if task in self._active_tasks:
                self._active_tasks.remove(task)
            if on_done:
                on_done(res)

        task.result_ready.connect(_cleanup)
        task.finished.connect(task.deleteLater)
        task.start()
        return task

    def _on_log(self, line: str):
        self._log_bridge.log_received.emit(line)

    def _append_log(self, line: str):
        self.log_box.appendPlainText(line)
        sb = self.log_box.verticalScrollBar()
        sb.setValue(sb.maximum())

    def save_log_as(self):
        fname, _ = QFileDialog.getSaveFileName(
            self, "Save Log As", "", "Text Files (*.txt);;Log Files (*.log);;All Files (*.*)"
        )
        if not fname:
            return
        try:
            Path(fname).write_text(self.log_box.toPlainText(), encoding="utf-8")
            QMessageBox.information(self, "Log Saved", f"Successfully saved log to:\n{fname}")
        except OSError as e:
            QMessageBox.critical(self, "Error", f"Could not save log: {e}")

    def clear_log(self):
        self.log_box.clear()

    def _update_devices(self, dev_list: list[DeviceInfo]):
        current = {d.serial: d for d in dev_list}
        self.devices = current
        self.dev_count_label.setText(f"Connected Devices: {len(current)}")
        self.active_calls_label.setText(f"Active Telephony Calls: {DISPATCHER.active_count()}")

        prev_selected = self.selected_serial
        self.table.blockSignals(True)
        self.table.setRowCount(0)

        cfg = global_config()
        selected_row = -1
        for row_idx, d in enumerate(dev_list):
            self.table.insertRow(row_idx)
            w = self.workers.get(d.serial)
            status = "RUNNING" if w and w.running() else (d.state.upper() if d.state != "device" else "READY")
            target = DISPATCHER.active_for_device(d.serial) or "—"
            vals = (
                d.serial,
                d.connection,
                d.model,
                d.battery or "100%",
                status,
                target,
                f"{cfg.get('call_duration', 6)}s",
                f"{cfg.get('volume', 70)}%",
            )
            for col_idx, text in enumerate(vals):
                item = QTableWidgetItem(str(text))
                item.setData(Qt.ItemDataRole.UserRole, d.serial)
                if col_idx not in (0, 2):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row_idx, col_idx, item)
            if d.serial == prev_selected:
                selected_row = row_idx

        if selected_row >= 0:
            self.table.selectRow(selected_row)
        self.table.blockSignals(False)
        self._on_table_select()

        # Auto-start worker if option enabled and not manually stopped
        if cfg.get("auto_start", True):
            for s, d in current.items():
                if d.state == "device" and s not in self.manual_stops and (s not in self.workers or not self.workers[s].running()):
                    self.start_device(s)

    def _on_table_select(self):
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row, 0)
            if item:
                self.selected_serial = item.data(Qt.ItemDataRole.UserRole)
                self.lbl_selected_dev.setText(f"Selected: {self.selected_serial}")
                return
        self.selected_serial = None
        self.lbl_selected_dev.setText("Selected: None")

    def _update_number_pool_info(self):
        cfg = global_config()
        nums = DISPATCHER.numbers(cfg)
        self.lbl_pool_count.setText(f"{len(nums)} Numbers Loaded")

    # ----------------- CONTROLS & ACTIONS -----------------
    def start_device(self, serial: str):
        self.manual_stops.discard(serial)
        w = self.workers.get(serial)
        if not w or not w.running():
            worker = DeviceWorker(serial, update_cb=self._on_worker_update)
            self.workers[serial] = worker
            worker.start()

    def stop_device(self, serial: str):
        self.manual_stops.add(serial)
        w = self.workers.get(serial)
        if w:
            w.stop()

    def _on_worker_update(self, serial: str, status: str, log_msg: str):
        self.worker_updated.emit(serial, status, log_msg)

    def _handle_worker_update(self, serial: str, _status: str, log_msg: str):
        if log_msg:
            write_log(f"[{serial}] {log_msg}")
        self.active_calls_label.setText(f"Active Telephony Calls: {DISPATCHER.active_count()}")

    def start_all(self):
        self.manual_stops.clear()
        for s, d in self.devices.items():
            if d.state == "device":
                self.start_device(s)
        write_log("SYSTEM: Started all device workers.")

    def stop_all(self):
        self.manual_stops.update(self.devices.keys())
        for w in self.workers.values():
            w.stop()
        write_log("SYSTEM: Stopped all device workers.")

    def start_selected_device(self):
        if self.selected_serial:
            self.start_device(self.selected_serial)

    def stop_selected_device(self):
        if self.selected_serial:
            self.stop_device(self.selected_serial)

    def restart_adb(self):
        write_log("SYSTEM: Reinitializing ADB daemon...")
        self._run_bg_task(adb_server_restart)

    def connect_wifi(self, target_address: str | None = None):
        target = target_address or self.wifi_entry.text().strip()
        if not target:
            QMessageBox.warning(self, "Wi-Fi ADB", "Please enter an IP address (e.g. 192.168.0.50:5555)")
            return
        addr = normalize_address(target)
        self.wifi_entry.setText(addr)

        # Save last used Wi-Fi target
        c_cur = load_config()
        c_cur.setdefault("global", {})["last_wifi_target"] = addr
        save_config(c_cur)

        write_log(f"WIFI: Connecting to {addr}...")

        def _task():
            _code, out, err = adb(["connect", addr], timeout=15)
            msg = (out or err).strip()
            write_log(f"WIFI Result: {msg}")
            if "connected to" in msg.lower() or "already connected" in msg.lower():
                c = load_config()
                profile = c.setdefault("wifi_devices", {}).get(addr, {})
                c["wifi_devices"][addr] = {
                    "address": addr,
                    "name": profile.get("name", addr),
                    "auto_connect": True,
                    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                save_config(c)

        self._run_bg_task(_task)

    def disconnect_wifi(self):
        target = self.wifi_entry.text().strip()
        addr = normalize_address(target) if target else ""
        args = ["disconnect"]
        if addr:
            args.append(addr)
            c = load_config()
            if addr in c.get("wifi_devices", {}):
                c["wifi_devices"][addr]["auto_connect"] = False
                save_config(c)

        def _task():
            _code, out, err = adb(args, timeout=10)
            write_log(f"WIFI Disconnect: {out or err}")

        self._run_bg_task(_task)

    def open_saved_devices(self):
        dlg = SavedDevicesDialog(self, on_connect_cb=self.connect_wifi)
        dlg.exec()

    def pair_dialog(self):
        ip_port, ok1 = QInputDialog.getText(
            self, "Wireless Pair", "Enter pairing IP:Port (shown on phone):"
        )
        if not ok1 or not ip_port.strip():
            return
        code, ok2 = QInputDialog.getText(
            self, "Wireless Pair", "Enter 6-digit Wi-Fi Pairing Code:"
        )
        if not ok2 or not code.strip():
            return
        code = code.strip()
        if not code.isdigit() or len(code) != 6:
            QMessageBox.critical(self, "Pair Error", "Pairing code must be exactly 6 digits.")
            return
        target_ip = ip_port.strip()
        write_log(f"WIFI: Pairing with {target_ip}...")

        def _task():
            _res, out, err = adb(["pair", target_ip, code], timeout=25)
            write_log(f"Pair Response: {out or err}")

        self._run_bg_task(_task)

    def mirror_selected_device(self):
        if not self.selected_serial:
            QMessageBox.information(self, "Screen Mirror", "Select a connected device first.")
            return
        if not Path(SCRCPY_PATH).exists() and not shutil.which("scrcpy"):
            QMessageBox.critical(self, "Scrcpy Missing", "Screen mirroring engine is not present.")
            return
        subprocess.Popen([SCRCPY_PATH, "--serial", self.selected_serial], creationflags=WIN_CREATION_FLAGS)
        write_log(f"Launched screen mirror for {self.selected_serial}")

    def shell_dialog(self):
        if not self.selected_serial:
            QMessageBox.information(self, "ADB Shell", "Select a connected device first.")
            return
        serial = self.selected_serial
        cmd, ok = QInputDialog.getText(
            self, "ADB Shell", f"Enter command to run on {serial}:"
        )
        if ok and cmd.strip():
            command_text = cmd.strip()

            def _task():
                _code, out, err = adb(["shell", command_text], serial=serial, timeout=10)
                return out or err

            def _show(res):
                if res is not None:
                    QMessageBox.information(self, "Shell Output", f"Result:\n{res}")

            self._run_bg_task(_task, on_done=_show)

    def convert_usb_to_wifi(self):
        s = self.selected_serial
        if not s:
            QMessageBox.information(self, "Convert to Wi-Fi", "Select a USB connected device first.")
            return
        if ":" in s:
            QMessageBox.information(self, "Already Wi-Fi", "Device is already connected wirelessly.")
            return

        write_log(f"SYSTEM: Converting {s} to Wi-Fi ADB...")

        def _task():
            ip = get_wlan_ip(s)
            if not ip:
                write_log(f"ERROR: Could not find local Wi-Fi IP for {s}")
                return
            target = f"{ip}:5555"
            adb(["tcpip", "5555"], serial=s, timeout=12)
            time.sleep(3)
            _code, out, err = adb(["connect", target], timeout=15)
            write_log(f"USB->Wi-Fi result for {target}: {out or err}")

        self._run_bg_task(_task)

    def test_call_selected(self):
        s = self.selected_serial
        if not s:
            QMessageBox.information(self, "Test Call", "Select a device first.")
            return
        num, ok = QInputDialog.getText(
            self, "Test Call", "Enter test destination phone number:"
        )
        if not ok or not num.strip():
            return
        n = normalize_phone_number(num)
        if not n:
            QMessageBox.critical(self, "Invalid Number", "Please enter a valid phone number.")
            return
        cfg = global_config()

        def _task():
            write_log(f"TEST: Placing call from {s} to {n}...")
            make_phone_call(s, n, cfg.get("speaker_on", True), cfg.get("sim_slot"))
            time.sleep(max(1, int(cfg.get("call_duration", 6))))
            end_phone_call(s)
            write_log(f"TEST: Call to {n} ended.")

        self._run_bg_task(_task)

    def import_numbers(self):
        fname, _ = QFileDialog.getOpenFileName(
            self, "Import Phone Numbers", "", "Text & CSV Files (*.txt *.csv);;All Files (*.*)"
        )
        if not fname:
            return
        try:
            content = Path(fname).read_text(encoding="utf-8", errors="replace")
            candidates = re.findall(r"\+?\d[\d\s\-()]{7,}", content)
            nums = []
            seen = set()
            for r in candidates:
                val = normalize_phone_number(r)
                if val and val not in seen:
                    seen.add(val)
                    nums.append(val)
            if not nums:
                QMessageBox.warning(self, "Import", "No valid phone numbers found.")
                return
            target = BASE_DIR / "numbers.txt"
            with target.open("a", encoding="utf-8") as out:
                for n in nums:
                    out.write(n + "\n")
            cfg = load_config()
            cfg["global"]["numbers_file"] = "numbers.txt"
            save_config(cfg)
            self._update_number_pool_info()
            QMessageBox.information(self, "Import Successful", f"Added {len(nums)} numbers into shared pool.")
        except (ValueError, OSError) as e:
            QMessageBox.critical(self, "Import Error", str(e))

    def save_settings(self):
        try:
            cfg = load_config()
            cfg["global"]["call_duration"] = int(self.spin_dur.value())
            cfg["global"]["delay"] = int(self.spin_delay.value())
            cfg["global"]["number_mode"] = self.mode_menu.currentText()
            cfg["global"]["volume"] = int(self.slider_vol.value())
            cfg["global"]["speaker_on"] = bool(self.chk_speaker.isChecked())
            cfg["global"]["keep_awake"] = bool(self.chk_awake.isChecked())
            sim_str = self.sim_menu.currentText()
            sim_slot = None
            if sim_str == "SIM 1":
                sim_slot = 0
            elif sim_str == "SIM 2":
                sim_slot = 1
            cfg["global"]["sim_slot"] = sim_slot
            save_config(cfg)
            QMessageBox.information(self, "Saved", "Configuration successfully saved and applied.")
        except (ValueError, TypeError, OSError) as e:
            QMessageBox.critical(self, "Error", f"Failed to save configuration: {e}")

    def closeEvent(self, event):
        unregister_log_listener(self._on_log)
        for w in self.workers.values():
            w.stop()
        for thr in (getattr(self, "_poller", None), getattr(self, "_wifi_reconnector", None)):
            if thr is not None and thr.isRunning():
                thr.stop()
                if not thr.wait(5000):
                    thr.terminate()
                    thr.wait(1000)
        for task in list(self._active_tasks):
            if task.isRunning():
                if not task.wait(3000):
                    task.terminate()
                    task.wait(1000)
        super().closeEvent(event)


def main() -> int:
    require_admin()
    qt_app = QApplication(sys.argv)
    apply_dark_theme(qt_app)
    window = CallManagerApp()
    window.show()
    return qt_app.exec()


if __name__ == "__main__":
    sys.exit(main())
