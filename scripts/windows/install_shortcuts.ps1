param(
    [switch]$Uninstall,
    [string]$DesktopDir = ""
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$DesktopPath = if ($DesktopDir) { $DesktopDir } else { [Environment]::GetFolderPath("Desktop") }

if (-not (Test-Path -LiteralPath $DesktopPath)) {
    throw "Masaustu klasoru bulunamadi: $DesktopPath"
}

$StartShortcutName = "İçerik Stüdyosu.lnk"
$StopShortcutName = "İçerik Stüdyosu Durdur.lnk"
$StartShortcutPath = Join-Path $DesktopPath $StartShortcutName
$StopShortcutPath = Join-Path $DesktopPath $StopShortcutName

if ($Uninstall) {
    foreach ($ShortcutPath in @($StartShortcutPath, $StopShortcutPath)) {
        if (Test-Path -LiteralPath $ShortcutPath) {
            Remove-Item -LiteralPath $ShortcutPath -Force
            Write-Output "Kaldirildi: $ShortcutPath"
        } else {
            Write-Output "Zaten yok: $ShortcutPath"
        }
    }
    exit 0
}

$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$IconBuilder = Join-Path $ProjectRoot "scripts\windows\build_icon.py"
$IconPath = Join-Path $ProjectRoot "app\web\static\img\studio.ico"
$SilentVbs = Join-Path $ProjectRoot "scripts\windows\start_studio_silent.vbs"
$StopBat = Join-Path $ProjectRoot "scripts\windows\stop_studio.bat"

if (-not (Test-Path -LiteralPath $IconPath)) {
    if (-not (Test-Path -LiteralPath $PythonExe)) {
        throw "Simge uretimi icin .venv python.exe bulunamadi: $PythonExe"
    }
    & $PythonExe $IconBuilder
    if ($LASTEXITCODE -ne 0) {
        throw "studio.ico olusturulamadi."
    }
}

$WshShell = New-Object -ComObject WScript.Shell

$StartShortcut = $WshShell.CreateShortcut($StartShortcutPath)
$StartShortcut.TargetPath = Join-Path $env:SystemRoot "System32\wscript.exe"
$StartShortcut.Arguments = "`"$SilentVbs`""
$StartShortcut.WorkingDirectory = $ProjectRoot
$StartShortcut.IconLocation = "$IconPath,0"
$StartShortcut.Description = "Yerel Dershane İçerik Stüdyosu (Sessiz Başlatıcı)"
$StartShortcut.Save()

$StopShortcut = $WshShell.CreateShortcut($StopShortcutPath)
$StopShortcut.TargetPath = $StopBat
$StopShortcut.WorkingDirectory = $ProjectRoot
$StopShortcut.IconLocation = "$IconPath,0"
$StopShortcut.WindowStyle = 7
$StopShortcut.Description = "Yerel Dershane İçerik Stüdyosu Sunucusunu Durdur"
$StopShortcut.Save()

Write-Output "Olusturuldu: $StartShortcutPath"
Write-Output "Olusturuldu: $StopShortcutPath"
