# 2026-12-09 · dsa-deploy.exe 只读体检（mock + 真车 192.168.50.244）

> 摘要：`03_代码/dist/dsa-deploy.exe` 启动、项目定位、菜单与报告落盘均正常；菜单 3 对 mock 和真车 `192.168.50.244` 的只读体检都通过，未发前进/转向指令。体检期间真车在持续运动，已定位到 rosbridge 客户端 `192.168.50.145` 在发布 `/cmd_vel`；另有 `/scan` 仅 7.2–7.4 Hz、默认 IP 失效、控制台不校验 IP 等问题。

- **日期**：2026-12-09
- **目的**：确认 exe 可双击使用；用菜单 3 做只读体检并记录报错。
- **环境**：Windows 11；Python 3.13.17（项目 `.venv`）；rosmaster SDK 0.3.0；真车 `192.168.50.244:9090`（SSH 用户 `pi`，密钥 `~/.ssh/rmsim_ed25519`）。
- **数据性质**：真车（另有 mock 对照）。

---

## 1. 对象与配置

| 项 | 值 |
|---|---|
| exe | `03_代码/dist/dsa-deploy.exe` |
| 大小 / 时间 | 7,700,072 B / 2026-12-09 16:28:57 |
| SHA256 | `4833cd19ab5270546185553f513daa538f036c7b81832b1fe27c34759e574462` |
| PE | PE32+ x86-64，console，7 sections |
| 打包 | PyInstaller onefile（`build/dsa-deploy.spec`，`upx=True`） |
| 入口 | `scripts/deploy_console.py` |
| 体检参数 | `-Ip 192.168.50.244 -SkipSetup -SkipTests -ProbeSeconds 5` |
| 运动指令 | 无（`RobotIO.close()` 按设计补发一帧零速） |

## 2. 命令

```bash
# 启动/菜单（从与项目无关的 cwd 运行，验证 exe 自定位）
./dist/dsa-deploy.exe --help
printf '0\n' | ./dist/dsa-deploy.exe

# 菜单 3：mock 对照
printf '3\nmock\n2\n0\n' | ./dist/dsa-deploy.exe

# 菜单 3：真车只读体检
printf '3\n192.168.50.244\n5\n0\n' | ./dist/dsa-deploy.exe
```

只读观察 `/cmd_vel` 用 roslibpy 直接订阅（不建 RobotIO、不发零速帧）：

```python
client = roslibpy.Ros(host="192.168.50.244", port=9090)
client.run()
roslibpy.Topic(client, "/cmd_vel", "geometry_msgs/msg/Twist").subscribe(print)
```

## 3. 原始结果

### 3.1 exe 启动

- `--help` 退出码 0；`0` 退出退出码 0。
- 在 `C:\Users\18640` 下运行也能定位到 `...\dsa-application-final-project`，说明 `sys.executable` 回退有效。
- 菜单里的 Python 指向项目 `.venv\Scripts\python.exe`。

### 3.2 mock（16:38:57–16:39:01）

```text
TCP ✅ / WebSocket 101 ✅ / SDK ✅（第 1 次）
/scan：20 帧，9.96 Hz，帧间隔中位 0.103 s；1080 点，有效 1012（0.937），最近 1.167 m
/odom：21 次，10.46 Hz，位移 0.0 m；位姿 {x:0, y:0, yaw:0}
TF laser_link：yaw 3.1416，安装 (0.043, 0.000)
结论：通过
```

### 3.3 真车（16:39:29–16:39:35）

```text
TCP 192.168.50.244:9090 ✅ / WebSocket 101 ✅ / SDK ✅（第 1 次）
/scan：36 帧，7.2 Hz，帧间隔中位 0.135 s，最大 0.166 s
/scan 点云：1080 点，有效 921（0.853），最近 0.742 m，最远 9.872 m
/odom：51 次，10.2 Hz，位移 0.92 m
位姿：{x:-0.386, y:19.91, yaw:-2.027}
TF laser_link：yaw 3.1416，安装 (0.0435, 0.0001)，延迟 9.1 ms
SDK 诊断：/imu/data 约 9.99 Hz；/cmd_vel 本客户端已发 0 帧
结论：通过
```

### 3.4 运动来源（16:40–16:41）

只读复采 4 s，位姿从 `(-1.858, 18.512, -1.792)` 变到 `(-1.680, 17.835, -1.269)`，
位移约 0.70 m（≈0.18 m/s）。

订阅 `/cmd_vel` 看到外部持续发布：

```text
CMD linear=(0.200,0,0) angular=(0,0,0)     # 直行约 1.5 s
CMD linear=(0,0,0)     angular=(0,0,1.000) # 左转约 1.5 s
CMD linear=(0.200,0,0) angular=(0,0,0)     # 再直行
```

车端只读查询：

```text
ros2 topic info /cmd_vel -v
  Publisher count: 1，节点 rosbridge_websocket
  Subscription count: 1，节点 driver_node
ros2 node list  → 只有 base_node / driver_node / imu_filter / robot_state_publisher /
                  rosapi / rosbridge_websocket / sllidar_node / tf_lookup_service
ss -tnp | grep :9090 → ESTAB 192.168.50.244:9090 ← 192.168.50.145:54807
```

本机 IP 为 `192.168.50.153`，且本机没有 `python.exe` 进程 → **不是本机发的**。

