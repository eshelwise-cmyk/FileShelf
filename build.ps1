# Builds dist\FileShelf.exe: one file that runs on Windows PCs without Python.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$py = '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { python -m venv .venv }
& $py -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller
if ($LASTEXITCODE) { throw 'pip failed' }
New-Item -ItemType Directory -Force build | Out-Null
& $py make_icon.py build\icon.ico
if ($LASTEXITCODE) { throw 'icon failed' }
& $py -m PyInstaller --noconfirm --clean --log-level ERROR --onefile --windowed `
    --name FileShelf --icon "$PSScriptRoot\build\icon.ico" --specpath build fileshelf.pyw
if ($LASTEXITCODE) { throw 'build failed' }
Get-Item dist\FileShelf.exe | ForEach-Object { "Built $($_.FullName) ($([math]::Round($_.Length / 1MB)) MB)" }
