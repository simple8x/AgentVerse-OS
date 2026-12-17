import importlib.util
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
