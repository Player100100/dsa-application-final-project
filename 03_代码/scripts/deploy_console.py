#!/usr/bin/env python3
"""实车部署控制台（可打包成 exe）。

把项目里已有的脚本收成一个简单菜单，避免现场记命令：

    1. 环境部署（创建 .venv + 安装厂商 SDK）
    2. 单元测试（全部）
    3. 只读体检（不发运动指令）
    4. 导航（会让车动，需输入 MOVE 确认）
    5. 急停（补发一帧零速）
    6. 查看最近一份部署报告
    7. 打开最近一次日志目录
    0. 退出

本文件只依赖 Python 标准库；默认车 IP 为 ``192.168.50.244``，可用环境变量
``DSA_CAR_IP`` 覆盖。调试时::

    python scripts/deploy_console.py
    python scripts/deploy_console.py --root <项目根目录>

打包成 exe::

    powershell -ExecutionPolicy Bypass -File scripts\\build_exe.ps1

安全约定：菜单 1–3、5–7 都不会让车前进；只有菜单 4 在输入 ``MOVE`` 后
才会调用 ``deploy_real.ps1 -Drive``。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

APP_NAME = "实车部署控制台"
IS_WINDOWS = os.name == "nt"
# 默认车 IP 可用环境变量覆盖；换车/换网段时不用重新打包。
DEFAULT_IP = os.environ.get("DSA_CAR_IP", "192.168.50.244")
# 目标偏移（米，车体系：X 向前、Y 向左），不是 odom 绝对坐标。
DEFAULT_GOAL = "1.5 0"
# 菜单 4 的默认速度；想更快可在提示处直接输入（建议不超过 0.35 m/s）。
DEFAULT_SPEED = "0.30"
DEFAULT_DURATION = "90"
MOCK_NAMES = ("mock", "demo", "fake", "local")
_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


# ---------------------------------------------------------------- 基础工具
def enable_utf8_console() -> None:
    """让 Windows 控制台按 UTF-8 显示中文（双击 exe 时尤其需要）。"""
    if IS_WINDOWS:
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleOutputCP(65001)
            kernel32.SetConsoleCP(65001)
        except Exception:  # noqa: BLE001 - 编码设置失败不应影响主流程
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def _is_code_root(path: Path) -> bool:
    return (path / "demo" / "nav_demo.py").is_file() and (
        path / "scripts" / "deploy_real.ps1"
    ).is_file()


def _is_project_root(path: Path) -> bool:
    return _is_code_root(path / "03_代码")


def find_code_root(explicit: Optional[str] = None) -> Optional[Path]:
    """找 ``03_代码`` 目录：支持从 cwd、exe 所在目录、显式路径三种方式。"""
    if explicit:
        p = Path(explicit).expanduser()
        try:
            p = p.resolve()
        except OSError:
            return None
        if _is_code_root(p):
            return p
        if _is_project_root(p):
            return p / "03_代码"
        return None

    starts: List[Path] = []
    try:
        starts.append(Path.cwd().resolve())
    except OSError:
        pass
    if getattr(sys, "frozen", False):
        starts.append(Path(sys.executable).resolve().parent)
    else:
        starts.append(Path(__file__).resolve().parent)

    for start in starts:
        for p in [start, *start.parents]:
            if _is_code_root(p):
                return p
            if _is_project_root(p):
                return p / "03_代码"
    return None


def ask_root() -> Optional[Path]:
    print("找不到项目目录（需要包含 03_代码\\demo\\nav_demo.py）。")
    while True:
        try:
            raw = input("请输入项目根目录或 03_代码 路径（直接回车退出）：").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if not raw:
            return None
        root = find_code_root(raw.strip('"'))
        if root is not None:
            return root
        print("[x] 这个目录不对，再试一次。")


def find_python(project_root: Path) -> Optional[str]:
    """优先项目 .venv；打包成 exe 后不能用 sys.executable 当 Python。"""
    for rel in (Path(".venv") / "Scripts" / "python.exe", Path(".venv") / "bin" / "python"):
        candidate = project_root / rel
        if candidate.is_file():
            return str(candidate)
    for name in ("python.exe", "python", "py"):
        found = shutil.which(name)
        if found:
            return found
    return None


def powershell() -> Optional[str]:
    for name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    return None


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = input(f"{prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    return value or default


def is_valid_host(value: str) -> bool:
    """控制台地址校验：mock 别名、IPv4 或简单主机名。

    只接受地址本身；不接受带端口、路径或话题名的输入，因为
    ``deploy_real.ps1`` 的 ``-Ip`` 只收地址（端口由 ``-Port`` 单独传）。
    """
    host = value.strip()
    if not host or len(host) > 253:
        return False
    if host.lower() in MOCK_NAMES:
        return True
    if any(ch in host for ch in " /\\:"):
        return False
    parts = host.split(".")
    if any(not part for part in parts):
        return False
    if all(part.isdigit() for part in parts):
        return len(parts) == 4 and all(
            len(part) <= 3 and int(part) <= 255 for part in parts
        )
    return all(_HOST_LABEL.fullmatch(part) is not None for part in parts)


def ask_ip(prompt: str, default: str, *, allow_mock: bool) -> str:
    """读一个地址；非法输入原地重问，EOF/空输入返回空串表示取消。"""
    suffix = f" [{default}]" if default else ""
    while True:
        try:
            value = input(f"{prompt}{suffix}: ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not value:
            value = default
        if not value:
            return ""
        if not allow_mock and value.lower() in MOCK_NAMES:
            print("[x] 急停不接受 mock，请给实车 IP。")
            continue
        if is_valid_host(value):
            return value
        print(
            f"[x] 不是有效的 IP/主机名：{value!r}；"
            "只填地址，不要带 /话题 或 :端口。"
        )


def run(cmd: List[str], cwd: Optional[Path] = None) -> int:
    print("\n$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    try:
        return subprocess.run(cmd, cwd=str(cwd) if cwd else None).returncode
    except FileNotFoundError:
        print(f"[x] 找不到命令：{cmd[0]}")
        return 127
    except KeyboardInterrupt:
        print("\n[!] 已中断。")
        return 130


# ---------------------------------------------------------------- 控制台
class Console:
    def __init__(self, code_root: Path) -> None:
        self.code_root = code_root
        self.project_root = code_root.parent
        self.scripts = code_root / "scripts"
        self.ps = powershell()
        self.python = find_python(self.project_root)
        self.last_ip = DEFAULT_IP

    # ------------------------------------------------------------ 组装命令
    def deploy_cmd(self, *extra: str) -> Optional[List[str]]:
        if self.ps is None:
            print("[x] 找不到 powershell，无法调用部署脚本。")
            return None
        return [
            self.ps,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.scripts / "deploy_real.ps1"),
            *extra,
        ]

    def estop(self, ip: str) -> int:
        if self.python is None:
            print("[x] 找不到 Python，无法执行 estop.py")
            return 127
        return run(
            [self.python, str(self.scripts / "estop.py"), "--ip", ip],
            cwd=self.code_root,
        )

    def pick_ip(self, allow_mock: bool = True) -> str:
        hint = "车 IP（mock=本机自测）" if allow_mock else "车 IP（不接受 mock）"
        ip = ask_ip(hint, self.last_ip, allow_mock=allow_mock)
        if ip:
            self.last_ip = ip
        return ip

    # ------------------------------------------------------------ 菜单项
    def setup_env(self) -> None:
        print("\n[环境部署] 创建/复用 .venv 并安装厂商 SDK；不发运动指令。")
        cmd = self.deploy_cmd("-Ip", "mock", "-SkipTests", "-SkipProbe")
        if cmd:
            run(cmd, self.code_root)

    def tests(self) -> None:
        print("\n[单元测试] 全部用例通过才建议上实车。")
        if self.python is None:
            print("[x] 找不到 Python")
            return
        run(
            [self.python, "-m", "unittest", "discover", "-s", "tests", "-t", "."],
            cwd=self.code_root,
        )

    def probe(self) -> None:
        print("\n[只读体检] 只读取 /scan、/odom、TF，不发任何速度指令。")
        ip = self.pick_ip()
        if not ip:
            return
        seconds = ask("采样秒数", "5")
        cmd = self.deploy_cmd(
            "-Ip", ip, "-SkipSetup", "-SkipTests", "-ProbeSeconds", seconds
        )
        if cmd:
            run(cmd, self.code_root)

    def drive(self) -> None:
        print("\n[导航] 会让车真实运动。")
        ip = self.pick_ip()
        if not ip:
            return
        goal = ask("目标偏移 X Y（车体系：X 向前、Y 向左，米）", DEFAULT_GOAL)
        speed = ask("速度 m/s", DEFAULT_SPEED)
        duration = ask("时限 秒", DEFAULT_DURATION)
        is_mock = ip.lower() in MOCK_NAMES

        if not is_mock:
            print("")
            print("!! 车即将真实运动：场地空旷 / 人员退开 / 急停可达。")
            print("!! 中断后若控制台被强杀，重新打开选 5 急停。")
            confirm = ask("确认请输入 MOVE（其它输入取消）")
            if confirm != "MOVE":
                print("已取消，车没有收到任何速度指令。")
                return

        cmd = self.deploy_cmd(
            "-Ip", ip, "-SkipSetup", "-SkipTests", "-Drive",
            "-Goal", goal, "-Duration", duration, "-Speed", speed,
        )
        if cmd is None:
            return
        print("\n$ " + " ".join(cmd))
        try:
            code = subprocess.run(cmd, cwd=str(self.code_root)).returncode
        except KeyboardInterrupt:
            print("\n[!] 导航被中断，尝试补发零速 ...")
            if not is_mock:
                self.estop(ip)
            return
        if code == 0:
            print("[ok] 导航结束：已到达目标。")
        elif code == 2:
            print("[!] 导航结束：到时未到达，看日志里的 trace.csv。")
        elif code == 3:
            print("[x] 与车通信中断或主循环异常（退出码 3），看日志目录的 导航异常.txt。")
        else:
            print(f"[x] 导航异常退出（退出码 {code}）。")

    def emergency_stop(self) -> None:
        print("\n[急停] 只发送一帧零速，不移动车。")
        ip = self.pick_ip(allow_mock=False)
        if not ip:
            return
        if ip.lower() in MOCK_NAMES:
            print("[x] 急停不接受 mock，请给实车 IP。")
            return
        self.estop(ip)

    def latest_dir(self) -> Optional[Path]:
        base = self.project_root / "04_实验" / "实机部署"
        if not base.is_dir():
            return None
        dirs = [p for p in base.iterdir() if p.is_dir() and (p / "部署报告.md").is_file()]
        if not dirs:
            return None
        return max(dirs, key=lambda p: p.stat().st_mtime)

    def latest_report(self) -> None:
        latest = self.latest_dir()
        if latest is None:
            print("\n[报告] 还没有部署记录，先跑菜单 1 或 3。")
            return
        report = latest / "部署报告.md"
        print(f"\n[最近报告] {report}\n" + "-" * 60)
        try:
            print(report.read_text(encoding="utf-8", errors="replace"))
        except OSError as error:
            print(f"[x] 读取失败：{error}")

    def open_logs(self) -> None:
        latest = self.latest_dir()
        target = latest if latest is not None else self.project_root / "04_实验" / "实机部署"
        if not target.is_dir():
            print("[x] 日志目录还不存在。")
            return
        print(f"[打开] {target}")
        if IS_WINDOWS:
            try:
                os.startfile(str(target))  # type: ignore[attr-defined]
            except OSError as error:
                print(f"[x] 打开失败：{error}")
        else:
            print("（非 Windows，请手动打开上面的目录）")

    # ------------------------------------------------------------ 主循环
    def show_menu(self) -> None:
        print("")
        print("=" * 60)
        print(f" {APP_NAME}   项目：{self.project_root}")
        print(f" Python：{self.python or '未找到'}")
        print("=" * 60)
        print("  1  环境部署（建 .venv + 装 SDK，不动车）")
        print("  2  单元测试（全部）")
        print("  3  只读体检（查链路/传感器，不动车）")
        print("  4  导航（会让车动，需输入 MOVE 确认）")
        print("  5  急停（补发一帧零速）")
        print("  6  查看最近一份部署报告")
        print("  7  打开最近一次日志目录")
        print("  0  退出")

    def run(self) -> int:
        actions = {
            "1": self.setup_env,
            "2": self.tests,
            "3": self.probe,
            "4": self.drive,
            "5": self.emergency_stop,
            "6": self.latest_report,
            "7": self.open_logs,
        }
        while True:
            self.show_menu()
            try:
                choice = input("\n选择> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n退出。")
                return 0
            if choice in ("0", "q", "Q", "exit", "quit"):
                print("退出。")
                return 0
            action = actions.get(choice)
            if action is None:
                print("[!] 没有这个选项，请输入 0–7。")
                continue
            try:
                action()
            except Exception as error:  # noqa: BLE001 - 菜单不应因单项失败退出
                print(f"[x] 操作失败：{error}")


def main(argv=None) -> int:
    # 先切 UTF-8，再让 argparse 输出 --help，否则 UTF-8 终端里中文会乱码。
    enable_utf8_console()
    parser = argparse.ArgumentParser(description="实车部署控制台（可打包成 exe）")
    parser.add_argument("--root", default=None, help="项目根目录或 03_代码 路径")
    args = parser.parse_args(argv)

    code_root = find_code_root(args.root)
    if code_root is None:
        code_root = ask_root()
        if code_root is None:
            print("[x] 没有可用的项目目录，退出。")
            return 1

    console = Console(code_root)
    if console.ps is None:
        print("[!] 没找到 PowerShell：菜单 1/3/4 不可用，2/5 仍可尝试。")
    try:
        return console.run()
    except KeyboardInterrupt:
        print("\n退出。")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
