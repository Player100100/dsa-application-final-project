# 建立项目虚拟环境并安装厂商 SDK（Windows PowerShell）
# 用法：在项目根目录执行
#   powershell -ExecutionPolicy Bypass -File 03_代码\scripts\setup_env.ps1

$ErrorActionPreference = "Stop"

$ProjectRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")

# SDK wheel 查找顺序：环境变量 → 作业资料\sdk → 作业\用户传入 → 工作区\用户传入
$Wheel = $null
if ($env:ROSMASTER_SDK_WHEEL -and (Test-Path $env:ROSMASTER_SDK_WHEEL)) {
    $Wheel = (Resolve-Path $env:ROSMASTER_SDK_WHEEL).Path
}
$SdkRoots = @(
    (Join-Path $ProjectRoot "..\作业资料"),
    (Join-Path $ProjectRoot "..\..\用户传入"),
    (Join-Path $ProjectRoot "..\..\..\用户传入")
)
if (-not $Wheel) {
    foreach ($root in $SdkRoots) {
        if (-not (Test-Path $root)) { continue }
        $hit = Get-ChildItem -Path $root -Recurse -Depth 4 -File `
            -Filter "rosmaster_client-*.whl" -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($hit) { $Wheel = $hit.FullName; break }
    }
}
if (-not $Wheel) {
    throw "找不到 SDK wheel（rosmaster_client-*.whl）。请放到 `作业资料\sdk\`，或设置环境变量 ROSMASTER_SDK_WHEEL"
}
Write-Host "[0/3] SDK: $Wheel"

$Venv = Join-Path $ProjectRoot ".venv"
if (-not (Test-Path $Venv)) {
    Write-Host "[1/3] 创建虚拟环境 $Venv"
    python -m venv $Venv
} else {
    Write-Host "[1/3] 复用已有虚拟环境 $Venv"
}

$Python = Join-Path $Venv "Scripts\python.exe"
Write-Host "[2/3] 安装 SDK 与地图可视化依赖"
& $Python -m pip install --quiet --disable-pip-version-check $Wheel
& $Python -m pip install --quiet --disable-pip-version-check PyYAML matplotlib

Write-Host "[3/3] 自检"
& $Python -c "import roslibpy, yaml, matplotlib, rosmaster_client; print('依赖 OK：roslibpy', roslibpy.__version__)"

Write-Host ""
Write-Host "完成。激活环境："
Write-Host "  $Venv\Scripts\Activate.ps1"
