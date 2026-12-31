# Sets the four stick deadzones in one Liftoff Xbox-controller profile file to zero.
# Used by setup.ps1. Keeps a copy of the original in $BackupDir first (once).
# Only the first four axis deadzones (the two sticks) change; triggers and everything
# else in the file stay as they are.

function Set-ZeroStickDeadzones([string]$Path, [string]$BackupDir) {
    $name = Split-Path $Path -Leaf
    $text = [IO.File]::ReadAllText($Path)
    $m = [regex]::Match($text, '<joystickCalibration>.*?</joystickCalibration>', 'Singleline')
    if (-not $m.Success) { Warn "No calibration found in $name; left alone."; return }
    $cal = $m.Value
    $pattern = '&lt;deadZone&gt;([0-9.]+)&lt;/deadZone&gt;'
    $values = @([regex]::Matches($cal, $pattern) | ForEach-Object { $_.Groups[1].Value })
    if ($values.Count -lt 4) { Warn "Unexpected layout in $name; left alone."; return }
    $first4 = $values[0..3]
    if (@($first4 | Where-Object { [double]$_ -ne 0 }).Count -eq 0) { Good 'Stick deadzones are already zero.'; return }

    New-Item -ItemType Directory -Force $BackupDir | Out-Null
    $dest = Join-Path $BackupDir $name
    if (-not (Test-Path $dest)) { Copy-Item $Path $dest }

    $script:deadzoneCount = 0
    $newCal = [regex]::Replace($cal, $pattern, {
        param($x)
        $script:deadzoneCount++
        if ($script:deadzoneCount -le 4) { '&lt;deadZone&gt;0&lt;/deadZone&gt;' } else { $x.Value }
    })
    $text = $text.Substring(0, $m.Index) + $newCal + $text.Substring($m.Index + $m.Length)
    [IO.File]::WriteAllText($Path, $text, (New-Object Text.UTF8Encoding($false)))
    Good "Stick deadzones set to zero (were $($first4 -join ', ')). Backup: data\liftoff-backup."
}
