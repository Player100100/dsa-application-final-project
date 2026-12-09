# 新地图 maze_2（2026-12-09）

老师提供的新地图，原始文件为 `作业资料/maze (2).yaml` + `maze (2).pgm`，已规范化后放入本目录，用于静态地图规划与真车地图烧录。

## 1. 规范化做了什么

| 问题 | 原文件 | 处理 |
| --- | --- | --- |
| YAML 的 `image` 写成 `maze.pgm`，实际文件名叫 `maze (2).pgm` | 加载会报找不到 PGM | YAML 改为 `image: maze_2.pgm` |
| 文件名带空格和括号 | SCP/脚本/车端都不方便 | 统一为 ASCII 名 `maze_2` |
| `free_thresh: 0.25` | 灰度 205 的未知区（占 64%）会被读成空闲 | 改为 `0.196`，保留未知 |
| 其余字段 | — | `resolution`、`origin`、`occupied_thresh` 原样保留 |

原始文件未改动，仍在 `作业资料/`。

## 2. 地图信息

- 尺寸：320 × 315 格，分辨率 0.05 m/格 → **16.00 m × 15.75 m**
- 原点：`(-1.31, -6.71)`；世界范围 `x[-1.31, 14.69]`、`y[-6.71, 9.04]`
- 占比：未知 64.1% / 空闲 30.3% / 占据 5.7%
- 预览：[maze_2_preview.png](maze_2_preview.png)（灰=未知，黑=占据，白=空闲）

这是 SLAM 建出来的真实场地地图，中间有一道横墙，右下角有一条向外的走廊，不是合成迷宫。

## 3. 复现命令

```powershell
cd 03_代码

# 规范化（一次性；--force 才覆盖）
..\.venv\Scripts\python scripts\map_tool.py normalize `
    "..\..\作业资料\maze (2).yaml" --pgm "..\..\作业资料\maze (2).pgm" `
    --out "..\04_实验\新地图_maze2" --name maze_2

# 校验 / 预览
..\.venv\Scripts\python scripts\map_tool.py check "..\04_实验\新地图_maze2\maze_2.yaml"
..\.venv\Scripts\python scripts\map_tool.py render "..\04_实验\新地图_maze2\maze_2.yaml" `
    --out "..\04_实验\新地图_maze2\maze_2_preview.png"

# 静态地图上的 A* vs Dijkstra
..\.venv\Scripts\python demo\bench_real_map.py `
    --maps "..\04_实验\新地图_maze2\maze_2.yaml" `
    --start 0 0 --goal 9 0 --inflate 0.15 --repeat 3
```

## 4. 结果（2026-12-09，本机 Python 3.13 / 标准库实现）

起点 `(0, 0)`、终点 `(9, 0)`、膨胀 0.15 m、取 3 次中位数：

| 地图 | 路径长度 | A* 展开 | Dijkstra 展开 | A* 耗时 | Dijkstra 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| maze_2 | 9.00 m | 181 | 10547 | 1.1 ms | 33.2 ms |

A* 展开节点是 Dijkstra 的 1.7%，路径代价一致。

## 5. 烧录到真车

```powershell
# 先预演（只连车检查，不写盘）
powershell -ExecutionPolicy Bypass -File scripts\flash_map.ps1 `
    -Map ..\04_实验\新地图_maze2\maze_2.yaml -Ip <车IP>

# 确认后烧录
powershell -ExecutionPolicy Bypass -File scripts\flash_map.ps1 `
    -Map ..\04_实验\新地图_maze2\maze_2.yaml -Ip <车IP> -Apply
```

默认写入车端 `/var/lib/rosmaster/maps/`（容器内 `/root/slam/maps`），可用 `-RemoteDir` 改。脚本会先校验、覆盖前备份、写完比对 SHA256。

## 6. 限制

- 只有静态地图，没有对应的 Gazebo world，**不能在课程仿真器里直接加载这个场地**；仿真里仍用内置 maze_1 等。
- `unknown` 占 64%，静态规划默认把未知当可通行（`bench_real_map.py` 的默认口径）；真车导航仍由 `nav_demo.py` 现场建图，不直接吃这张静态图。
