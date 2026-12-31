# Adds one registry value so programs can open the DJI RC's BULK Interface
# once Microsoft's WinUSB driver is attached to it.
#
# Touches only: HKLM\SYSTEM\CurrentControlSet\Enum\USB\VID_2CA3&PID_1023&MI_01\<this remote>\Device Parameters
# Value added:  DeviceInterfaceGUIDs (the address programs use to find the interface)
# Undo:         Device Manager > right-click the entry > Uninstall device > replug.
#
# Needs administrator rights. Writes a short result file next to itself.

$ErrorActionPreference = 'Stop'
$guid   = '{6E3A5B0C-7C1D-4E2F-9A55-52D330A1F001}'
$base   = 'HKLM:\SYSTEM\CurrentControlSet\Enum\USB\VID_2CA3&PID_1023&MI_01'
$result = Join-Path $PSScriptRoot 'last-result.txt'
$lines  = @("Run at $(Get-Date -Format s)")

try {
    $instances = @(Get-ChildItem $base)
    if ($instances.Count -eq 0) { throw 'BULK Interface entry not found. Is the remote plugged in?' }
    foreach ($inst in $instances) {
        $service = (Get-ItemProperty $inst.PSPath -Name Service -ErrorAction SilentlyContinue).Service
        if ($service -ne 'WINUSB') {
            $lines += "SKIPPED one entry: its driver is '$service', not WINUSB"
            continue
        }
        $params = Join-Path $inst.PSPath 'Device Parameters'
        if (-not (Test-Path $params)) { $null = New-Item $params }
        $existing = (Get-ItemProperty $params -Name DeviceInterfaceGUIDs -ErrorAction SilentlyContinue).DeviceInterfaceGUIDs
        if ($existing) {
            $lines += "ALREADY SET: $($existing -join ', ')"
        } else {
            New-ItemProperty -Path $params -Name DeviceInterfaceGUIDs -PropertyType MultiString -Value @($guid) | Out-Null
            $lines += "ADDED DeviceInterfaceGUIDs = $guid"
        }
    }
    $lines += 'OK'
} catch {
    $lines += "FAILED: $($_.Exception.Message)"
}
$lines | Set-Content $result -Encoding utf8
