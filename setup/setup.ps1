# SimRC setup. Started by Setup.cmd. Safe to run again: finished steps are skipped.
#
# What it does, one step at a time, asking before anything that changes Windows:
#   1. Gets a private copy of Python for SimRC, inside this folder (nothing system-wide).
#   2. Installs the ViGEm Bus Driver if it is missing (virtual Xbox controller). Asks first.
#   3. Helps you attach Windows' own WinUSB driver to the remote's "BULK Interface". Guided.
#   4. Adds one registry value to that same entry so SimRC can find it. Asks first (admin).
#   5. Checks that SimRC can read the remote.
#   6. Optionally sets Liftoff's Xbox-controller stick deadzones to zero (backup kept).
#   7. Optionally adds a SimRC shortcut to your desktop.
#
# Nothing is ever written to the remote. It stays stock and keeps working with your drone.

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root 'runtime'
$Venv = Join-Path $Root '.venv'
$Python = Join-Path $Venv 'Scripts\python.exe'
$PythonW = Join-Path $Venv 'Scripts\pythonw.exe'
$Data = Join-Path $Root 'data'

$UvVersion = '0.13.7'
$UvUrl = "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
$UvSha256 = '0cdc5b38fe5a8168ed6a25814f5ba43c21d313dd3187314fccb37b7cec46e021'
$ViGEmUrl = 'https://github.com/nefarius/ViGEmBus/releases/download/v1.22.0/ViGEmBus_1.22.0_x64_x86_arm64.exe'
$ViGEmSize = 6278576
$RemoteBulk = 'USB\VID_2CA3&PID_1023&MI_01'
$LiftoffInput = Join-Path $env:USERPROFILE 'AppData\LocalLow\LuGus Studios\Liftoff\InputSettings'

. (Join-Path $PSScriptRoot 'liftoff-deadzones.ps1')
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'

function Say($text) { Write-Host $text }
function Title($n, $text) { Write-Host ''; Write-Host "  Step $n of 7: $text" -ForegroundColor Cyan; Write-Host '' }
function Good($text) { Write-Host "  OK  $text" -ForegroundColor Green }
function Warn($text) { Write-Host "  !   $text" -ForegroundColor Yellow }
function Bad($text) { Write-Host "  X   $text" -ForegroundColor Red }
function Ask($question) {
    while ($true) {
        $a = Read-Host "  $question [y/n]"
        if ($a -match '^(y|yes)$') { return $true }
        if ($a -match '^(n|no)$') { return $false }
    }
}
function Wait-Enter($text) { [void](Read-Host "  $text Then press Enter") }
function Stop-Setup($text) {
    Write-Host ''
    Bad $text
    Say '  Setup stopped. Nothing else was changed. You can run Setup again at any time.'
    exit 1
}

function Get-BulkInterface {
    Get-PnpDevice -InstanceId "$RemoteBulk*" -ErrorAction SilentlyContinue |
        Where-Object { $_.Present } | Select-Object -First 1
}
function Get-DeviceService($instanceId) {
    (Get-PnpDeviceProperty -InstanceId $instanceId -KeyName DEVPKEY_Device_Service -ErrorAction SilentlyContinue).Data
}
function Test-InterfaceGuid($instanceId) {
    $key = "HKLM:\SYSTEM\CurrentControlSet\Enum\$instanceId\Device Parameters"
    $v = (Get-ItemProperty $key -Name DeviceInterfaceGUIDs -ErrorAction SilentlyContinue).DeviceInterfaceGUIDs
    return [bool]$v
}

Clear-Host
Say ''
Say '  SimRC setup'
Say '  Fly Liftoff with a stock DJI RC (RM330) over its USB-C cable.'
Say ''
Say '  SimRC only reads the remote''s sticks and dials. It never changes the remote,'
Say '  its firmware or its settings, so it keeps working with your drone.'
Say '  It works with Liftoff only, for now.'
Say ''
Say '  This takes about 5 minutes. Before each change to Windows you are told what it is'
Say '  and how to undo it, and you can say no. You will see one or two Windows'
Say '  "Do you want to allow this app to make changes" prompts.'
Say ''
Wait-Enter 'Ready?'

