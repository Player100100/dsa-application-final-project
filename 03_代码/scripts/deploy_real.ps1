# 一键部署到实机并调试（Windows PowerShell 5.1+）
#
# 默认只做“部署 + 体检”，不发运动指令：
#   1. 建/复用 .venv，装厂商 SDK；
#   2. 跑 40 个单测，确认交付代码没坏；
#   3. 连实车做只读体检（TCP/WS/SDK/scan/odom/TF/速率）；
#   4. 把输出、probe.json、probe.md 落到 04_实验\实机部署\<时间戳>_<IP>\。
#
# 只有显式加 -Drive 才会跑 nav_demo；届时会先倒计时并提示场地/急停。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip 192.168.244.131
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip 192.168.244.131 -Drive -Goal "1.5 0"
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip mock -Drive -Goal "2 2" -Duration 40
#
# 离线实验室：把 roslibpy 等 wheel 放到一个目录，加 -Wheelhouse D:\wheels。

param(
    [string]$Ip = "",
    [int]$Port = 9090,
    [switch]$Drive,
    [string]$Goal = "",
    [double]$Duration = 90.0,
    [double]$Speed = 0.30,
    [double]$StopDistance = 0.35,
    [double]$Inflate = 0.25,
    [double]$Lookahead = 0.45,
    [double]$MapRadius = 5.0,
    [double]$ProbeSeconds = 5.0,
    [switch]$ExpectOrigin,
    [string]$ScanTopic = "",
    [string]$OdomTopic = "",
    [switch]$SkipSetup,
    [switch]$SkipTests,
    [switch]$SkipProbe,
    [switch]$WithViz,
    [string]$SdkWheel = "",
    [string]$Wheelhouse = "",
    [string]$PythonExe = "",
    [string]$LogDir = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

if ([string]::IsNullOrWhiteSpace($Ip)) {
    Write-Host "用法：scripts\deploy_real.ps1 -Ip <实车IP|mock> [-Drive -Goal '1.5 0']" -ForegroundColor Yellow
    Write-Host "  默认只部署 + 只读体检；加 -Drive 才会让车动。" -ForegroundColor Yellow
    exit 1
}

$CodeRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ProjectRoot = Resolve-Path (Join-Path $CodeRoot "..")
$WorkspaceRoot = Resolve-Path (Join-Path $ProjectRoot "..\..")
$Venv = Join-Path $ProjectRoot ".venv"
$VenvPython = Join-Path $Venv "Scripts\python.exe"
$IsMock = @("mock", "demo", "fake", "local") -contains $Ip.ToLower()

# ---------------------------------------------------------------- 日志落点
if ([string]::IsNullOrWhiteSpace($LogDir)) {
    $stamp = Get-Date -Format "yyyy-MM-dd_HHmmss"
    $safeIp = $Ip -replace '[^0-9A-Za-z\.\-]', '_'
    $LogDir = Join-Path $ProjectRoot "04_实验\实机部署\${stamp}_${safeIp}"
}
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogDir = (Resolve-Path $LogDir).Path
$Transcript = Join-Path $LogDir "deploy.log"
$ReportPath = Join-Path $LogDir "部署报告.md"

try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

$startedAt = Get-Date
$Python = $VenvPython
$testsCode = "未跑"
$probeCode = "未跑"
$driveCode = "未跑"
$driveStarted = $false
$driveFinished = $false
$fatal = $null

Write-Host ""
Write-Host "=== 实机一键部署 / 调试 ===" -ForegroundColor Cyan
Write-Host "目标   : $Ip`:$Port$(if ($IsMock) { ' (mock，不会碰真车)' })"
Write-Host "代码   : $CodeRoot"
Write-Host "日志   : $LogDir"
Write-Host "运动   : $(if ($Drive) { '允许（-Drive）' } else { '禁止（默认，仅只读体检）' })"
Write-Host ""

$transcriptOn = $false
try {
    Start-Transcript -Path $Transcript | Out-Null
    $transcriptOn = $true
} catch {
    Write-Host "[!] 无法开启记录文件（$Transcript）：$($_.Exception.Message)" -ForegroundColor Yellow
}

try {
    # ------------------------------------------------------------ 1. 运行环境
    Write-Host "== [1/4] Python 环境 ==" -ForegroundColor Cyan
    $Python = $VenvPython
    if ($PythonExe) {
        $Python = $PythonExe
        Write-Host "[i] 使用 -PythonExe 指定的解释器"
    } elseif (-not (Test-Path $Python)) {
        if ($SkipSetup) {
            $cmd = Get-Command python -ErrorAction SilentlyContinue
            if ($null -eq $cmd) { throw "没有 .venv，也找不到 python；先跑 scripts\setup_env.ps1" }
            $Python = $cmd.Source
            Write-Host "[!] -SkipSetup 且无 .venv，退回系统 Python：$Python"
        } else {
            $cmd = Get-Command python -ErrorAction SilentlyContinue
            if ($null -eq $cmd) { throw "找不到 python，请先安装 Python 3.9+ 并加进 PATH" }
            Write-Host "[i] 创建虚拟环境：$Venv"
            & $cmd.Source -m venv $Venv
            if ($LASTEXITCODE -ne 0) { throw "创建虚拟环境失败（退出码 $LASTEXITCODE）" }
        }
    }

    if (-not (Test-Path $Python)) { throw "解释器不存在：$Python" }
    Write-Host "[i] 解释器：$Python"
    & $Python -c "import sys; print('[i] Python', sys.version.split()[0])"
    if ($LASTEXITCODE -ne 0) { throw "解释器不可用" }

    if (-not $SkipSetup) {
        if ([string]::IsNullOrWhiteSpace($SdkWheel)) {
            $SdkWheel = Join-Path $WorkspaceRoot "用户传入\数据结构与算法应用\客户端v0.3\rosmaster_client-0.3.0-py3-none-any.whl"
        }
        if (-not (Test-Path $SdkWheel)) {
            throw "找不到 SDK wheel：$SdkWheel`n    用 -SdkWheel 指定，或先把厂商客户端v0.3 放回 用户传入\数据结构与算法应用\"
        }
        Write-Host "[i] 安装 SDK：$SdkWheel"
        $pipArgs = @("-m", "pip", "install", "--quiet", "--disable-pip-version-check")
        if (-not [string]::IsNullOrWhiteSpace($Wheelhouse)) {
            if (-not (Test-Path $Wheelhouse)) { throw "找不到 wheelhouse：$Wheelhouse" }
            $pipArgs += @("--no-index", "--find-links", $Wheelhouse)
            Write-Host "[i] 离线 wheelhouse：$Wheelhouse"
        }
        & $Python @pipArgs $SdkWheel
        if ($LASTEXITCODE -ne 0) {
            throw "安装 SDK 失败。若实验室不能上外网，先在有网机器上执行：`n" +
                  "    pip download rosmaster_client-0.3.0-py3-none-any.whl -d <wheelhouse>`n" +
                  "    再把 -Wheelhouse 指向该目录。"
        }
        if ($WithViz) {
            & $Python @pipArgs PyYAML matplotlib
            if ($LASTEXITCODE -ne 0) { throw "安装可视化依赖失败（可去掉 -WithViz）" }
        }
        & $Python -c "import roslibpy, rosmaster_client; print('[ok] roslibpy', roslibpy.__version__)"
        if ($LASTEXITCODE -ne 0) {
            throw "SDK 导入失败：roslibpy 可能没装上。有网时重跑；离线时用 -Wheelhouse。"
        }
    } else {
        Write-Host "[!] -SkipSetup：跳过装包，依赖是否齐全由下一步体检暴露"
    }

    # ------------------------------------------------------------ 2. 单测
    if (-not $SkipTests) {
        Write-Host ""
        Write-Host "== [2/4] 单元测试（40 个）==" -ForegroundColor Cyan
        Push-Location $CodeRoot
        try {
            & $Python -m unittest discover -s tests -t .
            $testsCode = $LASTEXITCODE
        } finally {
            Pop-Location
        }
        if ($testsCode -ne 0) { throw "单元测试失败（退出码 $testsCode），不要上实车" }
        Write-Host "[ok] 单测全过"
    } else {
        Write-Host ""
        Write-Host "== [2/4] 单元测试：已跳过（-SkipTests）==" -ForegroundColor Yellow
    }

    # ------------------------------------------------------------ 3. 只读体检
    if (-not $SkipProbe) {
        Write-Host ""
        Write-Host "== [3/4] 实车只读体检（不发运动指令）==" -ForegroundColor Cyan
        $probeArgs = @(
            "scripts\probe_real.py",
            "--ip", $Ip,
            "--port", "$Port",
            "--seconds", "$ProbeSeconds",
            "--json", (Join-Path $LogDir "probe.json"),
            "--markdown", (Join-Path $LogDir "probe.md")
        )
        if (-not [string]::IsNullOrWhiteSpace($ScanTopic)) { $probeArgs += @("--scan-topic", $ScanTopic) }
        if (-not [string]::IsNullOrWhiteSpace($OdomTopic)) { $probeArgs += @("--odom-topic", $OdomTopic) }
        if ($ExpectOrigin) { $probeArgs += "--expect-origin" }
        Push-Location $CodeRoot
        try {
            & $Python @probeArgs
            $probeCode = $LASTEXITCODE
        } finally {
            Pop-Location
        }
        if ($probeCode -ne 0) {
            throw "体检未通过（退出码 $probeCode）。先按 probe.md 排障，别急着 -Drive。"
        }
        Write-Host "[ok] 体检通过"
    } else {
        Write-Host ""
        Write-Host "== [3/4] 体检：已跳过（-SkipProbe）==" -ForegroundColor Yellow
    }

    # ------------------------------------------------------------ 4. 导航（显式）
    Write-Host ""
    Write-Host "== [4/4] 导航 ==" -ForegroundColor Cyan
    if (-not $Drive) {
        Write-Host "[i] 未加 -Drive，到此为止（车没有收到任何速度指令）。"
        Write-Host ""
        Write-Host "下一步（确认场地空旷、有人能随时急停后）："
        Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip $Ip -Drive -Goal `"1.5 0`" -Duration $Duration" -ForegroundColor Yellow
        Write-Host ""
        if (-not $IsMock) {
            Write-Host "现场急停：python scripts\estop.py --ip $Ip"
        }
    } else {
        if ([string]::IsNullOrWhiteSpace($Goal)) {
            throw "-Drive 必须给 -Goal，例如 -Goal `"1.5 0`"（单位米，车体系：X 向前、Y 向左）"
        }
        $goalValues = @($Goal -split '[,\s]+' | Where-Object { $_ -ne "" })
        if ($goalValues.Count -ne 2) { throw "-Goal 需要两个数：X Y，例如 `"1.5 0`"" }
        try {
            $goalX = [double]$goalValues[0]
            $goalY = [double]$goalValues[1]
        } catch {
            throw "-Goal 解析失败：$Goal"
        }

        $tracePath = Join-Path $LogDir "trace.csv"
        $mapPath = Join-Path $LogDir "地图_实机.yaml"
        Write-Host "目标偏移 ($goalX, $goalY)（车体系：X 前 / Y 左）  速度 $Speed m/s  硬停 $StopDistance m  窗口 ±$MapRadius m  时限 $Duration s"
        Write-Host "轨迹：$tracePath"
        Write-Host "地图：$mapPath"
        if (-not $IsMock) {
            Write-Host ""
            Write-Host "!! 车即将真实运动。确认：场地空旷 / 人员退开 / 急停可达。" -ForegroundColor Yellow
            Write-Host "!! 中断后若脚本被强杀，手动补停：python scripts\estop.py --ip $Ip" -ForegroundColor Yellow
            for ($i = 3; $i -ge 1; $i--) {
                Write-Host "   $i ..."
                Start-Sleep -Seconds 1
            }
        }

        $navArgs = @(
            "demo\nav_demo.py",
            "--ip", $Ip,
            "--port", "$Port",
            "--goal", "$goalX", "$goalY",
            "--duration", "$Duration",
            "--speed", "$Speed",
            "--stop-distance", "$StopDistance",
            "--inflate", "$Inflate",
            "--lookahead", "$Lookahead",
            "--map-radius", "$MapRadius",
            "--trace", $tracePath,
            "--map-out", $mapPath,
            "--debug"
        )
        if (-not [string]::IsNullOrWhiteSpace($ScanTopic)) { $navArgs += @("--scan-topic", $ScanTopic) }
        if (-not [string]::IsNullOrWhiteSpace($OdomTopic)) { $navArgs += @("--odom-topic", $OdomTopic) }

        $driveStarted = $true
        Push-Location $CodeRoot
        try {
            & $Python @navArgs
            $driveCode = $LASTEXITCODE
        } finally {
            Pop-Location
        }
        $driveFinished = $true
        if ($driveCode -eq 0) {
            Write-Host "[ok] 已到达目标"
        } elseif ($driveCode -eq 2) {
            Write-Host "[!] 到时未到达（退出码 2）。看 trace.csv 与 deploy.log 判断卡点。" -ForegroundColor Yellow
        } elseif ($driveCode -eq 3) {
            Write-Host "[x] 与车通信中断或主循环异常（退出码 3）。已补发零速；看日志目录的 导航异常.txt。" -ForegroundColor Red
        } else {
            Write-Host "[x] 导航异常退出（退出码 $driveCode）" -ForegroundColor Red
        }
    }
}
catch {
    $fatal = $_.Exception.Message
    Write-Host ""
    Write-Host "[x] $fatal" -ForegroundColor Red
}
finally {
    # 中断/异常时补一帧零速（正常结束时 nav_demo 已自己停过，再发一次无害）
    if ($driveStarted -and -not $driveFinished -and -not $IsMock) {
        Write-Host ""
        Write-Host "[安全] 导航未正常收尾，补发零速 ..." -ForegroundColor Yellow
        try {
            Push-Location $CodeRoot
            & $Python "scripts\estop.py" --ip $Ip --port "$Port"
            Pop-Location
        } catch {
            Write-Host "[!] 自动补发零速失败：$($_.Exception.Message)" -ForegroundColor Red
            Write-Host "    立即人工断电/抱停！" -ForegroundColor Red
        }
    }

    # ------------------------------------------------------------ 报告
    $finishedAt = Get-Date
    $artifacts = @()
    foreach ($name in @("deploy.log", "probe.json", "probe.md", "trace.csv", "地图_实机.yaml", "地图_实机.pgm")) {
        $p = Join-Path $LogDir $name
        if (Test-Path $p) { $artifacts += "- ``$name``" }
    }
    $statusLine = if ($null -eq $fatal) {
        if ($Drive -and ($driveCode -ne 0 -and $driveCode -ne "未跑")) { "⚠ 导航未完全成功" } else { "✅ 通过" }
    } else { "❌ 未通过" }

    $report = @(
        "# 实机部署 / 调试报告",
        "",
        "- 时间：$($startedAt.ToString('yyyy-MM-dd HH:mm:ss')) → $($finishedAt.ToString('HH:mm:ss'))",
        "- 目标：``$Ip`:$Port``$(if ($IsMock) { '（mock）' })",
        "- 解释器：``$Python``",
        "- 结论：**$statusLine**",
        "",
        "| 步骤 | 结果 |",
        "|---|---|",
        "| 单测 | $testsCode |",
        "| 只读体检 | $probeCode |",
        "| 导航 | $driveCode |",
        "",
        "## 产物",
        "",
        ($(if ($artifacts.Count) { $artifacts -join "`n" } else { "（无）" })),
        ""
    )
    if ($null -ne $fatal) {
        $report += @("## 失败原因", "", "``$fatal``", "")
    }
    if ($Drive -and $driveCode -ne "未跑") {
        $report += @(
            "## 导航参数",
            "",
            "- 目标偏移（车体系：X 前 / Y 左）：($(if ($null -ne $goalX) { "$goalX, $goalY" } else { $Goal }))",
            "- speed=$Speed  stop-distance=$StopDistance  inflate=$Inflate  lookahead=$Lookahead  map-radius=$MapRadius  duration=$Duration",
            ""
        )
    }
    $repro = "powershell -ExecutionPolicy Bypass -File scripts\deploy_real.ps1 -Ip $Ip"
    if ($Drive) { $repro += " -Drive -Goal `"$Goal`" -Duration $Duration" }
    $report += @(
        "## 复现",
        "",
        '```powershell',
        $repro,
        '```',
        ""
    )
    [System.IO.File]::WriteAllText($ReportPath, ($report -join "`n"), [System.Text.UTF8Encoding]::new($false))
    Write-Host ""
    Write-Host "报告：$ReportPath"

    if ($transcriptOn) {
        try { Stop-Transcript | Out-Null } catch { }
    }
}

if ($null -ne $fatal) { exit 1 }
if ($Drive -and $driveCode -ne "未跑" -and $driveCode -ne 0) { exit $driveCode }
exit 0
