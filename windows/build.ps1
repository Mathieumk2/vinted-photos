# Construit dist\VintedPhotos.exe
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$venv = Join-Path $root 'build\venv'
$py = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $py)) { python -m venv $venv }
& $py -m pip install -q --disable-pip-version-check -r "$root\windows\requirements.txt"
if ($LASTEXITCODE) { throw 'pip a echoue' }
& $py "$PSScriptRoot\icon.py" "$root\build\app.ico"
& $py -m PyInstaller --noconfirm --clean --onefile --windowed --log-level WARN --name VintedPhotos --icon "$root\build\app.ico" `
  --paths "$root\web" --paths "$PSScriptRoot" --add-data "$PSScriptRoot\desktop_templates;desktop_templates" --add-data "$root\web\templates;templates" --add-data "$root\web\static;static" `
  --collect-all curl_cffi --hidden-import pystray._win32 `
  --distpath "$root\dist" --workpath "$root\build\work" --specpath "$root\build" "$PSScriptRoot\launcher.py"
if ($LASTEXITCODE) { throw 'PyInstaller a echoue' }
Get-Item "$root\dist\VintedPhotos.exe" | Select-Object FullName, @{n='Mo';e={[math]::Round($_.Length/1MB,1)}}
