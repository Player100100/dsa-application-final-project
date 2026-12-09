# 把 ROS 2 栅格地图烧录（部署）到真车（树莓派）
#
# 做的事：校验本地 YAML+PGM → 通过 SSH/SCP 上传 → 落到车端地图目录 → 校验 SHA256。
# 默认只打印计划（dry-run），必须显式加 -Apply 才会写车。
#
# 车端默认目录 /var/lib/rosmaster/maps（该目录在容器内挂载为 /root/slam/maps，
# 见「完整交付/维护/部署小车系统/script/README.md」）。若你的车用别的目录，
# 用 -RemoteDir 指定（必须是绝对路径），例如 -RemoteDir '/home/pi/slam/maps'。
#
# 用法：
#   # 1) 规范化新地图（一次性）：修 image 字段、改成 ASCII 文件名、free_thresh=0.196
#   ..\.venv\Scripts\python scripts\map_tool.py normalize "...\maze (2).yaml" `
#       --pgm "...\maze (2).pgm" --out ..\04_实验\新地图_maze2 --name maze_2
#
#   # 2) 预演：只检查，不上传
#   powershell -ExecutionPolicy Bypass -File scripts\flash_map.ps1 `
#       -Map ..\04_实验\新地图_maze2\maze_2.yaml -Ip 192.168.244.131
#
#   # 3) 真正烧录（会 sudo 写盘；本机存了密码则自动输入，否则提示）
#   powershell -ExecutionPolicy Bypass -File scripts\flash_map.ps1 `
#       -Map ..\04_实验\新地图_maze2\maze_2.yaml -Ip 192.168.244.131 -Apply
#
#   # 可选：指定用户/端口/密钥/目标目录/文件名
#   ... -User pi -Port 22 -Key "<可选：你的私钥>" `
#       -RemoteDir /var/lib/rosmaster/maps -Name maze_2
#
# 注意：烧录只写地图文件，不启动建图/导航；跑图前先在车端确认 map_server
# 能读到该 YAML（ros2 run nav2_map_server map_server ...）。

param(
    [Parameter(Mandatory = $true)]
    [string]$Map,
    [Parameter(Mandatory = $true)]
    [string]$Ip,
    [string]$User = "pi",
    [int]$Port = 22,
    [string]$Key = "",
    [string]$RemoteDir = "/var/lib/rosmaster/maps",
    [string]$Name = "",
    [switch]$Apply,
    [switch]$Force,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }

$CodeRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ProjectRoot = Resolve-Path (Join-Path $CodeRoot "..")
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$Target = "$User@$Ip"

function Stop-WithHint([string]$Message, [string]$Hint = "") {
    Write-Host "[x] $Message" -ForegroundColor Red
    if ($Hint) { Write-Host "    $Hint" -ForegroundColor Yellow }
    exit 1
}

# 车端默认 sudo 密码（ROSMASTER 出厂默认；用户确认可入库，换车/改密时用
# 环境变量 DSA_SUDO_PASS 覆盖）。
# 自动模式下密码只经 ssh stdin 传给 sudo -S，不出现在命令行和转录日志里。
$DefaultSudoPass = "yahboom"

function Get-StoredSudoPass {
    if ($env:DSA_SUDO_PASS) { return $env:DSA_SUDO_PASS }
    return $DefaultSudoPass
}

# ---------------------------------------------------------------- 1. 本地校验
if (-not (Test-Path $Map)) { Stop-WithHint "找不到地图 YAML：$Map" }
$MapPath = (Resolve-Path $Map).Path
$MapDir = Split-Path $MapPath
$yamlText = Get-Content -Raw -Encoding UTF8 $MapPath

$imageMatch = [regex]::Match($yamlText, '(?m)^\s*image\s*:\s*(\S+)\s*$')
if (-not $imageMatch.Success) {
    Stop-WithHint "$MapPath 缺少 image 字段" "先跑 map_tool.py normalize 生成规范地图"
}
$ImageName = $imageMatch.Groups[1].Value.Trim().Trim('"', "'")
$PgmPath = Join-Path $MapDir $ImageName
if (-not (Test-Path $PgmPath)) {
    $actual = Get-ChildItem $MapDir -Filter "*.pgm" -File | Select-Object -First 5
    Stop-WithHint "YAML 指向的 PGM 不存在：$PgmPath" "实际 PGM：$($actual.Name -join ', ')；跑 map_tool.py normalize 修正"
}
$PgmPath = (Resolve-Path $PgmPath).Path

