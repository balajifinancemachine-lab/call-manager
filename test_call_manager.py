import os
import tempfile
import unittest
from pathlib import Path

# Set environment variable to bypass GUI elevation on import
os.environ["SKIP_ELEVATION"] = "1"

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

if __name__ == "__main__":
    unittest.main()
