# 把 deploy_console.py 打包成单文件 exe（Windows）
#
# 用法（在 03_代码 下）：
#   powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1 -Name dsa-deploy
#
# 产物：03_代码\dist\dsa-deploy.exe（单文件，约 10–15 MB）
# 说明：exe 只是菜单外壳，运行时仍需本机的 PowerShell 与项目目录；
#       它不会把 .venv 或 SDK 打进包里。

param(
    [string]$Name = "dsa-deploy"
)

$ErrorActionPreference = "Stop"
$CodeRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ProjectRoot = Resolve-Path (Join-Path $CodeRoot "..")
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (Test-Path $VenvPython) {
    $Python = $VenvPython
} else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { throw "找不到 Python，请先运行 scripts\setup_env.ps1" }
    $Python = $cmd.Source
}

Write-Host "[1/3] 检查 PyInstaller ..."
& $Python -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[i] 未安装，正在安装 pyinstaller ..."
    & $Python -m pip install --disable-pip-version-check pyinstaller
    if ($LASTEXITCODE -ne 0) {
        throw "安装 pyinstaller 失败。实验室离线时先在有网机器下载 wheel，再 pip install。"
    }
}

$DistDir = Join-Path $CodeRoot "dist"
$BuildDir = Join-Path $CodeRoot "build"
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null

Write-Host "[2/3] 打包 deploy_console.py ..."
Push-Location $CodeRoot
try {
    & $Python -m PyInstaller `
        --noconfirm --clean --onefile --console `
        --name $Name `
        --distpath $DistDir `
        --workpath $BuildDir `
        --specpath $BuildDir `
        (Join-Path $PSScriptRoot "deploy_console.py")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败（退出码 $LASTEXITCODE）" }
} finally {
    Pop-Location
}

$Exe = Join-Path $DistDir "$Name.exe"
if (-not (Test-Path $Exe)) { throw "打包命令结束但没找到产物：$Exe" }

Write-Host "[3/3] 完成"
Write-Host "产物：$Exe"
Write-Host ""
Write-Host "双击即可打开菜单；也可放到项目根目录或 03_代码 下运行。"
Write-Host "若双击闪退，把 exe 放到 03_代码\dist\ 或加 --root <项目根目录> 运行。"