$yamlBase = [IO.Path]::GetFileNameWithoutExtension($MapPath)
$pgmBase = [IO.Path]::GetFileNameWithoutExtension($PgmPath)
if ($yamlBase -ne $pgmBase) {
    Stop-WithHint "YAML/PGM 主文件名不一致：$yamlBase vs $pgmBase" "跑 map_tool.py normalize --name <统一名>"
}
if ([string]::IsNullOrWhiteSpace($Name)) { $Name = $yamlBase }
if ($Name -ne $yamlBase) {
    Stop-WithHint "目标名 -Name $Name 与地图内部文件名 $yamlBase 不一致" "YAML 的 image 字段不会跟着改，先 normalize 成目标名"
}
if ($Name -notmatch '^[A-Za-z0-9._-]+$') {
    Stop-WithHint "文件名 '$Name' 含非 ASCII/特殊字符" "用 -Name 指定 ASCII 名称，并先 normalize"
}

# 统一成绝对路径；带 ~ 会被远程单引号吞掉，不展开
$RemoteDir = $RemoteDir.TrimEnd("/")
if (-not $RemoteDir.StartsWith("/")) {
    Stop-WithHint "RemoteDir 必须是车端绝对路径：$RemoteDir" "例如 /var/lib/rosmaster/maps 或 /home/pi/slam/maps"
}
$remoteYaml = "$RemoteDir/$Name.yaml"
$remotePgm = "$RemoteDir/$Name.pgm"

# 本地 GridMap 读取自检（有 .venv 就做，没有就跳过）
if (Test-Path $VenvPython) {
    Write-Host "[1/4] 本地读取自检"
    & $VenvPython (Join-Path $CodeRoot "scripts\map_tool.py") check $MapPath
    if ($LASTEXITCODE -ne 0) { Stop-WithHint "本地 map_tool check 失败" }
} else {
    Write-Host "[1/4] 未找到 .venv，跳过本地读取自检" -ForegroundColor Yellow
}

$localYamlHash = (Get-FileHash $MapPath -Algorithm SHA256).Hash.ToLower()
$localPgmHash = (Get-FileHash $PgmPath -Algorithm SHA256).Hash.ToLower()

Write-Host "[2/4] 目标"
Write-Host "      YAML : $MapPath"
Write-Host "      PGM  : $PgmPath"
Write-Host "      车端 : ${Target}:$remoteYaml"
Write-Host "             ${Target}:$remotePgm"

# ---------------------------------------------------------------- 2. 连接检查
$sshArgs = @("-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=8")
if ($Port -ne 22) { $sshArgs += @("-p", "$Port") }
if ($Key) { $sshArgs += @("-i", $Key) }
$scpArgs = @("-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=8")
if ($Port -ne 22) { $scpArgs += @("-P", "$Port") }
if ($Key) { $scpArgs += @("-i", $Key) }

Write-Host "[3/4] 连接与目标检查（$Target）"
# 不捕获 ssh 输出：一旦用 $x = & ssh ... 捕获，stdin 可能被管道接管，
# 主机指纹/密码提示会读不到键盘输入，表现为反复弹“Please type 'yes'”。
# 用退出码判断：0 = 文件存在，1 = 不存在，255 = SSH 连接/认证失败。
& ssh @sshArgs $Target "test -e '$remoteYaml'"
$probeCode = $LASTEXITCODE
if ($probeCode -eq 255) {
    Stop-WithHint "SSH 连接/认证失败（退出码 255）" "先在普通 PowerShell 里执行 ssh $Target 确认能登录"
}
$exists = ($probeCode -eq 0)
if ($exists -and -not $Force) {
    Stop-WithHint "车端已存在 $remoteYaml" "确认要覆盖就加 -Force（会先备份为 .bak.<时间戳>）"
}
if ($exists) { Write-Host "      车端状态：已存在（-Force 会先备份再覆盖）" }
else { Write-Host "      车端状态：不存在，将新建" }

# 有保存的密码就自动喂给 sudo；没有则回退交互输入
$sudoPass = Get-StoredSudoPass

