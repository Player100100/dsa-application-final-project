#!/usr/bin/env python3
"""急停：向实车补发一帧零速后断开。

使用场景
--------
- 调试脚本被强制结束（``Ctrl+C``、关窗口）后，补一次“确认停车”；
- 现场任何觉得车还在动的时刻，**先跑这个**，再排查。

注意：远端看门狗约 0.5 s 无新指令会自动零速，所以本脚本对“没有别的控制
进程在发速度”的场景一定有效；若另一个 ``nav_demo`` 还活着，它会继续发
速度，必须先结束那个进程。

用法::

    python scripts/estop.py --ip 192.168.244.131
    python scripts/estop.py --ip 192.168.244.131 --port 9090

退出码：0 已发送零速 / 1 连不上。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from robot_io import RobotIO  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="向实车补发一帧零速")
    parser.add_argument("--ip", required=True, help="实车 IP（不接受 mock）")
    parser.add_argument("--port", type=int, default=9090)
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args(argv)

    if str(args.ip).lower() in ("mock", "demo", "fake", "local"):
        print("[x] 急停不接受 mock：请给实车 IP")
        return 1

    try:
        robot = RobotIO(args.ip, args.port, settle=0.2, timeout=args.timeout)
    except Exception as error:  # noqa: BLE001
        print(f"[x] 连不上 {args.ip}:{args.port}，无法远程停车：{error}")
        print("    请立即人工断电/抱停，并检查车端 rosbridge。")
        return 1
    try:
        robot.stop()
        print(f"[ok] 已向 {args.ip}:{args.port} 发送零速")
        return 0
    finally:
        robot.close()


if __name__ == "__main__":
    raise SystemExit(main())
