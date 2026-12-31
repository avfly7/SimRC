# SimRC uninstall. Removes what Setup added, asking first, and explains the two driver steps.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $Root 'data'
$LiftoffInput = Join-Path $env:USERPROFILE 'AppData\LocalLow\LuGus Studios\Liftoff\InputSettings'

function Ask($question) {
    while ($true) {
        $a = Read-Host "  $question [y/n]"
        if ($a -match '^(y|yes)$') { return $true }
        if ($a -match '^(n|no)$') { return $false }
    }
}

Write-Host ''
Write-Host '  SimRC uninstall' -ForegroundColor Cyan
Write-Host ''
if (Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$Root*" }) {
    Write-Host '  Quit SimRC first (right-click its tray icon, Quit), then run this again.' -ForegroundColor Yellow
    exit 1
}

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'SimRC.lnk'
if ((Test-Path $lnk) -and (Ask 'Remove the SimRC desktop shortcut?')) { Remove-Item $lnk; Write-Host '  Removed.' }

$backup = Join-Path $Data 'liftoff-backup'
if ((Test-Path $backup) -and (Get-ChildItem $backup -Filter *.inputsettings)) {
    if (Get-Process Liftoff -ErrorAction SilentlyContinue) {
        Write-Host '  Liftoff is open, so its deadzones were not restored. Quit it and run this again.' -ForegroundColor Yellow
    } elseif (Ask 'Put back Liftoff''s original Xbox controller deadzones (from the backup)?') {
        foreach ($b in Get-ChildItem $backup -Filter *.inputsettings) {
            $target = Get-ChildItem $LiftoffInput -Recurse -Filter $b.Name -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($target) { Copy-Item $b.FullName $target.FullName -Force; Write-Host "  Restored $($b.Name)." }
        }
    }
}

if (Ask 'Delete SimRC''s Python copy, settings and logs (the .venv, runtime and data folders)?') {
    foreach ($d in '.venv', 'runtime', 'data') {
        $p = Join-Path $Root $d
        if (Test-Path $p) { Remove-Item $p -Recurse -Force }
    }
    Write-Host '  Deleted. You can now delete the SimRC folder itself.'
}

Write-Host ''
Write-Host '  Two things Setup may have added to Windows stay until you remove them:'
Write-Host '   - WinUSB on the remote''s BULK Interface: with the remote plugged in, open Device'
Write-Host '     Manager, right-click "BULK Interface" under "Universal Serial Bus devices",'
Write-Host '     choose Uninstall device, then replug the remote. This also removes the registry value.'
Write-Host '   - The ViGEm Bus Driver: Settings > Apps > Installed apps > ViGEm Bus Driver >'
Write-Host '     Uninstall. Other controller tools may use it too, so keep it if you are not sure.'
Write-Host ''