# ---------------------------------------------------------------- 3. 预演/执行
if (-not $Apply) {
    Write-Host "[4/4] 预演完成，未写入车端" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "计划（加 -Apply 执行）："
    Write-Host "  sudo 方式：$(if ($sudoPass) { '自动（默认密码）' } else { '交互输入' })"
    Write-Host "  scp $MapPath $PgmPath ${Target}:<临时目录>/"
    Write-Host "  sudo mkdir -p '$RemoteDir'"
    if ($exists) {
        Write-Host "  sudo 备份已有 $remoteYaml / $remotePgm 为 .bak.<时间戳>"
    }
    Write-Host "  sudo install -m 644 <临时目录>/$Name.yaml '$remoteYaml'"
    Write-Host "  sudo install -m 644 <临时目录>/$Name.pgm  '$remotePgm'"
    Write-Host "  sha256sum 校验后删除临时目录"
    exit 0
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$tmpDir = "/tmp/rms_map_$stamp"

Write-Host "[4/4] 上传并安装"
& ssh @sshArgs $Target "rm -rf '$tmpDir' && mkdir -p '$tmpDir'"
if ($LASTEXITCODE -ne 0) { Stop-WithHint "创建车端临时目录失败：$tmpDir" }

& scp @scpArgs -- $MapPath $PgmPath "${Target}:$tmpDir/"
if ($LASTEXITCODE -ne 0) { Stop-WithHint "SCP 上传失败" "确认车端磁盘空间与 /tmp 可写" }

# 自动模式整段以 root 执行（sudo bash -s），交互模式逐条加 sudo
$sudoPrefix = if ($sudoPass) { "" } else { "sudo " }
$installScript = @"
set -e
${sudoPrefix}mkdir -p '$RemoteDir'
if [ -e '$remoteYaml' ]; then ${sudoPrefix}cp -p '$remoteYaml' '$remoteYaml.bak.$stamp'; fi
if [ -e '$remotePgm' ]; then ${sudoPrefix}cp -p '$remotePgm' '$remotePgm.bak.$stamp'; fi
${sudoPrefix}install -m 644 '$tmpDir/$Name.yaml' '$remoteYaml'
${sudoPrefix}install -m 644 '$tmpDir/$Name.pgm' '$remotePgm'
rm -rf '$tmpDir'
${sudoPrefix}ls -l '$remoteYaml' '$remotePgm'
"@
if ($sudoPass) {
    Write-Host "[4/4] 安装（自动 sudo，密码走 stdin，不出现在命令行/日志）"
    $prevEnc = $OutputEncoding
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    try {
        # sudo -k 先清掉时间戳，保证肯定读取下面的密码行；
        # 第一行给 sudo，其余作为 root 脚本，路径无需再拼接引号。
        ($sudoPass + "`n" + $installScript) | & ssh @sshArgs $Target "sudo -k; sudo -S -p '' bash -s"
    } finally {
        $OutputEncoding = $prevEnc
    }
} else {
    Write-Host "[4/4] 安装（交互 sudo，可能提示输入密码）"
    & ssh @sshArgs -t $Target $installScript
}
if ($LASTEXITCODE -ne 0) { Stop-WithHint "车端安装失败（看上面的 sudo/磁盘提示）" }

# ---------------------------------------------------------------- 4. 校验
Write-Host "[4/4] 校验 SHA256"
$remoteHashes = (& ssh @sshArgs $Target "sha256sum '$remoteYaml' '$remotePgm'") 2>&1
if ($LASTEXITCODE -ne 0) { Stop-WithHint "车端 sha256sum 失败：$($remoteHashes -join ' ')" }
$ok = $true
foreach ($line in ($remoteHashes -split "`n")) {
    $parts = ($line.Trim() -split '\s+')
    if ($parts.Count -lt 2) { continue }
    $hash = $parts[0].ToLower()
    if ($parts[1] -like "*.yaml") {
        if ($hash -ne $localYamlHash) { $ok = $false; Write-Host "  [x] YAML 哈希不一致" -ForegroundColor Red }
        else { Write-Host "  [ok] YAML $hash" -ForegroundColor Green }
    } elseif ($parts[1] -like "*.pgm") {
        if ($hash -ne $localPgmHash) { $ok = $false; Write-Host "  [x] PGM 哈希不一致" -ForegroundColor Red }
        else { Write-Host "  [ok] PGM  $hash" -ForegroundColor Green }
    }
}
if (-not $ok) { Stop-WithHint "校验失败，请重试或手工检查车端文件" }

Write-Host ""
Write-Host "完成：$Name 已烧录到 $RemoteDir" -ForegroundColor Green
Write-Host "下一步（在车端执行，确认 map_server 能读到）："
Write-Host "  ros2 run nav2_map_server map_server --ros-args -p yaml_filename:='$remoteYaml'"
