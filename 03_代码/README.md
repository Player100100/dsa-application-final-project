# 代码目录

```text
03_代码/
├── robot_io.py           # 唯一接触厂商 SDK 的适配层；支持 mock / 真车
├── ds/                   # 交付本体：纯标准库数据结构与算法
│   ├── ring_buffer.py    # 线性表：定长环形缓冲
│   ├── grid_map.py       # 数组：占据栅格 + YAML/PGM 读写
│   ├── mapping.py        # 激光 → 栅格（Bresenham 射线）
│   ├── kdtree.py         # 树：KNN / 半径查询 / 欧氏聚类
│   ├── astar.py          # 图：Dijkstra / A*
│   └── cluster_tracker.py # 树/动态：跨帧簇跟踪与动态障碍判定
├── demo/
│   ├── nav_demo.py       # 端到端：建图 → A* → 10 Hz 跟随
│   ├── bench.py          # 性能基准（合成数据，可复现）
│   ├── bench_real_map.py # 真实 live map 上的 A* vs Dijkstra
│   └── bench_cluster_real.py # 真实点云上的聚类参数扫描
├── tests/                # 57 个 unittest 用例（40 核心 + 17 工具）
└── scripts/
    ├── deploy_real.ps1   # 一键部署到实车：环境 + 单测 + 只读体检 + 可选导航
    ├── deploy_console.py # 交互式菜单（可打包成 exe，双击即用）
    ├── build_exe.ps1     # 用 PyInstaller 把 deploy_console.py 打成单文件 exe
    ├── probe_real.py     # 实车只读体检（速率/点云有效率/TF，不发运动指令）
    ├── estop.py          # 补发一帧零速（现场急停/脚本强杀后兜底）
    ├── map_tool.py       # 地图校验 / 规范化 / 预览（新地图适配）
    ├── flash_map.ps1     # 把 YAML+PGM 烧录到真车地图目录（默认 dry-run）
    ├── flash_map_ui.py   # 烧录图形界面（tkinter，封装 flash_map.ps1）
    ├── setup_env.ps1     # 建 .venv 并安装 SDK
    ├── run_checks.ps1    # 单测 + 基准 + mock 导航冒烟
    ├── check_sim.py      # 仿真/真车链路预检：TCP → WebSocket → SDK → 首帧
    ├── find_vm_ip.py     # 从 VMware DHCP 租约查 NAT 虚拟机的 IP
    ├── start_sim_vm.ps1  # 启动仿真 VM 并等租约出 IP
    ├── start_sim_stack.ps1 # 一键启动 VM + Gazebo + rosbridge（-Ideal/-Empty/-Maze1/-Maze1Stress/-Stop）
    └── vm/               # 虚拟机侧脚本（sim_*.sh、bridge、stop、run_stack）
```

## 运行

在 `03_代码/` 下：

```powershell
..\.venv\Scripts\python -m unittest discover -s tests -t . -v
..\.venv\Scripts\python demo\bench.py --save
..\.venv\Scripts\python demo\nav_demo.py --ip mock --goal 2.0 2.0 --duration 40
```

没有 `.venv` 时：`python` 也能跑单测与基准（零依赖）；`nav_demo` 需要
`roslibpy`（mock 也要）。

`nav_demo.py --goal X Y` 的 X/Y 是**车体系偏移**（+x 车头、+y 车左，米），
按起始航向旋转到 odom，不是 odom 绝对坐标；建图窗口以起始位姿为中心，半径
默认 5 m，并会**自动覆盖目标偏移**（跑 10 m 时自动扩到 ±10.5 m；单次上限约
11.5 m，更远请分段）。mock/仿真从 (0,0,0) 起步，因此上面的
`--goal 2.0 2.0` 与旧的绝对坐标写法等价。

## 新地图适配与烧录

老师给的新地图放在 `04_实验/新地图_maze2/`（`maze_2.yaml/pgm`，16.00 × 15.75 m）。
先用 `map_tool.py` 校验/预览，再决定是否烧到真车：

```powershell
# 校验（尺寸、原点、未知/空闲/占据占比）
..\.venv\Scripts\python scripts\map_tool.py check "..\04_实验\新地图_maze2\maze_2.yaml"

# 烧录到车端 /var/lib/rosmaster/maps（默认只预演，加 -Apply 才写盘）
powershell -ExecutionPolicy Bypass -File scripts\flash_map.ps1 `
    -Map ..\04_实验\新地图_maze2\maze_2.yaml -Ip <车IP>
powershell -ExecutionPolicy Bypass -File scripts\flash_map.ps1 `
    -Map ..\04_实验\新地图_maze2\maze_2.yaml -Ip <车IP> -Apply
```

