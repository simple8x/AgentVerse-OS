import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

MODULE = Path(__file__).with_name("agentd_supervisor.py")
SPEC = importlib.util.spec_from_file_location("agentd_supervisor", MODULE)
SUPERVISOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SUPERVISOR)


class PrivateBindTests(unittest.TestCase):
    def test_rfc1918_address(self):
        self.assertEqual(SUPERVISOR._private_bind("10.20.30.40:7200"), ("10.20.30.40", 7200))

    def test_tailscale_cgnat_address(self):
        self.assertEqual(SUPERVISOR._private_bind("100.85.105.38:7200"), ("100.85.105.38", 7200))

    def test_public_address_rejected(self):
        with self.assertRaises(ValueError):
            SUPERVISOR._private_bind("164.152.123.70:7200")

    def test_documentation_range_rejected(self):
        with self.assertRaises(ValueError):
            SUPERVISOR._private_bind("192.0.2.10:7200")

    def test_reserved_benchmark_range_rejected(self):
        with self.assertRaises(ValueError):
            SUPERVISOR._private_bind("198.18.0.10:7200")

    def test_wildcard_rejected(self):
        with self.assertRaises(ValueError):
            SUPERVISOR._private_bind("0.0.0.0:7200")

    def test_loopback_rejected(self):
        with self.assertRaises(ValueError):
            SUPERVISOR._private_bind("127.0.0.1:7200")

    def test_bad_port_rejected(self):
        with self.assertRaises(ValueError):
            SUPERVISOR._private_bind("10.20.30.40:70000")


    def test_proc_identity_reports_current_process(self):
        identity = SUPERVISOR._proc_identity(os.getpid())
        self.assertIsNotNone(identity)
        self.assertNotEqual(identity[0], "Z")
        self.assertGreater(identity[1], 0)

    def test_pid_record_requires_matching_start_ticks_and_executable(self):
        identity = SUPERVISOR._proc_identity(os.getpid())
        self.assertIsNotNone(identity)
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / "agentd.pid"
            record.write_text(json.dumps({
                "pid": os.getpid(), "start_ticks": identity[1]
            }), encoding="utf-8")
            self.assertEqual(
                SUPERVISOR._read_pid(record, Path(sys.executable).resolve()),
                (os.getpid(), identity[1]),
            )
            record.write_text(json.dumps({
                "pid": os.getpid(), "start_ticks": identity[1] + 1
            }), encoding="utf-8")
            self.assertIsNone(
                SUPERVISOR._read_pid(record, Path(sys.executable).resolve())
            )


if __name__ == "__main__":
    unittest.main()