# --- checks ---------------------------------------------------------------------------
if (-not [Environment]::Is64BitOperatingSystem) { Stop-Setup 'SimRC needs 64-bit Windows 10 or 11.' }
if ([Environment]::OSVersion.Version.Major -lt 10) { Stop-Setup 'SimRC needs Windows 10 or 11.' }

# --- 1. Python ----------------------------------------------------------------------------
Title 1 'SimRC''s own copy of Python'
$pythonOk = $false
if (Test-Path $Python) {
    & $Python -I -c "import tkinter, usb, libusb, pystray, PIL" 2>$null
    $pythonOk = ($LASTEXITCODE -eq 0)
}
if ($pythonOk) {
    Good 'Already set up.'
} else {
    Say '  SimRC runs on Python. Setup downloads its own copy into this folder, using the'
    Say "  official uv tool ($UvVersion, checked against its published fingerprint). This does"
    Say '  not touch any other Python on your PC. About 60 MB.'
    Say ''
    $uv = Join-Path $Runtime 'uv\uv.exe'
    if (-not (Test-Path $uv)) {
        New-Item -ItemType Directory -Force (Join-Path $Runtime 'uv') | Out-Null
        $zip = Join-Path $Runtime 'uv.zip'
        Say '  Downloading uv...'
        try { Invoke-WebRequest -Uri $UvUrl -OutFile $zip -UseBasicParsing }
        catch { Stop-Setup "The download failed: $($_.Exception.Message). Check your internet connection." }
        $hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
        if ($hash -ne $UvSha256) { Remove-Item $zip; Stop-Setup 'The downloaded uv did not match its fingerprint, so it was deleted.' }
        Expand-Archive $zip -DestinationPath (Join-Path $Runtime 'uv') -Force
        Remove-Item $zip
    }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Runtime 'python'
    $env:UV_CACHE_DIR = Join-Path $Runtime 'cache'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:UV_NO_CONFIG = '1'
    Say '  Getting Python 3.14...'
    # --clear replaces a broken copy, for example after the SimRC folder was moved.
    & $uv venv $Venv --python 3.14 --clear --quiet
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'Python could not be set up.' }
    Say '  Getting the four libraries SimRC uses (pinned versions, fingerprints checked)...'
    & $uv pip install --python $Python --require-hashes -r (Join-Path $Root 'requirements.txt') --quiet
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'The libraries could not be installed.' }
    & $Python -I -c "import tkinter, usb, libusb, pystray, PIL"
    if ($LASTEXITCODE -ne 0) { Stop-Setup 'Python was set up but a library is missing.' }
    Good 'Python is ready.'
}

# --- 2. ViGEm Bus Driver ---------------------------------------------------------------------
Title 2 'Virtual Xbox controller (ViGEm Bus Driver)'
if (Get-Service ViGEmBus -ErrorAction SilentlyContinue) {
    Good 'Already installed.'
} else {
    Say '  Liftoff sees SimRC as an Xbox controller. That needs the ViGEm Bus Driver, a'
    Say '  free driver used by many controller tools.'
    Say ''
    Say '  Please know: its developer retired it in 2023. It still works, is signed through'
    Say '  Microsoft''s driver program, and is the standard way to do this, but it gets no'
    Say '  more updates. Setup downloads the official 1.22.0 installer from its GitHub page'
    Say '  and checks its signature. The installer then asks for administrator rights.'
    Say '  Undo: Settings > Apps > Installed apps > ViGEm Bus Driver > Uninstall.'
    Say ''
    if (-not (Ask 'Install the ViGEm Bus Driver now?')) { Stop-Setup 'SimRC cannot work without the ViGEm Bus Driver.' }
    $dl = Join-Path $Runtime 'downloads'
    New-Item -ItemType Directory -Force $dl | Out-Null
    $exe = Join-Path $dl 'ViGEmBus_1.22.0_x64_x86_arm64.exe'
    Say '  Downloading...'
    try { Invoke-WebRequest -Uri $ViGEmUrl -OutFile $exe -UseBasicParsing }
    catch { Stop-Setup "The download failed: $($_.Exception.Message)" }
    $sig = Get-AuthenticodeSignature $exe
    if ((Get-Item $exe).Length -ne $ViGEmSize -or $sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Nefarius') {
        Remove-Item $exe
        Stop-Setup 'The installer did not pass the size and signature check, so it was deleted.'
    }
    Good 'Signature checked (Nefarius Software Solutions). Starting the installer: follow its steps.'
    Start-Process $exe -Wait
    if (Get-Service ViGEmBus -ErrorAction SilentlyContinue) { Good 'ViGEm Bus Driver installed.' }
    else { Stop-Setup 'The ViGEm Bus Driver does not seem to be installed. If the installer asked to restart, restart and run Setup again.' }
}

