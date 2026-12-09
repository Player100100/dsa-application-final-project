"""flash_map_ui 的纯函数测试：不创建窗口，只测校验与命令组装。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import flash_map_ui as ui  # noqa: E402


def make_map(
    directory: Path,
    stem: str = "maze_2",
    image: str = "",
    resolution: str = "0.05",
) -> Path:
    """在临时目录里造一对最小可用的 PGM+YAML。"""
    pgm = directory / f"{stem}.pgm"
    pgm.write_bytes(b"P5\n10 8\n255\n" + bytes(80))
    yaml_path = directory / f"{stem}.yaml"
    yaml_path.write_text(
        f"image: {image or pgm.name}\n"
        f"resolution: {resolution}\n"
        "origin: [0.0, 0.0, 0.0]\n"
        "negate: 0\n"
        "occupied_thresh: 0.65\n"
        "free_thresh: 0.196\n",
        encoding="utf-8",
    )
    return yaml_path


class ValidateTests(unittest.TestCase):
    def test_valid_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp))
            errors = ui.validate_inputs(
                str(yaml_path),
                "192.168.1.10",
                "pi",
                "22",
                "",
                "/var/lib/rosmaster/maps",
            )
            self.assertEqual(errors, [])

    def test_missing_yaml(self) -> None:
        errors = ui.validate_inputs(
            "D:/not/here.yaml", "192.168.1.10", "pi", "22", "", "/maps"
        )
        self.assertTrue(any("找不到 YAML" in e for e in errors))

    def test_missing_pgm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp), image="missing.pgm")
            errors = ui.validate_inputs(
                str(yaml_path), "192.168.1.10", "pi", "22", "", "/maps"
            )
            self.assertTrue(any("PGM 不存在" in e for e in errors))

    def test_name_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "other.pgm").write_bytes(b"P5\n2 2\n255\n" + bytes(4))
            yaml_path = make_map(directory, image="other.pgm")
            errors = ui.validate_inputs(
                str(yaml_path), "192.168.1.10", "pi", "22", "", "/maps"
            )
            self.assertTrue(any("主文件名不一致" in e for e in errors))

    def test_non_ascii_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp), stem="maze (2)")
            errors = ui.validate_inputs(
                str(yaml_path), "192.168.1.10", "pi", "22", "", "/maps"
            )
            self.assertTrue(any("非 ASCII" in e for e in errors))

    def test_bad_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp))
            for port in ("0", "70000", "abc"):
                errors = ui.validate_inputs(
                    str(yaml_path), "192.168.1.10", "pi", port, "", "/maps"
                )
                self.assertTrue(any("端口" in e for e in errors), port)

    def test_relative_remote_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp))
            errors = ui.validate_inputs(
                str(yaml_path), "192.168.1.10", "pi", "22", "", "maps"
            )
            self.assertTrue(any("绝对路径" in e for e in errors))

    def test_missing_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp))
            errors = ui.validate_inputs(
                str(yaml_path),
                "192.168.1.10",
                "pi",
                "22",
                str(Path(tmp) / "no_key"),
                "/maps",
            )
            self.assertTrue(any("私钥" in e for e in errors))

    def test_inspect_summary_has_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = make_map(Path(tmp))
            errors, summary = ui.inspect_map(str(yaml_path))
            self.assertEqual(errors, [])
            self.assertIn("10×8", summary)
            self.assertIn("0.05", summary)


class CommandTests(unittest.TestCase):
    def test_args_dry_run(self) -> None:
        args = ui.build_flash_args(
            "maze_2.yaml", "192.168.1.10", "pi", "22", "", "/maps",
            apply=False, force=False,
        )
        self.assertEqual(args[0], "-Map")
        self.assertNotIn("-Apply", args)
        self.assertNotIn("-Force", args)
        self.assertNotIn("-Key", args)

    def test_args_apply_force_key(self) -> None:
        args = ui.build_flash_args(
            "maze_2.yaml", "192.168.1.10", "pi", "2222",
            "C:/keys/id_ed25519", "/home/pi/maps",
            apply=True, force=True,
        )
        self.assertIn("-Apply", args)
        self.assertIn("-Force", args)
        self.assertIn("-Key", args)
        self.assertIn("2222", args)
        self.assertEqual(args[args.index("-RemoteDir") + 1], "/home/pi/maps")

    def test_console_command_contains_transcript_and_apply(self) -> None:
        command = ui.build_console_command(
            "powershell",
            Path("C:/项目 目录/scripts/flash_map.ps1"),
            ["-Map", "C:/地图/maze_2.yaml", "-Ip", "192.168.1.10", "-Apply"],
            Path("C:/tmp/log.txt"),
        )
        self.assertEqual(command[0], "powershell")
        inner = command[-1]
        self.assertIn("Start-Transcript", inner)
        self.assertIn("Stop-Transcript", inner)
        script = str(Path("C:/项目 目录/scripts/flash_map.ps1"))
        self.assertIn(ui.ps_quote(script), inner)
        self.assertIn(" -Apply }", inner)
        self.assertNotIn("'-Apply'", inner)

    def test_ps_quote_escapes_apostrophe(self) -> None:
        self.assertEqual(ui.ps_quote("a'b"), "'a''b'")

    def test_format_command_quotes_spaces(self) -> None:
        script = Path("C:/a b/flash_map.ps1")
        text = ui.format_command("powershell", script, ["-Map", "C:/m 1.yaml"])
        self.assertIn(f'"{script}"', text)
        self.assertIn('"C:/m 1.yaml"', text)

    def test_decode_utf8(self) -> None:
        self.assertEqual(ui.decode_log("烧录完成".encode("utf-8")), "烧录完成")

    def test_decode_utf16_bom(self) -> None:
        data = "预演完成".encode("utf-16")  # 带 BOM
        self.assertEqual(ui.decode_log(data), "预演完成")

    def test_decode_empty(self) -> None:
        self.assertEqual(ui.decode_log(b""), "")


if __name__ == "__main__":
    unittest.main()
