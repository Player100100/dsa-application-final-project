#!/usr/bin/env python3
"""地图烧录图形界面（tkinter）：把 scripts/flash_map.ps1 包成窗口。

功能
----
- 选择地图 YAML（自动找同名 PGM，显示栅格尺寸）；
- 填车端 IP / 用户 / 端口 / 私钥 / 远程目录；
- 预演（默认，不写车）与烧录（``-Apply``，二次确认）；
- 在新控制台执行，界面通过 ``Start-Transcript`` 同步显示日志。

安全约定
--------
- 默认动作是“预演”；烧录必须经过确认对话框；
- 不保存、不显示车端密码，密码由新控制台里的 ssh/sudo 提示输入；
- 只有勾选“覆盖”才会传 ``-Force``，脚本会先备份车端旧文件。

用法::

    python scripts\\flash_map_ui.py
    python scripts\\flash_map_ui.py --root <项目根目录>
"""

from __future__ import annotations

import argparse
import codecs
import ctypes
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import List, Optional, Sequence, Tuple

APP_NAME = "地图烧录工具"
DEFAULT_IP = "192.168.244.131"
DEFAULT_USER = "pi"
DEFAULT_PORT = "22"
DEFAULT_REMOTE_DIR = "/var/lib/rosmaster/maps"
ASCII_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


# ---------------------------------------------------------------- 环境探测
def _is_code_root(path: Path) -> bool:
    return (path / "scripts" / "flash_map.ps1").is_file()


def find_code_root(explicit: Optional[str] = None) -> Optional[Path]:
    """找 ``03_代码`` 目录：支持 cwd、exe 所在目录、显式路径。"""
    if explicit:
        p = Path(explicit).expanduser()
        try:
            p = p.resolve()
        except OSError:
            return None
        if _is_code_root(p):
            return p
        if _is_code_root(p / "03_代码"):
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
            if _is_code_root(p / "03_代码"):
                return p / "03_代码"
    return None


def find_powershell() -> Optional[str]:
    for name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    return None


def enable_dpi_awareness() -> None:
    """Windows 高分屏下避免界面发虚。"""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001 - 老系统没有 shcore，忽略即可
        pass


# ---------------------------------------------------------------- 地图校验
def _yaml_scalar(text: str, key: str) -> Optional[str]:
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        if name.strip() == key:
            return value.strip().strip("\"'")
    return None


def read_pgm_header(path: Path) -> Tuple[int, int]:
    """读 P5 PGM 的宽高（不加载像素）。"""
    with open(path, "rb") as fp:
        magic = fp.readline().strip()
        if magic != b"P5":
            raise ValueError(f"不是 P5 PGM（magic={magic!r}）")
        line = fp.readline()
        while line.startswith(b"#"):
            line = fp.readline()
        width, height = (int(v) for v in line.split()[:2])
    return width, height


def inspect_map(yaml_path: str) -> Tuple[List[str], str]:
    """返回 ``(错误列表, 摘要)``；摘要为空表示没读到有效地图。"""
    errors: List[str] = []
    path = Path(yaml_path)
    if not yaml_path.strip():
        return ["请先选择地图 YAML"], ""
    if not path.is_file():
        return [f"找不到 YAML 文件：{yaml_path}"], ""
    if path.suffix.lower() not in (".yaml", ".yml"):
        errors.append("地图文件必须是 .yaml 或 .yml")

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return [f"读取 YAML 失败：{error}"], ""

    image = _yaml_scalar(text, "image")
    if not image:
        errors.append("YAML 缺少 image 字段")
        return errors, ""

    pgm = path.parent / image
    if not pgm.is_file():
        errors.append(f"YAML 指向的 PGM 不存在：{pgm}")
        return errors, ""
    if path.stem != pgm.stem:
        errors.append(f"YAML/PGM 主文件名不一致：{path.stem} vs {pgm.stem}")
    if not ASCII_NAME.match(path.stem):
        errors.append(
            f"地图名“{path.stem}”含非 ASCII/特殊字符，"
            "先用 map_tool.py normalize 改成 ASCII 名"
        )

    summary = f"{path.name} → {pgm.name}"
    resolution = _yaml_scalar(text, "resolution") or "0.05"
    try:
        width, height = read_pgm_header(pgm)
        res = float(resolution)
        summary += (
            f"｜{width}×{height} 格 @ {res:g} m/格"
            f" ≈ {width * res:.2f}×{height * res:.2f} m"
        )
    except (OSError, ValueError) as error:
        errors.append(f"读取 PGM 头失败：{error}")
    return errors, summary