现场不想记命令，可以开图形界面（选 YAML、填车 IP，默认只预演）：

```powershell
..\.venv\Scripts\python scripts\flash_map_ui.py
```

- “预演”只检查并显示计划，“烧录到真车”会二次确认后才加 `-Apply`；
- 烧录在新控制台里执行，ssh/sudo 提示的密码在控制台窗口输入；
- 勾选“覆盖”才传 `-Force`（脚本会先备份车端旧文件）；
- 日志在 `%TEMP%\dsa_flash_ui\`，界面右侧同步显示。

打包成 exe：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1 `
    -Name dsa-flash -Entry flash_map_ui.py -Windowed
```

细节与基准数据见 [新地图说明](../04_实验/新地图_maze2/README.md)。

## 实机部署与调试

车到手后，在 `03_代码/` 下一条命令完成“建环境 → 全部单测 → 只读体检 → 报告”：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip <车IP>
```

默认**不发运动指令**。确认场地安全后再加 `-Drive`：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip <车IP> -Drive -Goal "1.5 0"
```

- 产物在 `04_实验/实机部署/<时间戳>_<IP>/`：`部署报告.md`、`deploy.log`、
  `probe.json/md`、`trace.csv`、地图；
- 单项工具：`scripts\probe_real.py --ip <IP>`（只读体检）、
  `scripts\estop.py --ip <IP>`（补发零速）；
- 实验室不能上外网时，先在有网机器 `pip download` 到目录，再加
  `-Wheelhouse <目录>`；
- 实车与仿真用不同 IP；实车启动前 `nav_demo` 会停 3 秒提示。

### 交互式控制台 / exe

不想记命令时用菜单：

```powershell
..\.venv\Scripts\python scripts\deploy_console.py
```

打包成单文件 exe（约 8 MB，双击即用）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
# 产物：03_代码\dist\dsa-deploy.exe
```

菜单含：环境部署、全部单测、只读体检、导航（需输入 `MOVE` 确认）、急停、
查看最近报告、打开日志目录。exe 只是外壳，**不打包 .venv/SDK**，运行时仍需
项目目录与 PowerShell；exe 放在 `03_代码\dist\`、项目根目录或 `03_代码\` 都能
自动定位，也可用 `--root <项目根目录>` 指定。

## 编码约定

- 核心算法只用标准库；类型注解写全；docstring 用中文并注明复杂度；
- 一个文件一个主题；`ds/` 不 import `robot_io`；
- 新算法先补单测，再接到 demo；
- 失败要显式：A* 返回 `PathResult(reason=...)`，不要静默返回空路径。

## 验证基线（2026-11-26 旧环境 + 2026-12-09 本机仿真）

| 项 | 结果 |
|---|---|
| 单测 | 40/40 通过 |
| A* vs Dijkstra（合成，160²，18% 障碍） | 34.0 ms / 86.4 ms；展开节点 31.9% |
| A* vs Dijkstra（真实 live map，10 张） | 41 / 566 节点；0.3 / 2.3 ms；代价一致 |
| KNN（5000 点，200 查询） | 8.8 ms vs 973.3 ms（111.0×） |
| 聚类（1200 点） | 84.5 ms vs 122.7 ms（1.5×，见规格说明） |
| mock 导航 | (2,2) 16.1 s；(2.7,0) 13.4 s；(−2,−2) 15.8 s，均到达 |
| 仿真链路（旧环境 2026-11-26） | `check_sim --ip 192.168.150.131` 全通（TCP→101→/scan→tf） |
| 仿真链路（本机 2026-12-09） | `check_sim --ip 192.168.217.128` 全通；ideal (1.5,0) **8.2 s** 到达，剩余 0.29 m |
| 仿真基线（maze_1, ideal） | 3 目标 × 5 次 **15/15**：2.08 / 5.76 / 12.30 s |
| 仿真基线（maze_1, stress） | 3 目标 × 5 次 **15/15**：2.10 / 5.86 / 12.98 s |
| maze_3 窄口 | ideal/GT 都卡在 (0.4,0.34)；几何不可通行，作对照 |
| 目标集 | 用 (1.5,0)/(1,2)/(0,2)；**(2,2) 实际是墙** |
| 仿真话题 | `/scan` 7.18 Hz（physical）、`/odom` 9.77 Hz、`/imu` ~9.9 Hz |
| 主循环耗时 | 建图 4.3 ms + 聚类 ~15 ms，10 Hz 有余量 |

详细日志：[2026-11-25 mock](../04_实验/2026-11-25_环境与mock导航.md)、[2026-11-26 M1 修复](../04_实验/2026-11-26_M1控制修复与复测.md)
