# Creates the "Local Video Intelligence AI" shortcut on the Desktop.
# The shortcut starts the desktop window with pythonw, so no console window appears.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $env:USERPROFILE ".local-video-intelligence\venv\Scripts\pythonw.exe"
if (-not (Test-Path $pythonw)) { throw "Python environment not found. Run setup.bat first." }

$desktop = [Environment]::GetFolderPath("Desktop")
$link = Join-Path $desktop "Local Video Intelligence AI.lnk"
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-m app.desktop"
$shortcut.WorkingDirectory = Join-Path $root "backend"
$shortcut.IconLocation = (Join-Path $root "backend\app\assets\app.ico") + ",0"
$shortcut.Description = "Paste a video link, get the best moments as edited clips"
$shortcut.WindowStyle = 1   # normal window
$shortcut.Save()
Write-Host "Shortcut created: $link"