def validate_inputs(
    map_path: str,
    ip: str,
    user: str,
    port: str,
    key: str,
    remote_dir: str,
) -> List[str]:
    """校验所有输入，返回错误列表（空列表表示可执行）。"""
    errors, _ = inspect_map(map_path)

    ip = ip.strip()
    user = user.strip()
    remote_dir = remote_dir.strip()
    key = key.strip()

    if not ip:
        errors.append("车 IP 不能为空")
    elif any(ch.isspace() for ch in ip):
        errors.append("车 IP 不能包含空格")

    if not user:
        errors.append("用户名不能为空")
    elif any(ch.isspace() for ch in user):
        errors.append("用户名不能包含空格")

    try:
        port_num = int(port)
        if not 1 <= port_num <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("端口必须是 1–65535 的整数")

    if key and not Path(key).expanduser().is_file():
        errors.append(f"私钥文件不存在：{key}")

    if not remote_dir.startswith("/"):
        errors.append("远程目录必须是车端绝对路径（以 / 开头）")

    return errors


# ---------------------------------------------------------------- 命令组装
def build_flash_args(
    map_path: str,
    ip: str,
    user: str,
    port: str,
    key: str,
    remote_dir: str,
    apply: bool,
    force: bool,
) -> List[str]:
    args = [
        "-Map", map_path,
        "-Ip", ip.strip(),
        "-User", user.strip(),
        "-Port", str(int(port)),
    ]
    if key.strip():
        args += ["-Key", key.strip()]
    if remote_dir.strip():
        args += ["-RemoteDir", remote_dir.strip()]
    if force:
        args.append("-Force")
    if apply:
        args.append("-Apply")
    return args


def build_flash_cmd(ps: str, script: Path, args: Sequence[str]) -> List[str]:
    return [
        ps,
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
        *args,
    ]


def format_command(ps: str, script: Path, args: Sequence[str]) -> str:
    def quote(value: str) -> str:
        return f'"{value}"' if " " in value else value

    return " ".join(
        quote(str(part))
        for part in [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, *args]
    )


def ps_quote(value: str) -> str:
    """PowerShell 单引号字符串；内部单引号用两个表示。"""
    return "'" + str(value).replace("'", "''") + "'"


def build_console_command(
    ps: str,
    script: Path,
    args: Sequence[str],
    log_path: Path,
) -> List[str]:
    """构造“新控制台 + Start-Transcript 日志”的 PowerShell 命令。

    新控制台是必要的：ssh 的密码提示和 sudo 提示都需要可交互终端。
    """
    parts: List[str] = []
    i = 0
    while i < len(args):
        token = args[i]
        if token in ("-Apply", "-Force"):
            parts.append(token)
            i += 1
        elif i + 1 < len(args):
            parts.append(f"{token} {ps_quote(args[i + 1])}")
            i += 2
        else:
            parts.append(ps_quote(token))
            i += 1

    inner = (
        "$ErrorActionPreference='Continue'; "
        f"Start-Transcript -Path {ps_quote(str(log_path))} -Append | Out-Null; "
        f"try {{ & {ps_quote(str(script))} {' '.join(parts)} }} "
        "finally { try { Stop-Transcript | Out-Null } catch {} }"
    )
    return [
        ps,
        "-NoLogo",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        inner,
    ]


