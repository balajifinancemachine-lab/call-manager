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
📱 ADB MULTI-DEVICE CALL MANAGER — Standalone CustomTkinter Edition
================================================================================
A fully autonomous, multi-device Android telephony orchestration suite.
Operates 100% standalone anywhere on any Windows system with dynamic
dependency bootstrapping (CustomTkinter, Platform-Tools ADB, and Scrcpy).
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
    "customtkinter": "customtkinter",
    "PIL": "Pillow"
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

from tkinter import filedialog, messagebox, simpledialog, ttk

import customtkinter as ctk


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
# 7. SAVED WI-FI DEVICES DIALOG
# ==============================================================================
class SavedDevicesDialog(ctk.CTkToplevel):
    def __init__(self, parent, on_connect_cb=None):
        super().__init__(parent)
        self.title("📱 Saved Wi-Fi Endpoints")
        self.geometry("560x400")
        self.minsize(450, 300)
        self.transient(parent)
        self.on_connect_cb = on_connect_cb

        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(
            self, text="Saved Wi-Fi ADB Endpoints",
            font=ctk.CTkFont(size=16, weight="bold")
        )
        header.grid(row=0, column=0, padx=15, pady=(15, 8), sticky="w")

        # Table container
        tbl_frame = ctk.CTkFrame(self, fg_color="#1a202c", corner_radius=8)
        tbl_frame.grid(row=1, column=0, padx=15, pady=5, sticky="nsew")
        tbl_frame.grid_rowconfigure(0, weight=1)
        tbl_frame.grid_columnconfigure(0, weight=1)

        cols = ("Name", "Endpoint", "Auto-Connect", "Last Seen")
        self.tree = ttk.Treeview(tbl_frame, columns=cols, show="headings", selectmode="browse")
        for col, width in zip(cols, [140, 160, 100, 120]):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, anchor="center" if col != "Name" else "w")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)

        sb = ttk.Scrollbar(tbl_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)

        # Action Buttons
        btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        btn_bar.grid(row=2, column=0, padx=15, pady=12, sticky="ew")

        ctk.CTkButton(btn_bar, text="⚡ Connect", width=90, fg_color="#10b981", hover_color="#059669", command=self._connect_selected).pack(side="left", padx=4)
        ctk.CTkButton(btn_bar, text="✏️ Edit Name", width=100, fg_color="#3b82f6", hover_color="#2563eb", command=self._edit_selected).pack(side="left", padx=4)
        ctk.CTkButton(btn_bar, text="🗑️ Delete", width=80, fg_color="#ef4444", hover_color="#dc2626", command=self._delete_selected).pack(side="left", padx=4)
        ctk.CTkButton(btn_bar, text="Close", width=70, fg_color="#4b5563", hover_color="#374151", command=self.destroy).pack(side="right", padx=4)

        self._load_devices()

    def _load_devices(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        devices = load_config().get("wifi_devices", {})
        for addr, dev in devices.items():
            if isinstance(dev, dict):
                name = dev.get("name", addr)
                auto = "Yes" if dev.get("auto_connect", True) else "No"
                seen = dev.get("last_seen", "—")
                self.tree.insert("", "end", iid=addr, values=(name, addr, auto, seen))

    def _selected_addr(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _connect_selected(self):
        addr = self._selected_addr()
        if not addr:
            return messagebox.showinfo("Saved Devices", "Select a device endpoint first.", parent=self)
        if self.on_connect_cb:
            self.on_connect_cb(addr)
        self.destroy()

    def _edit_selected(self):
        addr = self._selected_addr()
        if not addr:
            return messagebox.showinfo("Saved Devices", "Select a device to rename.", parent=self)
        c = load_config()
        cur_name = c.get("wifi_devices", {}).get(addr, {}).get("name", addr)
        new_name = simpledialog.askstring("Edit Name", f"Enter friendly name for {addr}:", initialvalue=cur_name, parent=self)
        if new_name and new_name.strip():
            c.setdefault("wifi_devices", {}).setdefault(addr, {})["name"] = new_name.strip()
            save_config(c)
            self._load_devices()

    def _delete_selected(self):
        addr = self._selected_addr()
        if not addr:
            return messagebox.showinfo("Saved Devices", "Select a device to delete.", parent=self)
        if messagebox.askyesno("Confirm Delete", f"Remove saved endpoint {addr}?", parent=self):
            c = load_config()
            if "wifi_devices" in c and addr in c["wifi_devices"]:
                del c["wifi_devices"][addr]
                save_config(c)
                self._load_devices()
class CallManagerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("📱 ADB Multi Device Telephony Manager")
        self.geometry("1420x860")
        self.minsize(1100, 720)
        ctk.set_appearance_mode("Dark")
        ctk.set_default_color_theme("blue")

        self.workers: dict[str, DeviceWorker] = {}
        self.devices: dict[str, DeviceInfo] = {}
        self.selected_serial: str | None = None
        self.manual_stops: set[str] = set()

        self._build_ui()
        register_log_listener(self._on_log)

        adb_start_server()
        self._start_poller()
        self._start_wifi_reconnector()
        self._update_number_pool_info()
        write_log("Call Manager Pro initialized successfully.")

    def _build_ui(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        # ----------------- SIDEBAR -----------------
        self.sidebar = ctk.CTkFrame(self, width=280, corner_radius=0, fg_color="#12161f")
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_rowconfigure(14, weight=1)

        title_lbl = ctk.CTkLabel(
            self.sidebar,
            text="⚡ CALL MANAGER",
            font=ctk.CTkFont(size=20, weight="bold")
        )
        title_lbl.grid(row=0, column=0, padx=20, pady=(20, 5), sticky="w")

        sub_lbl = ctk.CTkLabel(
            self.sidebar,
            text="Autonomous ADB Telephony Suite",
            text_color="#718096",
            font=ctk.CTkFont(size=11)
        )
        sub_lbl.grid(row=1, column=0, padx=20, pady=(0, 15), sticky="w")

        # Global Control Buttons
        self.btn_start_all = ctk.CTkButton(
            self.sidebar, text="▶ Start All Devices",
            fg_color="#10b981", hover_color="#059669",
            height=36, font=ctk.CTkFont(weight="bold"),
            command=self.start_all
        )
        self.btn_start_all.grid(row=2, column=0, padx=18, pady=6, sticky="ew")

        self.btn_stop_all = ctk.CTkButton(
            self.sidebar, text="■ Stop All Devices",
            fg_color="#ef4444", hover_color="#dc2626",
            height=36, font=ctk.CTkFont(weight="bold"),
            command=self.stop_all
        )
        self.btn_stop_all.grid(row=3, column=0, padx=18, pady=6, sticky="ew")

        self.btn_restart_adb = ctk.CTkButton(
            self.sidebar, text="🔄 Restart ADB Daemon",
            fg_color="#3b82f6", hover_color="#2563eb",
            height=32, command=self.restart_adb
        )
        self.btn_restart_adb.grid(row=4, column=0, padx=18, pady=6, sticky="ew")

        # Wi-Fi ADB Connection
        sep1 = ctk.CTkFrame(self.sidebar, height=1, fg_color="#2d3748")
        sep1.grid(row=5, column=0, padx=15, pady=12, sticky="ew")

        ctk.CTkLabel(self.sidebar, text="Wi-Fi ADB Connection", font=ctk.CTkFont(weight="bold", size=13)).grid(row=6, column=0, padx=20, pady=(0, 4), sticky="w")

        self.wifi_entry = ctk.CTkEntry(self.sidebar, placeholder_text="192.168.0.x:5555", height=32)
        saved_target = global_config().get("last_wifi_target", "")
        if saved_target:
            self.wifi_entry.insert(0, saved_target)
        self.wifi_entry.grid(row=7, column=0, padx=18, pady=4, sticky="ew")

        wf_btns = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        wf_btns.grid(row=8, column=0, padx=18, pady=4, sticky="ew")
        wf_btns.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(wf_btns, text="Connect", height=30, command=self.connect_wifi).grid(row=0, column=0, padx=(0, 4), sticky="ew")
        ctk.CTkButton(wf_btns, text="Disconnect", height=30, fg_color="#4b5563", hover_color="#374151", command=self.disconnect_wifi).grid(row=0, column=1, padx=(4, 0), sticky="ew")

        ctk.CTkButton(self.sidebar, text="📶 Pair Code Dialog...", height=30, fg_color="#6366f1", hover_color="#4f46e5", command=self.pair_dialog).grid(row=9, column=0, padx=18, pady=4, sticky="ew")
        ctk.CTkButton(self.sidebar, text="📱 Saved Devices...", height=30, fg_color="#0284c7", hover_color="#0369a1", command=self.open_saved_devices).grid(row=10, column=0, padx=18, pady=4, sticky="ew")

        # Number Pool Section
        sep2 = ctk.CTkFrame(self.sidebar, height=1, fg_color="#2d3748")
        sep2.grid(row=11, column=0, padx=15, pady=12, sticky="ew")

        ctk.CTkLabel(self.sidebar, text="Shared Number Pool", font=ctk.CTkFont(weight="bold", size=13)).grid(row=12, column=0, padx=20, pady=(0, 2), sticky="w")

        self.lbl_pool_count = ctk.CTkLabel(self.sidebar, text="0 Numbers Loaded", text_color="#10b981", font=ctk.CTkFont(size=12))
        self.lbl_pool_count.grid(row=13, column=0, padx=20, pady=(0, 6), sticky="w")

        ctk.CTkButton(self.sidebar, text="📂 Import TXT / CSV...", height=30, fg_color="#8b5cf6", hover_color="#7c3aed", command=self.import_numbers).grid(row=14, column=0, padx=18, pady=4, sticky="ew")

        # Status badge at sidebar bottom
        self.status_badge = ctk.CTkLabel(self.sidebar, text="● ADB DAEMON ACTIVE", text_color="#10b981", font=ctk.CTkFont(size=11, weight="bold"))
        self.status_badge.grid(row=16, column=0, padx=20, pady=15, sticky="w")

        # ----------------- MAIN WORKSPACE -----------------
        self.main_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.main_frame.grid(row=0, column=1, padx=16, pady=16, sticky="nsew")
        self.main_frame.grid_rowconfigure(1, weight=3)
        self.main_frame.grid_rowconfigure(3, weight=2)
        self.main_frame.grid_columnconfigure(0, weight=1)

        # Header Info Banner
        top_bar = ctk.CTkFrame(self.main_frame, fg_color="#1a202c", corner_radius=10, height=48)
        top_bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        top_bar.grid_columnconfigure(1, weight=1)

        self.dev_count_label = ctk.CTkLabel(top_bar, text="Connected Devices: 0", font=ctk.CTkFont(weight="bold", size=14))
        self.dev_count_label.grid(row=0, column=0, padx=16, pady=10)

        self.active_calls_label = ctk.CTkLabel(top_bar, text="Active Telephony Calls: 0", text_color="#38bdf8", font=ctk.CTkFont(weight="bold", size=14))
        self.active_calls_label.grid(row=0, column=2, padx=16, pady=10)

        # Device Table (Treeview with Dark Modern Styling)
        table_frame = ctk.CTkFrame(self.main_frame, fg_color="#1a202c", corner_radius=10)
        table_frame.grid(row=1, column=0, sticky="nsew", pady=(0, 10))
        table_frame.grid_rowconfigure(0, weight=1)
        table_frame.grid_columnconfigure(0, weight=1)

        cols = ("Serial / IP", "Connection", "Model", "Battery", "Status", "Active Target", "Duration", "Volume")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", selectmode="browse")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:  # noqa: BLE001, S110
            pass
        style.configure("Treeview", background="#171a21", fieldbackground="#171a21", foreground="#f8fafc", rowheight=32, borderwidth=0, font=("Segoe UI", 10))
        style.map("Treeview", background=[("selected", "#2563eb")], foreground=[("selected", "#ffffff")])
        style.configure("Treeview.Heading", background="#222733", foreground="#cbd5e1", relief="flat", font=("Segoe UI", 10, "bold"))

        for col, width in zip(cols, [180, 100, 140, 80, 120, 140, 90, 80]):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=width, anchor="center" if col not in ("Serial / IP", "Model") else "w")

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)

        sb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.grid(row=0, column=1, sticky="ns", padx=(0, 10), pady=10)

        # Action Toolbar for Selected Device
        sel_bar = ctk.CTkFrame(self.main_frame, fg_color="#1a202c", corner_radius=10, height=44)
        sel_bar.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        
        self.lbl_selected_dev = ctk.CTkLabel(sel_bar, text="Selected: None", font=ctk.CTkFont(weight="bold"))
        self.lbl_selected_dev.pack(side="left", padx=15)

        self.btn_dev_start = ctk.CTkButton(sel_bar, text="▶ Start", width=80, height=28, fg_color="#10b981", hover_color="#059669", command=self.start_selected_device)
        self.btn_dev_start.pack(side="left", padx=4)

        self.btn_dev_stop = ctk.CTkButton(sel_bar, text="■ Stop", width=80, height=28, fg_color="#ef4444", hover_color="#dc2626", command=self.stop_selected_device)
        self.btn_dev_stop.pack(side="left", padx=4)

        self.btn_dev_mirror = ctk.CTkButton(sel_bar, text="🖥 Screen Mirror", width=120, height=28, fg_color="#6366f1", hover_color="#4f46e5", command=self.mirror_selected_device)
        self.btn_dev_mirror.pack(side="left", padx=4)

        self.btn_dev_shell = ctk.CTkButton(sel_bar, text="💻 ADB Shell", width=100, height=28, fg_color="#4b5563", hover_color="#374151", command=self.shell_dialog)
        self.btn_dev_shell.pack(side="left", padx=4)

        self.btn_dev_tcpip = ctk.CTkButton(sel_bar, text="🔌 Convert to Wi-Fi", width=130, height=28, fg_color="#8b5cf6", hover_color="#7c3aed", command=self.convert_usb_to_wifi)
        self.btn_dev_tcpip.pack(side="left", padx=4)

        self.btn_dev_test = ctk.CTkButton(sel_bar, text="📞 Test Call", width=100, height=28, fg_color="#0284c7", hover_color="#0369a1", command=self.test_call_selected)
        self.btn_dev_test.pack(side="left", padx=4)

        # Tabview: Configuration & Live Activity Console
        self.tabs = ctk.CTkTabview(self.main_frame, corner_radius=10)
        self.tabs.grid(row=3, column=0, sticky="nsew")

        tab_cfg = self.tabs.add("⚙️ Global Settings")
        tab_log = self.tabs.add("📜 Live System Console")

        # Global Settings Controls
        tab_cfg.grid_columnconfigure((1, 3), weight=1)
        cfg = global_config()

        ctk.CTkLabel(tab_cfg, text="Call Duration (seconds):").grid(row=0, column=0, padx=12, pady=8, sticky="w")
        self.spin_dur = ctk.CTkEntry(tab_cfg, width=120)
        self.spin_dur.insert(0, str(cfg.get("call_duration", 6)))
        self.spin_dur.grid(row=0, column=1, padx=12, pady=8, sticky="w")

        ctk.CTkLabel(tab_cfg, text="Delay Between Calls (seconds):").grid(row=0, column=2, padx=12, pady=8, sticky="w")
        self.spin_delay = ctk.CTkEntry(tab_cfg, width=120)
        self.spin_delay.insert(0, str(cfg.get("delay", 10)))
        self.spin_delay.grid(row=0, column=3, padx=12, pady=8, sticky="w")

        ctk.CTkLabel(tab_cfg, text="Number Dispatch Mode:").grid(row=1, column=0, padx=12, pady=8, sticky="w")
        self.mode_menu = ctk.CTkOptionMenu(tab_cfg, values=["Rotating", "Random", "Dedicated"], width=160)
        self.mode_menu.set(cfg.get("number_mode", "Rotating"))
        self.mode_menu.grid(row=1, column=1, padx=12, pady=8, sticky="w")

        ctk.CTkLabel(tab_cfg, text="Volume Level (%):").grid(row=1, column=2, padx=12, pady=8, sticky="w")
        self.slider_vol = ctk.CTkSlider(tab_cfg, from_=0, to=100, number_of_steps=100)
        self.slider_vol.set(cfg.get("volume", 70))
        self.slider_vol.grid(row=1, column=3, padx=12, pady=8, sticky="ew")

        ctk.CTkLabel(tab_cfg, text="SIM Slot Preference:").grid(row=2, column=0, padx=12, pady=8, sticky="w")
        sim_val = "Auto"
        if cfg.get("sim_slot") == 0: sim_val = "SIM 1"
        elif cfg.get("sim_slot") == 1: sim_val = "SIM 2"
        self.sim_menu = ctk.CTkOptionMenu(tab_cfg, values=["Auto", "SIM 1", "SIM 2"], width=160)
        self.sim_menu.set(sim_val)
        self.sim_menu.grid(row=2, column=1, padx=12, pady=8, sticky="w")

        self.chk_speaker = ctk.CTkCheckBox(tab_cfg, text="Enable Speakerphone Automatically")
        if cfg.get("speaker_on", True): self.chk_speaker.select()
        self.chk_speaker.grid(row=2, column=2, columnspan=2, padx=12, pady=8, sticky="w")

        self.chk_awake = ctk.CTkCheckBox(tab_cfg, text="Keep Device Screen Awake (Stay On)")
        if cfg.get("keep_awake", True): self.chk_awake.select()
        self.chk_awake.grid(row=3, column=0, columnspan=2, padx=12, pady=8, sticky="w")

        btn_save_cfg = ctk.CTkButton(tab_cfg, text="💾 Save Configuration", fg_color="#10b981", hover_color="#059669", font=ctk.CTkFont(weight="bold"), command=self.save_settings)
        btn_save_cfg.grid(row=4, column=0, columnspan=4, padx=12, pady=12, sticky="e")

        # Live Log Console
        tab_log.grid_rowconfigure(1, weight=1)
        tab_log.grid_columnconfigure(0, weight=1)

        log_bar = ctk.CTkFrame(tab_log, fg_color="transparent")
        log_bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(4, 0))
        ctk.CTkLabel(log_bar, text="Console Stream", font=ctk.CTkFont(size=12, weight="bold")).pack(side="left", padx=4)
        ctk.CTkButton(log_bar, text="💾 Save Log As...", width=120, height=26, fg_color="#3b82f6", hover_color="#2563eb", command=self.save_log_as).pack(side="right", padx=4)
        ctk.CTkButton(log_bar, text="🧹 Clear Log", width=90, height=26, fg_color="#4b5563", hover_color="#374151", command=self.clear_log).pack(side="right", padx=4)

        self.log_box = ctk.CTkTextbox(tab_log, font=ctk.CTkFont(family="Consolas", size=11))
        self.log_box.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)

    # ----------------- UI / THREAD HELPERS -----------------
    def _on_log(self, line: str):
        self.after(0, lambda: self._append_log(line))

    def _append_log(self, line: str):
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")

    def save_log_as(self):
        f = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text Files", "*.txt"), ("Log Files", "*.log"), ("All Files", "*.*")])
        if not f: return
        try:
            content = self.log_box.get("1.0", "end")
            Path(f).write_text(content, encoding="utf-8")
            messagebox.showinfo("Log Saved", f"Successfully saved log to:\n{f}")
        except OSError as e:
            messagebox.showerror("Error", f"Could not save log: {e}")

    def clear_log(self):
        self.log_box.delete("1.0", "end")

    def _start_wifi_reconnector(self):
        def _loop():
            time.sleep(5)
            while True:
                try:
                    reconnect_saved_wifi_devices()
                except Exception:  # noqa: BLE001, S110
                    pass
                time.sleep(10)
        t = threading.Thread(target=_loop, daemon=True)
        t.start()

    def _start_poller(self):
        def _poll():
            while True:
                try:
                    devs = list_adb_devices()
                    self.after(0, lambda d=devs: self._update_devices(d))
                except Exception:  # noqa: BLE001, S110
                    pass
                time.sleep(3)
        t = threading.Thread(target=_poll, daemon=True)
        t.start()

    def _update_devices(self, dev_list: list[DeviceInfo]):
        current = {d.serial: d for d in dev_list}
        self.devices = current
        self.dev_count_label.configure(text=f"Connected Devices: {len(current)}")
        self.active_calls_label.configure(text=f"Active Telephony Calls: {DISPATCHER.active_count()}")

        # Update Treeview rows
        for item in self.tree.get_children():
            self.tree.delete(item)

        cfg = global_config()
        for d in dev_list:
            w = self.workers.get(d.serial)
            status = "RUNNING" if w and w.running() else (d.state.upper() if d.state != "device" else "READY")
            target = DISPATCHER.active_for_device(d.serial) or "—"
            self.tree.insert("", "end", iid=d.serial, values=(
                d.serial, d.connection, d.model, d.battery or "100%",
                status, target, f"{cfg.get('call_duration', 6)}s", f"{cfg.get('volume', 70)}%"
            ))

        if self.selected_serial and self.selected_serial in current:
            self.tree.selection_set(self.selected_serial)

        # Auto-start worker if option enabled and not manually stopped
        if cfg.get("auto_start", True):
            for s, d in current.items():
                if d.state == "device" and s not in self.manual_stops and (s not in self.workers or not self.workers[s].running()):
                    self.start_device(s)

    def _on_tree_select(self, event):
        sel = self.tree.selection()
        if sel:
            self.selected_serial = sel[0]
            self.lbl_selected_dev.configure(text=f"Selected: {self.selected_serial}")
        else:
            self.selected_serial = None
            self.lbl_selected_dev.configure(text="Selected: None")

    def _update_number_pool_info(self):
        cfg = global_config()
        nums = DISPATCHER.numbers(cfg)
        self.lbl_pool_count.configure(text=f"{len(nums)} Numbers Loaded")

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
        if log_msg:
            write_log(f"[{serial}] {log_msg}")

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
        threading.Thread(target=adb_server_restart, daemon=True).start()

    def connect_wifi(self, target_address: str | None = None):
        target = target_address or self.wifi_entry.get().strip()
        if not target:
            return messagebox.showwarning("Wi-Fi ADB", "Please enter an IP address (e.g. 192.168.0.50:5555)")
        addr = normalize_address(target)
        self.wifi_entry.delete(0, "end")
        self.wifi_entry.insert(0, addr)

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
                    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S")
                }
                save_config(c)
        threading.Thread(target=_task, daemon=True).start()

    def disconnect_wifi(self):
        target = self.wifi_entry.get().strip()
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
        threading.Thread(target=_task, daemon=True).start()

    def open_saved_devices(self):
        SavedDevicesDialog(self, on_connect_cb=self.connect_wifi)

    def pair_dialog(self):
        ip_port = simpledialog.askstring("Wireless Pair", "Enter pairing IP:Port (shown on phone):")
        if not ip_port: return
        code = simpledialog.askstring("Wireless Pair", "Enter 6-digit Wi-Fi Pairing Code:")
        if not code or not code.isdigit() or len(code) != 6:
            return messagebox.showerror("Pair Error", "Pairing code must be exactly 6 digits.")
        write_log(f"WIFI: Pairing with {ip_port}...")
        def _task():
            _res, out, err = adb(["pair", ip_port.strip(), code.strip()], timeout=25)
            write_log(f"Pair Response: {out or err}")
        threading.Thread(target=_task, daemon=True).start()

    def mirror_selected_device(self):
        if not self.selected_serial:
            return messagebox.showinfo("Screen Mirror", "Select a connected device first.")
        if not Path(SCRCPY_PATH).exists() and not shutil.which("scrcpy"):
            return messagebox.showerror("Scrcpy Missing", "Screen mirroring engine is not present.")
        subprocess.Popen([SCRCPY_PATH, "--serial", self.selected_serial], creationflags=WIN_CREATION_FLAGS)
        write_log(f"Launched screen mirror for {self.selected_serial}")

    def shell_dialog(self):
        if not self.selected_serial:
            return messagebox.showinfo("ADB Shell", "Select a connected device first.")
        cmd = simpledialog.askstring("ADB Shell", f"Enter command to run on {self.selected_serial}:")
        if cmd:
            _code, out, err = adb(["shell", cmd], serial=self.selected_serial, timeout=10)
            messagebox.showinfo("Shell Output", f"Result:\n{out or err}")

    def convert_usb_to_wifi(self):
        s = self.selected_serial
        if not s:
            return messagebox.showinfo("Convert to Wi-Fi", "Select a USB connected device first.")
        if ":" in s:
            return messagebox.showinfo("Already Wi-Fi", "Device is already connected wirelessly.")
        
        write_log(f"SYSTEM: Converting {s} to Wi-Fi ADB...")
        def _task():
            ip = get_wlan_ip(s)
            if not ip:
                return write_log(f"ERROR: Could not find local Wi-Fi IP for {s}")
            target = f"{ip}:5555"
            adb(["tcpip", "5555"], serial=s, timeout=12)
            time.sleep(3)
            _code, out, err = adb(["connect", target], timeout=15)
            write_log(f"USB->Wi-Fi result for {target}: {out or err}")
        threading.Thread(target=_task, daemon=True).start()

    def test_call_selected(self):
        s = self.selected_serial
        if not s:
            return messagebox.showinfo("Test Call", "Select a device first.")
        num = simpledialog.askstring("Test Call", "Enter test destination phone number:")
        if not num: return
        n = normalize_phone_number(num)
        if not n:
            return messagebox.showerror("Invalid Number", "Please enter a valid phone number.")
        cfg = global_config()
        def _task():
            write_log(f"TEST: Placing call from {s} to {n}...")
            make_phone_call(s, n, cfg.get("speaker_on", True), cfg.get("sim_slot"))
            time.sleep(max(1, int(cfg.get("call_duration", 6))))
            end_phone_call(s)
            write_log(f"TEST: Call to {n} ended.")
        threading.Thread(target=_task, daemon=True).start()

    def import_numbers(self):
        f = filedialog.askopenfilename(filetypes=[("Text & CSV Files", "*.txt;*.csv"), ("All Files", "*.*")])
        if not f: return
        try:
            content = Path(f).read_text(encoding="utf-8", errors="replace")
            candidates = re.findall(r'\+?\d[\d\s\-()]{7,}', content)
            nums = []
            seen = set()
            for r in candidates:
                val = normalize_phone_number(r)
                if val and val not in seen:
                    seen.add(val)
                    nums.append(val)
            if not nums:
                return messagebox.showwarning("Import", "No valid phone numbers found.")
            target = BASE_DIR / "numbers.txt"
            with target.open("a", encoding="utf-8") as out:
                for n in nums:
                    out.write(n + "\n")
            cfg = load_config()
            cfg["global"]["numbers_file"] = "numbers.txt"
            save_config(cfg)
            self._update_number_pool_info()
            messagebox.showinfo("Import Successful", f"Added {len(nums)} numbers into shared pool.")
        except (ValueError, OSError) as e:
            messagebox.showerror("Import Error", str(e))

    def save_settings(self):
        try:
            cfg = load_config()
            cfg["global"]["call_duration"] = int(self.spin_dur.get().strip() or 6)
            cfg["global"]["delay"] = int(self.spin_delay.get().strip() or 10)
            cfg["global"]["number_mode"] = self.mode_menu.get()
            cfg["global"]["volume"] = int(self.slider_vol.get())
            cfg["global"]["speaker_on"] = bool(self.chk_speaker.get())
            cfg["global"]["keep_awake"] = bool(self.chk_awake.get())
            sim_str = self.sim_menu.get()
            sim_slot = None
            if sim_str == "SIM 1": sim_slot = 0
            elif sim_str == "SIM 2": sim_slot = 1
            cfg["global"]["sim_slot"] = sim_slot
            save_config(cfg)
            messagebox.showinfo("Saved", "Configuration successfully saved and applied.")
        except (ValueError, TypeError, OSError) as e:
            messagebox.showerror("Error", f"Failed to save configuration: {e}")

if __name__ == "__main__":
    require_admin()
    app = CallManagerApp()
    app.mainloop()
