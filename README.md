# ADB Multi-Device Call Manager

Autonomous multi-device Android telephony management and automated calling application built with Python and CustomTkinter.

## Features

- **Multi-Device Management**: Connect multiple Android devices simultaneously via USB or Wi-Fi ADB.
- **Smart Queue Dispatcher**: Rotating, random, or dedicated phone number dispatching without overlapping calls.
- **Automated Runtime Setup**: Automatically downloads and configures platform-tools (ADB) and scrcpy when not installed on Windows.
- **Screen Mirroring & Controls**: Mirror connected device displays with scrcpy and send direct ADB shell commands.
- **Wi-Fi ADB Integration**: Pair and manage wireless ADB endpoints directly from the GUI.
- **Configurable Sessions**: Set custom call duration, delay cycles, volume levels, and SIM slot preferences.

## Getting Started

### Prerequisites

- Python 3.10 or higher
- Android device with USB debugging enabled

### Installation

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Run the application:
   ```bash
   python call_manager.pyw
   ```

### Running Tests

```bash
python -m unittest test_call_manager.py
```
