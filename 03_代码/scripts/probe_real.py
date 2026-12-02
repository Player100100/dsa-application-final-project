#!/usr/bin/env python3
"""实机/仿真只读体检：不发送任何运动指令。

用途
----
把车推到场地后，先跑这个确认“网络、rosbridge、SDK、传感器、TF”五件事，
再决定要不要跑 ``nav_demo``。全程只调用 ``get_*`` 与 ``get_transform``，
**不会主动发运动指令**；仅在断开时由 ``RobotIO.close()`` 补发一帧零速。

与 ``check_sim.py`` 的分工
--------------------------
``check_sim`` 回答“通不通”（TCP → WebSocket → 首帧），本脚本回答
“数据可用不可用”：采样若干秒，给出各话题速率、点云有效率、TF 安装位姿，
并落一份 JSON + Markdown，方便贴进实验记录。

用法::

    python scripts/probe_real.py --ip 192.168.244.131
    python scripts/probe_real.py --ip mock --seconds 3
    python scripts/probe_real.py --ip 192.168.244.131 \
        --json 04_实验/probe.json --markdown 04_实验/probe.md

退出码：0 全部通过 / 1 TCP / 2 WebSocket / 3 SDK 连接 / 4 无 /scan /
5 无 /odom / 6 数据质量不佳（例如激光全 NaN）。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from check_sim import tcp_check, ws_check  # noqa: E402
from robot_io import RobotIO  # noqa: E402

MOCK_NAMES = ("mock", "demo", "fake", "local")


def connect(host: str, port: int, scan_topic: Optional[str], odom_topic: Optional[str],
            attempts: int = 3):
    """重试连接，返回 (RobotIO, 尝试次数)；全失败返回 (None, 次数)。"""
    last_error: Optional[Exception] = None
    for attempt in range(1, attempts + 1):
        try:
            robot = RobotIO(host, port, scan_topic=scan_topic, odom_topic=odom_topic)
            return robot, attempt
        except Exception as error:  # noqa: BLE001 - 启动期 rosbridge 可能还没就绪
            last_error = error
            print(f"[!] 连接失败（第 {attempt}/{attempts} 次）：{error}")
            if attempt < attempts:
                time.sleep(2.0)
    print(f"[x] {attempts} 次都没连上：{last_error}")
    return None, attempts


def sample(robot: RobotIO, seconds: float) -> Dict[str, Any]:
    """只读采样：消耗 /scan，记录帧间隔、有效率与里程计变化。"""
    scans: List[Any] = []
    poses: List[Any] = []
    scan_gaps: List[float] = []
    last_scan_at: Optional[float] = None
    last_odom_at: Optional[float] = None
    started = time.monotonic()
    deadline = started + max(0.5, seconds)

    while time.monotonic() < deadline:
        now = time.monotonic()
        frame = robot.scan()
        if frame is not None:
            if last_scan_at is not None:
                scan_gaps.append(now - last_scan_at)
            last_scan_at = now
            scans.append(frame)
        pose = robot.pose()
        # get_odom_pos 返回最新缓存；只数 received_at 变化的帧，否则会把
        # 轮询频率（~100 Hz）误报成里程计频率。
        if pose is not None and pose.received_at != last_odom_at:
            last_odom_at = pose.received_at
            poses.append(pose)
        time.sleep(0.01)

    elapsed = max(1e-6, time.monotonic() - started)
    finite = 0
    total = 0
    nearest = math.inf
    farthest = 0.0
    invalid = 0
    bearing_min = math.inf
    bearing_max = -math.inf
    last = scans[-1] if scans else None
    if last is not None:
        total = last.count
        for i in range(last.count):
            r = last.ranges[i]
            if not (math.isfinite(r) and last.range_min <= r <= last.range_max):
                invalid += 1
                continue
            finite += 1
            nearest = min(nearest, r)
            farthest = max(farthest, r)
            bearing = last.angle_at(i)
            bearing_min = min(bearing_min, bearing)
            bearing_max = max(bearing_max, bearing)

    distance = 0.0
    if len(poses) >= 2:
        for a, b in zip(poses, poses[1:]):
            distance += math.hypot(b.x - a.x, b.y - a.y)

    gaps = sorted(scan_gaps)
    median_gap = gaps[len(gaps) // 2] if gaps else None
    return {
        "elapsed_s": round(elapsed, 3),
        "scan_frames": len(scans),
        "scan_rate_hz": round(len(scans) / elapsed, 2),
        "scan_gap_median_s": None if median_gap is None else round(median_gap, 3),
        "scan_gap_max_s": None if not gaps else round(gaps[-1], 3),
        "scan_points": total,
        "scan_valid_points": finite,
        "scan_invalid_points": invalid,
        "scan_valid_ratio": round(finite / total, 3) if total else None,
        "scan_nearest_m": None if math.isinf(nearest) else round(nearest, 3),
        "scan_farthest_m": round(farthest, 3),
        "scan_bearing_min_rad": None if math.isinf(bearing_min) else round(bearing_min, 3),
        "scan_bearing_max_rad": None if math.isinf(bearing_max) else round(bearing_max, 3),
        "scan_frame_id": last.frame_id if last is not None else None,
        "odom_updates": len(poses),
        "odom_rate_hz": round(len(poses) / elapsed, 2),
        "odom_path_length_m": round(distance, 3),
        "pose": None
        if not poses
        else {
            "x": round(poses[-1].x, 3),
            "y": round(poses[-1].y, 3),
            "yaw": round(poses[-1].yaw, 3),
        },
    }


def check_tf(robot: RobotIO) -> Dict[str, Any]:
    """查询雷达安装位姿；失败只记录，不判死（建图可用但车头方向未知）。"""
    try:
        started = time.monotonic()
        yaw, mount = robot.laser_mount(refresh=True)
        return {
            "ok": True,
            "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
            "laser_yaw_rad": round(yaw, 4),
            "laser_mount_xy": [round(mount[0], 4), round(mount[1], 4)],
            "note": "偏航≈±π 表示雷达倒装，nav_demo 会自动叠加",
        }
    except Exception as error:  # noqa: BLE001 - TF 缺失不应让体检直接失败
        return {"ok": False, "error": str(error)}


def verdict(result: Dict[str, Any], expect_origin: bool) -> int:
    """返回退出码；0 表示“可以跑导航”。"""
    s = result["sampling"]
    if not result["scan"]["ok"]:
        return 4
    if not result["odom"]["ok"]:
        return 5
    if s["scan_points"] and s["scan_valid_points"] == 0:
        return 6
    if expect_origin:
        pose = result["sampling"]["pose"]
        if pose is not None and math.hypot(pose["x"], pose["y"]) > 0.35:
            print(
                f"[x] 机器人不在原点附近（{pose['x']:+.2f},{pose['y']:+.2f}），"
                "正式采数前请归位或重新启动底盘。"
            )
            return 6
    return 0


def render_markdown(result: Dict[str, Any]) -> str:
    s = result["sampling"]
    lines = [
        "# 实机/仿真只读体检",
        "",
        f"- 时间：{result['started_at']}",
        f"- 端点：`{result['endpoint']}`",
        f"- 采样：{s['elapsed_s']} s",
        f"- 结论：**{'通过' if result['ok'] else '未通过'}**",
        "",
        "| 项 | 结果 |",
        "|---|---|",
        f"| TCP | {'✅' if result['tcp'] else '❌'} |",
        f"| WebSocket 101 | {'✅' if result['websocket'] else '❌'} |",
        f"| SDK 连接 | {'✅' if result['sdk_connected'] else '❌'}（第 {result['connect_attempts']} 次） |",
        f"| /scan | {s['scan_frames']} 帧，{s['scan_rate_hz']} Hz，帧间隔中位 "
        f"{s['scan_gap_median_s']} s |",
        f"| /scan 点云 | {s['scan_points']} 点，有效 {s['scan_valid_points']}"
        f"（{s['scan_valid_ratio']}），最近 {s['scan_nearest_m']} m |",
        f"| /odom | {s['odom_updates']} 次，{s['odom_rate_hz']} Hz，"
        f"位移 {s['odom_path_length_m']} m |",
        f"| 位姿 | {s['pose']} |",
        f"| TF laser_link | {result['tf']} |",
        "",
    ]
    if result.get("diagnose"):
        lines += ["## SDK 诊断", "", "```text", result["diagnose"], "```", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="实机/仿真只读体检（不发运动指令）")
    parser.add_argument("--ip", required=True, help="实车/仿真 IP；mock 表示本机假 rosbridge")
    parser.add_argument("--port", type=int, default=9090)
    parser.add_argument("--seconds", type=float, default=5.0, help="采样时长")
    parser.add_argument("--scan-topic", default=None, help="激光话题（默认 /scan）")
    parser.add_argument("--odom-topic", default=None, help="里程计话题（默认 /odom）")
    parser.add_argument("--expect-origin", action="store_true", help="要求位姿在原点 ±0.35 m 内")
    parser.add_argument("--json", default=None, help="把完整结果写成 JSON")
    parser.add_argument("--markdown", default=None, help="把摘要写成 Markdown")
    args = parser.parse_args(argv)

    started_at = time.strftime("%Y-%m-%d %H:%M:%S")
    host, port = args.ip, args.port
    mock_server = None
    result: Dict[str, Any] = {
        "started_at": started_at,
        "endpoint": f"{args.ip}:{args.port}",
        "tcp": False,
        "websocket": False,
        "sdk_connected": False,
        "connect_attempts": 0,
        "scan": {"ok": False},
        "odom": {"ok": False},
        "tf": None,
        "sampling": {
            "elapsed_s": 0.0,
            "scan_frames": 0,
            "scan_rate_hz": 0.0,
            "scan_gap_median_s": None,
            "scan_gap_max_s": None,
            "scan_points": 0,
            "scan_valid_points": 0,
            "scan_invalid_points": 0,
            "scan_valid_ratio": None,
            "scan_nearest_m": None,
            "scan_farthest_m": 0.0,
            "scan_bearing_min_rad": None,
            "scan_bearing_max_rad": None,
            "scan_frame_id": None,
            "odom_updates": 0,
            "odom_rate_hz": 0.0,
            "odom_path_length_m": 0.0,
            "pose": None,
        },
        "diagnose": "",
        "ok": False,
    }

    if host.lower() in MOCK_NAMES:
        from robot_io import ensure_sdk

        ensure_sdk()
        from tools.mock_rosbridge import MockRosbridgeServer  # type: ignore

        mock_server = MockRosbridgeServer(port=0, verbose=False).start()
        host, port = "127.0.0.1", mock_server.port
        result["endpoint"] = f"mock（{host}:{port}）"
        print(f"[i] 使用本机 mock：{host}:{port}")

    robot = None
    try:
        result["tcp"] = tcp_check(host, port, 5.0)
        if not result["tcp"]:
            return 1
        result["websocket"] = ws_check(host, port, 5.0)
        if not result["websocket"]:
            return 2

        robot, attempts = connect(host, port, args.scan_topic, args.odom_topic)
        result["connect_attempts"] = attempts
        if robot is None:
            return 3
        result["sdk_connected"] = robot.connected

        first = robot.wait_scan(5.0)
        result["scan"] = {"ok": first is not None}
        if first is None:
            print("[x] 连上了，但 5 秒内没有 /scan。检查激光话题名与驱动节点。")
            return 4

        pose_deadline = time.monotonic() + 5.0
        while robot.pose() is None and time.monotonic() < pose_deadline:
            time.sleep(0.1)
        pose = robot.pose()
        result["odom"] = {"ok": pose is not None}
        if pose is None:
            print("[x] 连上了，但 5 秒内没有 /odom。检查底盘驱动/里程计节点。")
            return 5

        print(f"[i] 采样 {args.seconds:.1f} s（只读，不发速度）...")
        result["sampling"] = sample(robot, args.seconds)
        result["tf"] = check_tf(robot)
        result["diagnose"] = robot.diagnose_text()

        code = verdict(result, args.expect_origin)
        result["ok"] = code == 0
        print()
        print(render_markdown(result))
        if code == 0:
            print("[ok] 体检通过：可以跑导航（先确认场地与急停）。")
        elif code == 6:
            print("[x] 数据质量不达标，见上表。")
        return code
    finally:
        if robot is not None:
            robot.close()
        if mock_server is not None:
            mock_server.stop()
        if args.json:
            path = Path(args.json)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[i] JSON 已写入：{path}")
        if args.markdown:
            path = Path(args.markdown)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(render_markdown(result), encoding="utf-8")
            print(f"[i] Markdown 已写入：{path}")


if __name__ == "__main__":
    raise SystemExit(main())
