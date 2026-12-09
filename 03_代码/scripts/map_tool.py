#!/usr/bin/env python3
"""地图工具：校验 / 规范化 / 预览 ROS 2 栅格地图（YAML + PGM）。

解决新地图常见的三个坑：
1. YAML 的 ``image:`` 与磁盘上的 PGM 文件名不一致（如 ``maze.pgm`` vs ``maze (2).pgm``）；
2. 文件名带空格/括号，脚本和车端都不方便；
3. 课程地图用 ``free_thresh: 0.25``，会把灰色未知区（灰度 205）读成空闲，
   本项目的 GridMap 约定用 ``free_thresh: 0.196`` 保留未知。

用法::

    # 看一眼地图是否可读、尺寸与占比
    python scripts/map_tool.py check "../04_实验/新地图_maze2/maze_2.yaml"

    # 规范化：修 image 字段、改 free_thresh、重命名成 ASCII 文件名
    python scripts/map_tool.py normalize "作业资料/maze (2).yaml" \
        --pgm "作业资料/maze (2).pgm" --out "../04_实验/新地图_maze2" --name maze_2

    # 渲染预览 PNG（检查方向、原点、障碍分布）
    python scripts/map_tool.py render "../04_实验/新地图_maze2/maze_2.yaml" \
        --out "../04_实验/新地图_maze2/maze_2_preview.png"
"""

from __future__ import annotations

import argparse
import math
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ds.grid_map import GridMap, FREE_THRESH, OCCUPIED_THRESH, UNKNOWN  # noqa: E402

DEFAULT_FREE_THRESH = 0.196


def _fields(yaml_path: Path) -> dict:
    """读取 ROS 地图 YAML 的标量字段（优先 PyYAML，缺失时退回手写解析）。"""
    text = yaml_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text) or {}
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items()}
    except Exception:
        pass
    fields = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return fields


def _resolve_pgm(yaml_path: Path, fields: dict, pgm: str | None) -> Path:
    if pgm:
        return Path(pgm).expanduser()
    image = str(fields.get("image", "")).strip()
    if not image:
        raise SystemExit(f"[x] {yaml_path} 缺少 image 字段")
    return (yaml_path.parent / image).resolve()


def cmd_check(args) -> int:
    yaml_path = Path(args.map)
    if not yaml_path.is_file():
        raise SystemExit(f"[x] 找不到地图：{yaml_path}")
    fields = _fields(yaml_path)
    pgm_path = _resolve_pgm(yaml_path, fields, args.pgm)

    print(f"YAML : {yaml_path}")
    print(f"PGM  : {pgm_path}" + ("" if pgm_path.is_file() else "  [缺失！]"))
    if not pgm_path.is_file():
        actual = [p.name for p in yaml_path.parent.glob("*.pgm")]
        print(f"       同目录实际 PGM：{actual}")
        print("       用 --pgm 指定实际文件，或先执行 normalize")
        return 1
    image_field = str(fields.get("image", "")).strip()
    if image_field and Path(image_field).name != pgm_path.name:
        print(f"[!] image 字段 {image_field!r} 与实际文件 {pgm_path.name!r} 不一致")

    free_thresh = float(args.free_thresh)
    with_warn = float(fields.get("free_thresh", free_thresh))
    if with_warn > FREE_THRESH + 1e-9:
        print(
            f"[!] YAML free_thresh={with_warn:g} > {FREE_THRESH}："
            "灰色未知像素会被判成空闲；本工具按 0.196 读取"
        )
    grid = GridMap.load(yaml_path, free_thresh=free_thresh)
    total = grid.width * grid.height
    print(f"尺寸 : {grid.width}x{grid.height} 格 @ {grid.resolution} m/格 "
          f"= {grid.width_m:.2f}m x {grid.height_m:.2f}m")
    print(f"原点 : ({grid.origin_x:g}, {grid.origin_y:g})  "
          f"世界范围 x[{grid.origin_x:g}, {grid.origin_x + grid.width_m:g}] "
          f"y[{grid.origin_y:g}, {grid.origin_y + grid.height_m:g}]")
    unknown = grid.count(UNKNOWN)
    occupied = sum(1 for v in grid.data if v > 0)
    free = total - unknown - occupied
    print(f"占比 : 未知 {unknown / total:.1%} / 空闲 {free / total:.1%} / "
          f"占据 {occupied / total:.1%}")
    # 可用目标点：占据与未知都不可走的保守口径
    blocked = grid.inflated_mask(inflate_m=0.0, unknown_blocked=True)
    walkable = total - sum(blocked)
    print(f"保守可通行（不含未知）: {walkable} 格（{walkable / total:.1%}）")
    return 0


