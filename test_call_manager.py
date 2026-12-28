import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Set environment variable to bypass GUI elevation on import and allow headless Qt tests
os.environ["SKIP_ELEVATION"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

import call_manager


class TestCallManager(unittest.TestCase):
    def test_normalize_phone_number(self):
        self.assertEqual(call_manager.normalize_phone_number("+91 98765-43210"), "+919876543210")
        self.assertEqual(call_manager.normalize_phone_number("  9876543210  "), "9876543210")
        self.assertEqual(call_manager.normalize_phone_number("(022) 2345 6789"), "02223456789")
        self.assertEqual(call_manager.normalize_phone_number("1234"), "")
        self.assertEqual(call_manager.normalize_phone_number(""), "")

    def test_normalize_address(self):
        self.assertEqual(call_manager.normalize_address("192.168.1.5"), "192.168.1.5:5555")
        self.assertEqual(call_manager.normalize_address("192.168.1.5:5555"), "192.168.1.5:5555")
        self.assertEqual(call_manager.normalize_address("192.168.1.5:4321"), "192.168.1.5:4321")
        self.assertEqual(call_manager.normalize_address(""), "")

    def test_number_dispatcher(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            num_file = Path(tmpdir) / "test_numbers.txt"
            num_file.write_text("9876543210\n9876543211\n9876543212\n", encoding="utf-8")
            cfg = {"numbers_file": str(num_file), "number_mode": "Rotating"}
            
            disp = call_manager.NumberDispatcher()
            nums = disp.numbers(cfg)
            self.assertEqual(len(nums), 3)

            # Test reservation
            n1 = disp.reserve("device-1", cfg)
            self.assertIsNotNone(n1)
            self.assertEqual(disp.active_count(), 1)
            self.assertEqual(disp.active_for_device("device-1"), n1)

            # Same device asks again -> gets same number
            n1_again = disp.reserve("device-1", cfg)
            self.assertEqual(n1, n1_again)

            # Second device gets different number
            n2 = disp.reserve("device-2", cfg)
            self.assertIsNotNone(n2)
            self.assertNotEqual(n1, n2)

            # Release
            disp.release(n1)
            self.assertEqual(disp.active_count(), 1)
            self.assertIsNone(disp.active_for_device("device-1"))

    def test_device_info(self):
        dev = call_manager.DeviceInfo(serial="emulator-5554", state="device", model="Pixel 7")
        self.assertEqual(dev.serial, "emulator-5554")
        self.assertEqual(dev.model, "Pixel 7")

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_cfg = Path(tmpdir) / "config.json"
            with patch.object(call_manager, "CONFIG_FILE", tmp_cfg):
                cfg = call_manager.load_config()
                self.assertIn("global", cfg)
                self.assertIn("wifi_devices", cfg)
                cfg["global"]["delay"] = 15
                cfg["wifi_devices"]["192.168.1.10:5555"] = {"name": "Phone A", "auto_connect": True}
                call_manager.save_config(cfg)

                reloaded = call_manager.load_config()
                self.assertEqual(reloaded["global"]["delay"], 15)
                self.assertEqual(reloaded["wifi_devices"]["192.168.1.10:5555"]["name"], "Phone A")

    def test_pyqt6_gui_smoke(self):
        app = QApplication.instance() or QApplication(sys.argv)
        call_manager.apply_dark_theme(app)

        with patch.object(call_manager, "adb_start_server", return_value=None), \
             patch.object(call_manager, "list_adb_devices", return_value=[]), \
             patch.object(call_manager, "reconnect_saved_wifi_devices", return_value=None):
            win = call_manager.CallManagerApp()
            win.show()
            app.processEvents()

            self.assertEqual(win.tabs.count(), 2)
            self.assertEqual(win.table.columnCount(), 8)
            self.assertEqual(win.dev_count_label.text(), "Connected Devices: 0")

            # Simulate device update in table (with auto_start disabled to avoid spawning workers)
            with patch.object(call_manager, "global_config", return_value={**call_manager.DEFAULT_CONFIG, "auto_start": False}):
                win._update_devices([
                    call_manager.DeviceInfo(serial="emulator-5554", state="device", model="Pixel 7", connection="USB", battery="92%")
                ])
            self.assertEqual(win.table.rowCount(), 1)
            self.assertEqual(win.dev_count_label.text(), "Connected Devices: 1")

            dlg = call_manager.SavedDevicesDialog(win)
            self.assertEqual(dlg.table.columnCount(), 4)
            dlg.close()

            win.close()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