## 4. 表格

| 指标 | mock | 真车 | 期望 | 判断 |
|---|---:|---:|---:|---|
| /scan 帧率 | 9.96 Hz | 7.2–7.4 Hz | ~10 Hz | 真车偏低 |
| /scan 有效率 | 93.7% | 85.3% | — | 可用 |
| /odom 帧率 | 10.46 Hz | 10.2 Hz | ~10 Hz | 正常 |
| 体检时位移 | 0.0 m | 0.92 m / 5 s | 0 | **异常（外部驱动）** |
| TF 偏航 | 3.1416 | 3.1416 | ≈π（倒装） | 正常 |

## 5. 观察与归因

- **外部 `/cmd_vel`（重要）**：车端唯一发布者是 `rosbridge_websocket`，对应客户端
  `192.168.50.145`。速度 0.2 m/s、角速度上限 1.0 rad/s，与本项目 `nav_demo`
  的控制特征一致（默认 0.18 m/s，`wz` 限幅 ±1.0），疑似另一台机器在跑导航/演示。
  若不在计划内，请先在 `.145` 上停掉客户端；一帧急停会被外部发布覆盖，
  `estop.py` 对这种情况无效。
- **/scan 7.2–7.4 Hz**：低于 mock 的 9.96 Hz。可能是 Wi-Fi/rosbridge 传输、雷达
  自身降频或运动中的丢帧；体检的 `verdict()` 只判有无数据，不判帧率，所以仍“通过”。
- **IP 输入未校验**：16:37:04 曾用菜单 3 输入 `/scan` 作为 IP，控制台原样传给
  `deploy_real.ps1 -Ip /scan`，生成 `2026-12-09_163704__scan`，TCP 失败、退出码 1。
  建议在 `deploy_console.py` 的 `pick_ip()` 里拒绝以 `/` 开头或含空格的输入。
- **默认 IP 失效**：控制台默认 `192.168.244.131` 已连不上；当前真车是
  `192.168.50.244`。直接回车会得到退出码 1。
- **位姿不在原点**：`(-0.386, 19.91)`。菜单 3 未传 `-ExpectOrigin`，所以不报错；
  正式采数前应归位或重启底盘。
- **exe 本身**：启动、路径回退、菜单、PowerShell 调用、probe.json/md 落盘均正常，
  未发现崩溃。`--help` 的中文在 UTF-8 终端（Git Bash/VS Code）会乱码，因为
  argparse 在 `enable_utf8_console()` 之前输出；Windows 传统控制台（GBK）正常，
  属低优先级问题。
- **SSH**：车端 `pi@192.168.50.244` 可用同一密钥只读登录；`yahboom`/`ros`/`rmsim`
  用户被拒。

## 6. 结论

- 可复现的事实：exe 菜单 3 两次（mock、真车）均退出码 0；真车链路、传感器、TF 可用。
- 尚不确定：`192.168.50.145` 上的控制程序是否为本组有意运行；`/scan` 降频的原因
  需停车后复测。
- 对报告的意义：真车只读链路已打通，可作为 M4-1 的入口证据；但“体检通过”不代表
  车静止，正式采数前必须先确认没有第三方控制。

## 7. 下一步

- [ ] 确认/停止 `192.168.50.145` 的 `/cmd_vel` 发布者（如非本组）。
- [ ] 车静止、归位后复跑 `-ProbeSeconds 10`，复测 `/scan` 帧率。
- [ ] 通过后再做短目标：`-Drive -Goal "0.5 0" -Duration 40 -Speed 0.10 -ExpectOrigin`。

## 8. 报错修复与复验（16:50）

- **确认运动来源**：用户说明当时是**别人**在给车发数据，与 `ss` 看到的
  `192.168.50.145` 客户端一致；不是本机/exe。该时段体检数据按“车被他人驱动”解读。
- **修复**（`03_代码/scripts/deploy_console.py`）：
  - 新增 `is_valid_host()` / `ask_ip()`：拒绝 `/scan`、`host:port`、路径与空格，
    非法输入原地重问；`/scan` 不再被当成 IP 传给 `deploy_real.ps1`。
  - 默认车 IP 改为 `192.168.50.244`，可用环境变量 `DSA_CAR_IP` 覆盖。
  - `enable_utf8_console()` 提前到 argparse 之前，`--help` 中文在 UTF-8 终端不再乱码。
  - 统一 `MOCK_NAMES` 常量。
- **测试**：新增 `tests/test_deploy_console.py` 7 个用例；全套 **64/64 通过**；
  mock 导航 `--goal 2.0 2.0` **16.6 s 到达**（退出码 0）。
- **重打包**：`dsa-deploy.exe` 7,699,881 B，SHA256
  `a449e2001a1f8eaea6ddceb26059f1a96d8979d51b3b9d5a0f13e8a7e038f629`；
  旧版备份 `dist/dsa-deploy.exe.bak-20261209-1650`。
- **复验**：`--help` 中文正常；菜单 3 输入 `/scan` 被拒绝并重问；改填 `mock` 后
  1 s 体检通过（`04_实验/实机部署/2026-12-09_164510_mock/`）。
- **未改**：`/scan` 7.2 Hz、位姿原点检查、外部控制处理；`flash_map_ui.py` 的默认 IP
  仍是旧值（`192.168.244.131`），待确认后单独处理。
