<p align="center"><img src="simrc/assets/logo.png" width="120" alt="SimRC logo"></p>

<h1 align="center">SimRC</h1>

<p align="center">Fly <b>Liftoff</b> with your stock <b>DJI RC</b> remote, over its USB-C cable.</p>

![SimRC window](docs/sticks.png)

SimRC reads the sticks and dials of a DJI RC (model **RM330**, the remote with the built-in screen) and passes them to Liftoff as an Xbox controller. Plug in the remote, double-click SimRC, and Liftoff opens once the remote is connected.

- **Your remote stays stock.** SimRC only *reads* the sticks. It never changes the remote, its firmware or its settings, and it needs no DJI account or app. The remote keeps working with your drone as before.
- **Works with Liftoff only, for now** (the Steam version on Windows 10 or 11, 64-bit).
- **Nothing goes online.** SimRC makes no network connections. Setup downloads three things (listed below), and that's all.
- Free and open source (MIT licence).
- **Early version.** It has been tested with one remote on one PC. If something doesn't work on yours, please open an issue.

> SimRC is an independent hobby project. It is not made by or affiliated with DJI or LuGus Studios. "DJI" and "Liftoff" are their owners' trademarks and are used here only to say what SimRC works with.

## What you need

- A DJI RC, model RM330. Look for the model number on the label under the remote. Other DJI remotes are not supported yet.
- A USB-C **data** cable. Some cables only charge.
- Mode 2 sticks (throttle on the left stick), the most common setup. Mode 1 isn't supported yet.
- Windows 10 or 11, 64-bit.
- Liftoff on Steam.
- About 5 minutes, and permission to approve one or two Windows administrator prompts.

## Install

1. Download SimRC: the green **Code** button, then **Download ZIP**.
2. Unzip it to a folder you'll keep, for example `Documents\SimRC`.
3. Double-click **Setup.cmd** and follow the steps in the window. If Windows asks whether to run it, choose **Run**. Setup is a plain text script, so you can open `setup\setup.ps1` in Notepad and read it first.

Setup goes one step at a time. Before every change to Windows it says what the change is and how to undo it, and you can say no. If you run Setup again, it skips the steps that are already done.

### What Setup changes