# --- 3. The remote and WinUSB -------------------------------------------------------------------
Title 3 'Connect the remote'
Say '  Plug the DJI RC into this PC with a USB-C data cable (the port on the remote''s'
Say '  bottom edge) and switch the remote on. Your drone stays off.'
Say ''
$bulk = Get-BulkInterface
while (-not $bulk) {
    Wait-Enter 'Plug in and switch on the remote.'
    $bulk = Get-BulkInterface
    if (-not $bulk) { Warn 'Windows does not see the remote yet. Try another cable (some only charge) or another USB port.' }
}
Good 'Windows sees the remote.'

$service = Get-DeviceService $bulk.InstanceId
if ($service -eq 'WINUSB') {
    Good 'The BULK Interface already uses WinUSB.'
} else {
    Say ''
    Say '  The remote has a part called "BULK Interface" that Windows leaves without a driver.'
    Say '  Next you attach Windows'' own WinUSB driver to it, in Device Manager. This changes'
    Say '  nothing on the remote and only affects that one entry.'
    Say '  Undo: Device Manager, right-click BULK Interface, Uninstall device, replug.'
    Say ''
    Say '  Device Manager opens now. In it:'
    Say '    1. Open "Other devices" and right-click "BULK Interface" (it has a yellow mark).'
    Say '       Only that entry. Leave "DJI RC" and "ADB Interface" alone.'
    Say '    2. Click "Update driver", then "Browse my computer for drivers".'
    Say '    3. Click "Let me pick from a list of available drivers on my computer".'
    Say '    4. If asked for a device type, pick "Universal Serial Bus devices", then Next.'
    Say '    5. On the left pick "WinUsb Device", on the right pick "WinUsb Device", then Next.'
    Say '    6. Windows warns that it can''t confirm the driver is compatible. Click Yes.'
    Say '    7. When it says the driver was installed, click Close.'
    Say ''
    Start-Process devmgmt.msc
    while ($true) {
        Wait-Enter 'Do the steps above in Device Manager.'
        $bulk = Get-BulkInterface
        if ($bulk -and (Get-DeviceService $bulk.InstanceId) -eq 'WINUSB') { break }
        Warn 'The BULK Interface does not use WinUSB yet. Check the steps, or replug the remote and look again.'
        if (-not (Ask 'Try again?')) { Stop-Setup 'The WinUSB step was not finished.' }
    }
    Good 'The BULK Interface now uses WinUSB.'
}

# --- 4. Interface registry value ------------------------------------------------------------------
Title 4 'Let SimRC find the BULK Interface'
if (Test-InterfaceGuid $bulk.InstanceId) {
    Good 'Already set.'
} else {
    Say '  WinUSB needs one registry value on that same BULK Interface entry so programs can'
    Say '  open it. A short script adds it (setup\add-interface-guid.ps1, readable in Notepad).'
    Say '  It touches only that entry. Windows asks for administrator rights.'
    Say '  Undo: the same Device Manager uninstall as in step 3 removes it.'
    Say ''
    if (-not (Ask 'Add the registry value now?')) { Stop-Setup 'SimRC cannot open the remote without it.' }
    $script = Join-Path $PSScriptRoot 'add-interface-guid.ps1'
    try {
        Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"")
    } catch { Stop-Setup 'The administrator prompt was declined.' }
    $result = Join-Path $PSScriptRoot 'last-result.txt'
    if (Test-Path $result) { Get-Content $result | ForEach-Object { Say "      $_" } }
    if (-not (Test-InterfaceGuid $bulk.InstanceId)) { Stop-Setup 'The registry value was not added.' }
    Good 'Added.'
    Say ''
    Wait-Enter 'Unplug the remote, wait two seconds, plug it back in.'
}

