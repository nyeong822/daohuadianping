$ErrorActionPreference = 'Stop'
try {
    $candidates = @('C:\Program Files\Lenovo\ModelMgr\Plugins\Image\python.exe')
    $python = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $python) { $python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source }
    if (-not $python) { throw '请安装Python 3.10或以上版本，并安装Pillow依赖。' }
    & $python (Join-Path $PSScriptRoot '启动接入版.py')
    if ($LASTEXITCODE -ne 0) { throw '启动失败，请检查上方错误；缺少Pillow时运行：python -m pip install Pillow' }
} catch {
    Write-Host $_ -ForegroundColor Red
    exit 1
}