| Step | What happens | How to undo it |
|---|---|---|
| 1. Python | Downloads a private copy of Python and four libraries into the SimRC folder (`.venv`, `runtime`). It uses the official [uv](https://github.com/astral-sh/uv) tool and checks each download's fingerprint. Nothing system-wide. | Delete the folder. |
| 2. Virtual controller | Installs the [ViGEm Bus Driver](https://github.com/nefarius/ViGEmBus) 1.22.0 from its official GitHub page, after checking its signature. Skipped if you already have it. Its developer retired it in 2023: it still works and is signed through Microsoft's driver program, but gets no more updates. | Settings > Apps > Installed apps > ViGEm Bus Driver > Uninstall |
| 3. WinUSB | You attach Windows' own WinUSB driver to the remote's **BULK Interface** in Device Manager. Setup shows you each click. Only that one entry changes. Nothing is installed on the remote. | Device Manager: right-click BULK Interface > Uninstall device, then replug |
| 4. One registry value | Adds `DeviceInterfaceGUIDs` to that same BULK Interface entry, so SimRC can open it. Done by `setup\add-interface-guid.ps1` with your administrator OK. | Removed by the uninstall in step 3 |
| 5. Check | Reads the remote for one second to confirm everything works. | Nothing to undo |
| 6. Liftoff (optional) | Sets the four stick deadzones in Liftoff's Xbox controller profile from 25% to 0, and keeps a backup in `data\liftoff-backup`. | Uninstall.cmd puts the backup back |
| 7. Shortcut (optional) | Adds a SimRC shortcut to your desktop. | Delete it |

SimRC never starts with Windows, and it changes nothing else.

## Fly

1. Plug the remote into your PC and switch it on. Your drone stays off.
2. Double-click **SimRC** on your desktop.
3. SimRC opens Liftoff as soon as the remote is connected. If Liftoff is already open, SimRC joins it.
4. When you quit Liftoff, SimRC closes too.

### Controls

Sticks are Mode 2: the left stick is throttle (up and down) and yaw (left and right), and the right stick is pitch and roll. Mode 1 (throttle on the right stick) isn't supported yet. Inverting axes on the Sticks tab won't swap the sticks. With the default throttle setting, the left stick fully down is zero throttle, the middle is half and the top is full.

The remote's buttons don't reach the PC over USB, so **arm and disarm on the keyboard**. The two dials do reach it, and SimRC turns them into Liftoff actions:

| Dial | Flick | Hold |
|---|---|---|
| Left dial | Camera angle down / up | Same, for as long as you hold it |
| Right dial, left | Reset drone | Rewind |
| Right dial, right | Third-person view | Switch flight mode |

You can change these on the **Dials** tab.

### The SimRC window

![Dials tab](docs/dials.png)

- **Live inputs:** what the remote sends (grey) and what Liftoff gets (green), with the deadzone shaded.
- **Sticks:** deadzone, smoothing and invert for each axis.
- **Dials:** which action each dial flick and hold triggers.
- **Throttle:** full travel (the default), or centre zero.

Changes save as you make them. Closing the window keeps SimRC running in the tray, by the clock. Right-click the tray icon to quit.

## If something isn't right

- **The dial actions do nothing.** Click once inside Liftoff. Liftoff ignores controller buttons while its window isn't in front, and SimRC shows "Liftoff in the background" when that happens.
- **"Waiting for remote".** Check that the remote is on and that the cable carries data. Try another USB port. If the problem is new, run Setup again.
- **The remote turns itself back on.** That's normal while it's plugged into the PC, because USB powers it.
- **The signal drops.** SimRC centres the sticks and sets the throttle to zero, then reconnects by itself as soon as the remote answers again.
- **Liftoff sees two controllers, or none.** Turn off Steam Input for Liftoff: in Steam, right-click Liftoff > Properties > Controller > Disable Steam Input.
- **SimRC stopped starting after you moved its folder.** Run Setup again. It rebuilds SimRC's Python for the new place and offers to point your desktop shortcut there. Nothing else changes.
- **"Liftoff closed while starting".** Click **Launch Liftoff** to try again.
- **The window is taller than the screen.** This can happen on a 1080p screen with Windows display scaling at 175% or more. Lower the scaling to 150% in Settings > System > Display while you use SimRC.
- **SimRC shows an error and closes.** The details are in `data\logs\bridge.log`. Please include that file when you report the problem.

To attach a recording of your stick readings to a bug report, add `--record` to the end of the shortcut's Target. Each session then saves a file in `data\flights`. It holds stick positions and times, and nothing else.

## Uninstall

Double-click **Uninstall.cmd**. It removes the shortcut, puts back Liftoff's original deadzones and deletes SimRC's Python, settings and logs, asking before each one. It also shows the two Device Manager and Apps steps from the table above, for the drivers.

## How it works

The remote talks to the PC over the same USB link DJI's own software uses. SimRC sends it two read requests, for the stick calibration and the current stick positions, about 120 times a second. It never sends the commands that switch simulator modes or change settings. The positions go to a virtual Xbox 360 controller through the ViGEm Bus Driver, and Liftoff reads that controller.

## Credits

- The packet format for the remote comes from [DJI-RC-Emulator](https://github.com/deviverr/DJI-RC-Emulator) by deviver (MIT). Two of its files are included unchanged in `simrc/vendor`.
- The virtual controller code is [vgamepad](https://github.com/yannbouteiller/vgamepad) by Yann Bouteiller (MIT). Its Windows files are included in `simrc/vendor`.
- The [ViGEm Bus Driver](https://github.com/nefarius/ViGEmBus) is by Nefarius Software Solutions. Setup downloads it, and it is not included here.
- Python and its libraries are fetched by [uv](https://github.com/astral-sh/uv) from Astral.

See [simrc/vendor/README.md](simrc/vendor/README.md) for the exact versions.

## Licence

MIT. See [LICENSE](LICENSE).
