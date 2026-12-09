"""deploy_console 的纯函数测试：不启动菜单，只测地址校验。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import deploy_console as dc  # noqa: E402


class HostValidationTests(unittest.TestCase):
    def test_accepts_mock_names(self) -> None:
        for name in ("mock", "demo", "fake", "local", "MOCK"):
            self.assertTrue(dc.is_valid_host(name), name)

    def test_accepts_ipv4(self) -> None:
        for value in ("192.168.50.244", "127.0.0.1", "0.0.0.0", "255.255.255.255"):
            self.assertTrue(dc.is_valid_host(value), value)

    def test_accepts_hostname(self) -> None:
        for value in ("robot", "rmsim.local", "my-car.example.com"):
            self.assertTrue(dc.is_valid_host(value), value)

    def test_rejects_topic_port_path_and_whitespace(self) -> None:
        for value in ("/scan", "192.168.50.244:9090", r"C:\car", "a b", ""):
            self.assertFalse(dc.is_valid_host(value), value)

    def test_rejects_bad_ipv4(self) -> None:
        for value in ("192.168.50", "192.168.50.256", "192.168..244", "999.1.1.1"):
            self.assertFalse(dc.is_valid_host(value), value)

    def test_rejects_bad_hostname(self) -> None:
        for value in ("-robot", "robot-", "my_car", "a..b"):
            self.assertFalse(dc.is_valid_host(value), value)

    def test_default_ip_is_usable(self) -> None:
        self.assertTrue(dc.is_valid_host(dc.DEFAULT_IP), dc.DEFAULT_IP)


if __name__ == "__main__":
    unittest.main()