# --- 5. Read test ----------------------------------------------------------------------------------
Title 5 'Check that SimRC can read the remote'
$ok = $false
while (-not $ok) {
    & $Python -I (Join-Path $Root 'simrc\check_setup.py')
    $ok = ($LASTEXITCODE -eq 0)
    if (-not $ok) {
        if (-not (Ask 'Replug the remote and try again?')) { Stop-Setup 'SimRC could not read the remote.' }
    }
}

# --- 6. Liftoff ---------------------------------------------------------------------------------------
Title 6 'Liftoff'
$installed = (Get-ItemProperty 'HKCU:\Software\Valve\Steam\Apps\410340' -Name Installed -ErrorAction SilentlyContinue).Installed
if ($installed -eq 1) { Good 'Liftoff is installed in Steam.' }
else { Warn 'Liftoff was not found in Steam. SimRC opens it through Steam once it is installed.' }

Say ''
Say '  Liftoff gives Xbox controllers a 25% stick deadzone, which feels dead in the middle'
Say '  with an RC remote. SimRC can set the four stick deadzones to zero. This changes'
Say '  Liftoff''s Xbox controller profile, which is shared with any real Xbox controller.'
Say '  A backup is kept in data\liftoff-backup. Undo: Uninstall.cmd, or copy the backup back.'
Say ''
$profiles = @()
if (Test-Path $LiftoffInput) {
    $profiles = Get-ChildItem $LiftoffInput -Recurse -Filter *.inputsettings |
        Where-Object { (Get-Content $_.FullName -Raw) -match '<hardwareIdentifier>WindowsXInputGamepadGamepad</hardwareIdentifier>' }
}
if (-not $profiles) {
    Warn 'Liftoff has no Xbox controller profile yet. Fly once with SimRC, quit Liftoff, then'
    Warn 'run Setup again to do this step. Or set the deadzones in Liftoff''s own settings.'
} elseif (Get-Process Liftoff -ErrorAction SilentlyContinue) {
    Warn 'Liftoff is open. Quit it and run Setup again to do this step.'
} elseif (Ask 'Set Liftoff''s Xbox stick deadzones to zero?') {
    foreach ($p in $profiles) {
        Set-ZeroStickDeadzones $p.FullName (Join-Path $Data 'liftoff-backup')
    }
}

# --- 7. Shortcut -----------------------------------------------------------------------------------------
Title 7 'Desktop shortcut'
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop 'SimRC.lnk'
$shell = New-Object -ComObject WScript.Shell
$make = $false
if (Test-Path $lnk) {
    $old = $shell.CreateShortcut($lnk)
    if ($old.TargetPath -eq $PythonW) {
        Good 'A SimRC shortcut is already on your desktop.'
    } else {
        Warn 'The SimRC shortcut on your desktop opens SimRC from another folder'
        Warn '(for example where this folder used to be).'
        $make = Ask 'Point it at this folder instead?'
    }
} else {
    $make = Ask 'Add a SimRC shortcut to your desktop?'
}
if ($make) {
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = $PythonW
    $s.Arguments = "`"$(Join-Path $Root 'simrc\app.py')`" --launch-liftoff"
    $s.WorkingDirectory = Join-Path $Root 'simrc'
    $s.IconLocation = (Join-Path $Root 'simrc\assets\icon.ico') + ',0'
    $s.Description = 'Opens SimRC, then Liftoff'
    $s.Save()
    Good 'Shortcut ready.'
}

Write-Host ''
Write-Host '  All set.' -ForegroundColor Green
Say ''
Say '  To fly: plug in and switch on the remote, then double-click SimRC. SimRC opens'
Say '  Liftoff as soon as the remote is connected (or joins Liftoff if it is already open),'
Say '  and closes itself when you quit Liftoff.'
Say ''
Say '  Arm and disarm on the keyboard: the remote''s buttons do not reach the PC. The dials'
Say '  do: see the Dials tab in SimRC. If the dial actions stop working, click inside Liftoff.'
Say ''
exit 0
