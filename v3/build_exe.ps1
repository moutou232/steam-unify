$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# 需要 Python 3.10+；PyInstaller 只用于打包，运行时不需要 Python。
python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) {
    python -m pip install --disable-pip-version-check --no-input pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 安装失败，请检查网络或 pip 镜像" }
}

$dist = Join-Path $PSScriptRoot "dist"
if (Test-Path -LiteralPath (Join-Path $dist "Steam统译_v3")) {
    $dist = Join-Path $dist (Get-Date -Format "yyyyMMdd-HHmmss-fff")
}

python -m PyInstaller `
    --clean --onedir --windowed `
    --name "Steam统译_v3" `
    --icon "assets\steam_unify.ico" `
    --add-data "defaults;defaults" `
    --distpath $dist `
    --workpath "build-onedir" `
    --specpath "." `
    "run.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败" }

$target = Join-Path $dist "Steam统译_v3"
Copy-Item (Join-Path $PSScriptRoot "README.md") (Join-Path $target "README.md") -Force
Copy-Item (Join-Path $PSScriptRoot "使用说明.md") (Join-Path $target "使用说明.md") -Force
Copy-Item (Join-Path $PSScriptRoot "通用分类方案") -Destination $target -Recurse -Force
Write-Host "已生成: $target\Steam统译_v3.exe"
