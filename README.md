# ADB Multi-Device Call Manager

Native **Rust (`eframe`/`egui`)** multi-device Android telephony management console using bundled `call_manager_data\scrcpy\adb.exe` (or `adb` on `PATH`).

## Build & Run
```powershell
cargo test --release
cargo build --release
.\target\release\call_manager.exe
```

## Features
- Async USB & Wi-Fi (`host:port`) ADB device management
- Validated dialing, speaker/mute/volume, and stay-awake controls
- Saved `numbers.txt` viewer & editor with live count and light/dark theme