def decode_log(data: bytes) -> str:
    """兼容 Windows PowerShell 的 UTF-16 与 PowerShell 7 的 UTF-8 转录。"""
    if not data:
        return ""
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16", errors="replace")
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig", errors="replace")
    for encoding in ("utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- 图形界面
class FlashApp:
    def __init__(self, root: tk.Tk, code_root: Path) -> None:
        self.root = root
        self.code_root = code_root
        self.project_root = code_root.parent
        self.script = code_root / "scripts" / "flash_map.ps1"
        self._proc: Optional[subprocess.Popen] = None
        self._queue: "queue.Queue[int]" = queue.Queue()
        self._running = False
        self._stopping = False
        self._last_mode = ""
        self._log_path: Optional[Path] = None
        self._log_header = ""
        self._log_cache = ""

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ 界面
    def _build_ui(self) -> None:
        self.root.title(f"{APP_NAME} · {self.project_root.name}")
        self.root.geometry("980x760")
        self.root.minsize(820, 620)
        try:
            # 带空格的字体名必须用花括号包起来，否则 Tk 会把 "YaHei" 当字号。
            self.root.option_add("*Font", "{Microsoft YaHei UI} 10")
        except Exception:  # noqa: BLE001
            pass

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(4, weight=1)

        # 1. 地图
        map_box = ttk.LabelFrame(main, text="1. 地图文件", padding=10)
        map_box.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        map_box.columnconfigure(1, weight=1)
        ttk.Label(map_box, text="YAML：").grid(row=0, column=0, sticky="w")
        self.map_var = tk.StringVar()
        ttk.Entry(map_box, textvariable=self.map_var).grid(
            row=0, column=1, sticky="ew", padx=6
        )
        ttk.Button(map_box, text="浏览…", command=self._browse_map).grid(
            row=0, column=2, sticky="e"
        )
        self.map_info = ttk.Label(
            map_box, text="尚未选择地图", foreground="#666", wraplength=820
        )
        self.map_info.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.map_var.trace_add("write", lambda *_: self._refresh_map_info())

        # 2. 车端连接
        vehicle = ttk.LabelFrame(main, text="2. 车端连接", padding=10)
        vehicle.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        vehicle.columnconfigure(1, weight=1)
        vehicle.columnconfigure(4, weight=1)

        self.ip_var = tk.StringVar(value=DEFAULT_IP)
        self.user_var = tk.StringVar(value=DEFAULT_USER)
        self.port_var = tk.StringVar(value=DEFAULT_PORT)
        self.key_var = tk.StringVar()

        ttk.Label(vehicle, text="车 IP：").grid(row=0, column=0, sticky="w")
        ttk.Entry(vehicle, textvariable=self.ip_var).grid(
            row=0, column=1, sticky="ew", padx=(0, 14)
        )
        ttk.Label(vehicle, text="用户：").grid(row=0, column=2, sticky="w")
        ttk.Entry(vehicle, textvariable=self.user_var, width=12).grid(
            row=0, column=3, sticky="w", padx=(0, 14)
        )
        ttk.Label(vehicle, text="端口：").grid(row=0, column=4, sticky="w")
        ttk.Entry(vehicle, textvariable=self.port_var, width=8).grid(
            row=0, column=5, sticky="w"
        )

        ttk.Label(vehicle, text="私钥：").grid(
            row=1, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Entry(vehicle, textvariable=self.key_var).grid(
            row=1, column=1, columnspan=4, sticky="ew", padx=(0, 6), pady=(8, 0)
        )
        ttk.Button(vehicle, text="选择…", command=self._browse_key).grid(
            row=1, column=5, sticky="w", pady=(8, 0)
        )

        self.remote_var = tk.StringVar(value=DEFAULT_REMOTE_DIR)
        ttk.Label(vehicle, text="远程目录：").grid(
            row=2, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Entry(vehicle, textvariable=self.remote_var).grid(
            row=2, column=1, columnspan=5, sticky="ew", pady=(8, 0)
        )

        # 3. 选项
        options = ttk.Frame(main)
        options.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.force_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            options,
            text="覆盖车端同名文件（-Force，会先自动备份）",
            variable=self.force_var,
        ).pack(side="left")
        ttk.Label(
            options,
            text="   默认只预演，不写车。",
            foreground="#666",
        ).pack(side="left")

        # 4. 操作按钮
        bar = ttk.Frame(main)
        bar.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        self.preview_btn = ttk.Button(
            bar, text="预演（只检查）", command=lambda: self._start(apply=False)
        )
        self.preview_btn.pack(side="left")
        self.apply_btn = ttk.Button(
            bar, text="烧录到真车（-Apply）", command=lambda: self._start(apply=True)
        )
        self.apply_btn.pack(side="left", padx=(8, 0))
        self.stop_btn = ttk.Button(
            bar, text="中止", command=self._stop, state="disabled"
        )
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="复制命令", command=self._copy_command).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(bar, text="打开日志目录", command=self._open_log_dir).pack(
            side="left", padx=(8, 0)
        )

        # 5. 日志
        log_box = ttk.LabelFrame(main, text="运行日志", padding=6)
        log_box.grid(row=4, column=0, sticky="nsew", pady=(0, 6))
        log_box.rowconfigure(0, weight=1)
        log_box.columnconfigure(0, weight=1)
        self.log_text = ScrolledText(
            log_box,
            height=16,
            wrap="word",
            font=("Consolas", 9),
            state="disabled",
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")

        # 6. 状态栏
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(
            main,
            textvariable=self.status_var,
            anchor="w",
            relief="sunken",
            padding=(6, 3),
        ).grid(row=5, column=0, sticky="ew")

        self._write_log(
            "使用步骤：\n"
            "  1. 选择地图 YAML（或点“浏览…”）；\n"
            "  2. 填车 IP（用户/端口/目录一般不用改）；\n"
            "  3. 先点“预演”确认计划，再点“烧录到真车”。\n\n"
            "烧录会在新控制台里执行；出现 ssh/sudo 提示时，"
            "请在控制台窗口输入车端密码。\n"
        )

    # ------------------------------------------------------------ 文件选择
    def _browse_map(self) -> None:
        initial = self.project_root / "04_实验"
        if not initial.is_dir():
            initial = self.project_root
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="选择地图 YAML",
            initialdir=str(initial),
            filetypes=[("ROS 地图 YAML", "*.yaml *.yml"), ("所有文件", "*.*")],
        )
        if chosen:
            self.map_var.set(chosen)

    def _browse_key(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="选择 SSH 私钥（可留空）",
            filetypes=[("所有文件", "*.*")],
        )
        if chosen:
            self.key_var.set(chosen)

    def _refresh_map_info(self) -> None:
        path = self.map_var.get().strip()
        if not path:
            self.map_info.configure(text="尚未选择地图", foreground="#666")
            return
        errors, summary = inspect_map(path)
        if errors:
            self.map_info.configure(text="；".join(errors), foreground="#b00020")
        else:
            self.map_info.configure(text=summary, foreground="#1a7f37")

    # ------------------------------------------------------------ 执行
    def _collect_errors(self) -> List[str]:
        return validate_inputs(
            self.map_var.get().strip(),
            self.ip_var.get(),
            self.user_var.get(),
            self.port_var.get(),
            self.key_var.get(),
            self.remote_var.get(),
        )

    def _start(self, apply: bool) -> None:
        if self._running or self._proc is not None:
            return

        errors = self._collect_errors()
        if errors:
            messagebox.showerror(
                "检查未通过",
                "\n".join("• " + error for error in errors),
                parent=self.root,
            )
            return

        if apply:
            confirmed = messagebox.askyesno(
                "确认烧录",
                "即将把地图写入车端。\n\n"
                f"地图：{Path(self.map_var.get()).name}\n"
                f"车端：{self.user_var.get().strip()}@"
                f"{self.ip_var.get().strip()}:{self.remote_var.get().strip()}\n\n"
                "烧录会调用 sudo，可能提示输入车端密码；"
                "车端已有文件会先备份。\n确认继续？",
                icon="warning",
                parent=self.root,
            )
            if not confirmed:
                self._write_log("\n[取消] 未执行烧录。\n")
                return

        ps = find_powershell()
        if ps is None:
            messagebox.showerror(
                "找不到 PowerShell",
                "无法调用 flash_map.ps1，请确认系统里有 powershell.exe。",
                parent=self.root,
            )
            return

        args = build_flash_args(
            self.map_var.get().strip(),
            self.ip_var.get(),
            self.user_var.get(),
            self.port_var.get(),
            self.key_var.get(),
            self.remote_var.get(),
            apply=apply,
            force=self.force_var.get(),
        )

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        stem = Path(self.map_var.get()).stem or "map"
        mode = "apply" if apply else "dryrun"
        log_dir = Path(tempfile.gettempdir()) / "dsa_flash_ui"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log_path = log_dir / f"{stamp}_{stem}_{mode}.log"
        try:
            self._log_path.unlink()
        except OSError:
            pass

        command = build_console_command(ps, self.script, args, self._log_path)
        self._last_mode = mode
        self._stopping = False
        self._log_cache = ""
        self._log_header = (
            f"[{'烧录' if apply else '预演'}] "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"$ {format_command(ps, self.script, args)}\n"
            f"日志：{self._log_path}\n\n"
        )
        self._replace_log(self._log_header)
        self._set_running(True)
        self.status_var.set(
            "烧录中…（请在新控制台按提示操作）"
            if apply
            else "预演中…（请在新控制台按提示操作）"
        )

        flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        try:
            self._proc = subprocess.Popen(
                command, cwd=str(self.code_root), creationflags=flags
            )
        except OSError as error:
            self._proc = None
            self._set_running(False)
            self.status_var.set("启动失败")
            messagebox.showerror("启动失败", str(error), parent=self.root)
            return

        threading.Thread(
            target=self._wait_process, args=(self._proc,), daemon=True
        ).start()
        self.root.after(300, self._poll)

    def _wait_process(self, proc: subprocess.Popen) -> None:
        self._queue.put(proc.wait())

    def _poll(self) -> None:
        self._tail_log()
        try:
            code = self._queue.get_nowait()
        except queue.Empty:
            if self._proc is not None:
                self.root.after(300, self._poll)
            return
        self._finish(code)

    def _finish(self, code: int) -> None:
        self._tail_log()
        self._proc = None
        self._set_running(False)

        if self._stopping:
            self._stopping = False
            self.status_var.set("已中止")
            return

        if code == 0:
            self.status_var.set("完成（退出码 0）")
            if self._last_mode == "apply":
                messagebox.showinfo(
                    "烧录完成",
                    f"地图已写入车端。\n日志：{self._log_path}",
                    parent=self.root,
                )
        else:
            self.status_var.set(f"失败（退出码 {code}）")
            messagebox.showwarning(
                "执行失败",
                f"退出码 {code}，请查看运行日志。\n日志：{self._log_path}",
                parent=self.root,
            )

    def _stop(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            return
        if not messagebox.askyesno(
            "中止任务", "确定中止当前任务？", parent=self.root
        ):
            return
        self._stopping = True
        self.status_var.set("正在中止…")
        self._write_log("\n[!] 已请求中止任务。\n")
        self._kill_process()

    def _kill_process(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                proc.terminate()
        except Exception:  # noqa: BLE001 - 中止失败不应带崩界面
            pass

    # ------------------------------------------------------------ 日志与状态
    def _write_log(self, text: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _replace_log(self, text: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", text)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _tail_log(self) -> None:
        if self._log_path is None:
            return
        try:
            data = self._log_path.read_bytes()
        except OSError:
            return
        text = self._log_header + decode_log(data)
        if text == self._log_cache:
            return
        self._log_cache = text
        self._replace_log(text)

    def _set_running(self, running: bool) -> None:
        self._running = running
        state = "disabled" if running else "!disabled"
        for button in (self.preview_btn, self.apply_btn):
            button.state([state])
        self.stop_btn.state(["!disabled"] if running else ["disabled"])

    def _copy_command(self) -> None:
        errors = self._collect_errors()
        if errors:
            messagebox.showerror(
                "检查未通过",
                "\n".join("• " + error for error in errors),
                parent=self.root,
            )
            return
        ps = find_powershell() or "powershell"
        args = build_flash_args(
            self.map_var.get().strip(),
            self.ip_var.get(),
            self.user_var.get(),
            self.port_var.get() or "0",
            self.key_var.get(),
            self.remote_var.get(),
            apply=False,
            force=self.force_var.get(),
        )
        text = format_command(ps, self.script, args)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set("预演命令已复制到剪贴板")

    def _open_log_dir(self) -> None:
        target = (
            self._log_path.parent
            if self._log_path is not None
            else Path(tempfile.gettempdir()) / "dsa_flash_ui"
        )
        target.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            try:
                os.startfile(str(target))  # type: ignore[attr-defined]
                return
            except OSError:
                pass
        self.status_var.set(f"日志目录：{target}")

    def _on_close(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            if not messagebox.askyesno(
                "退出", "任务仍在运行，退出会中止它。继续？", parent=self.root
            ):
                return
            self._kill_process()
        self.root.destroy()


# ---------------------------------------------------------------- 入口
def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="地图烧录图形界面（封装 flash_map.ps1）")
    parser.add_argument("--root", default=None, help="项目根目录或 03_代码 路径")
    args = parser.parse_args(argv)

    enable_dpi_awareness()
    code_root = find_code_root(args.root)
    if code_root is None:
        picker = tk.Tk()
        picker.withdraw()
        messagebox.showwarning(
            APP_NAME,
            "没找到项目目录（需要包含 scripts/flash_map.ps1）。\n"
            "请选择 03_代码 或项目根目录。",
        )
        chosen = filedialog.askdirectory(title="选择项目目录")
        picker.destroy()
        if chosen:
            code_root = find_code_root(chosen)
    if code_root is None:
        return 1

    root = tk.Tk()
    FlashApp(root, code_root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