def cmd_normalize(args) -> int:
    src_yaml = Path(args.map)
    fields = _fields(src_yaml)
    src_pgm = _resolve_pgm(src_yaml, fields, args.pgm)
    if not src_pgm.is_file():
        raise SystemExit(f"[x] 找不到 PGM：{src_pgm}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = args.name or "map"
    dst_pgm = out_dir / f"{name}.pgm"
    dst_yaml = out_dir / f"{name}.yaml"

    if not args.force and (dst_pgm.exists() or dst_yaml.exists()):
        raise SystemExit(f"[x] {dst_yaml} 或 {dst_pgm} 已存在，加 --force 才覆盖")

    shutil.copyfile(src_pgm, dst_pgm)

    resolution = float(fields.get("resolution", 0.05))
    origin = fields.get("origin", [0.0, 0.0, 0.0])
    if isinstance(origin, str):
        import re

        nums = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", origin)
        origin = [float(n) for n in nums] + [0.0, 0.0, 0.0]
    origin = [float(v) for v in list(origin)[:3]]
    while len(origin) < 3:
        origin.append(0.0)

    dst_yaml.write_text(
        "image: " + dst_pgm.name + "\n"
        "mode: trinary\n"
        f"resolution: {resolution}\n"
        f"origin: [{origin[0]:g}, {origin[1]:g}, {origin[2]:g}]\n"
        "negate: 0\n"
        f"occupied_thresh: {OCCUPIED_THRESH}\n"
        f"free_thresh: {args.free_thresh}\n",
        encoding="utf-8",
    )
    print(f"[ok] 写出 {dst_yaml}")
    print(f"[ok] 写出 {dst_pgm}")
    return 0


def cmd_render(args) -> int:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap

    grid = GridMap.load(Path(args.map), free_thresh=float(args.free_thresh))
    # -1 -> 灰, 0 -> 白, 1 -> 黑
    palette = {UNKNOWN: 0, 0: 1}
    data = [[palette.get(v, 2) if v <= 0 else 2 for v in grid.data[r * grid.width:(r + 1) * grid.width]]
            for r in range(grid.height)]
    cmap = ListedColormap(["#9e9e9e", "#ffffff", "#111111"])
    fig, ax = plt.subplots(figsize=(max(4, grid.width_m / 2), max(4, grid.height_m / 2)))
    ax.imshow(
        data,
        cmap=cmap,
        vmin=0,
        vmax=2,
        origin="lower",
        extent=[
            grid.origin_x,
            grid.origin_x + grid.width_m,
            grid.origin_y,
            grid.origin_y + grid.height_m,
        ],
    )
    ax.set_xlabel("x (m)")
    ax.set_ylabel("y (m)")
    ax.set_title(f"{Path(args.map).name}  {grid.width}x{grid.height} @ {grid.resolution} m")
    ax.grid(True, color="#bbbbbb", linewidth=0.4, alpha=0.6)
    fig.tight_layout()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=args.dpi)
    print(f"[ok] 预览图 {out}（灰色=未知，黑=占据，白=空闲）")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ROS 2 栅格地图校验/规范化/预览")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="读取并报告尺寸、原点、占比")
    p_check.add_argument("map", help="YAML 路径")
    p_check.add_argument("--pgm", default=None, help="YAML 的 image 字段不对时，直接指定 PGM")
    p_check.add_argument("--free-thresh", type=float, default=DEFAULT_FREE_THRESH)
    p_check.set_defaults(func=cmd_check)

    p_norm = sub.add_parser("normalize", help="复制成 ASCII 命名的 YAML+PGM 并修正字段")
    p_norm.add_argument("map", help="源 YAML 路径")
    p_norm.add_argument("--pgm", default=None, help="源 PGM 路径（image 字段不对时必填）")
    p_norm.add_argument("--out", required=True, help="输出目录")
    p_norm.add_argument("--name", default="map", help="输出文件名（不含扩展名）")
    p_norm.add_argument("--free-thresh", type=float, default=DEFAULT_FREE_THRESH)
    p_norm.add_argument("--force", action="store_true", help="允许覆盖已有文件")
    p_norm.set_defaults(func=cmd_normalize)

    p_render = sub.add_parser("render", help="渲染预览 PNG")
    p_render.add_argument("map", help="YAML 路径")
    p_render.add_argument("--out", required=True, help="输出 PNG 路径")
    p_render.add_argument("--free-thresh", type=float, default=DEFAULT_FREE_THRESH)
    p_render.add_argument("--dpi", type=int, default=120)
    p_render.set_defaults(func=cmd_render)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
