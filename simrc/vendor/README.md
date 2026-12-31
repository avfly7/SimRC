# Third-party code included in SimRC

Both are MIT licensed. Their LICENSE files sit next to the code.

| Folder | From | Version | What was copied |
|---|---|---|---|
| `dji_rc_emulator` | https://github.com/deviverr/DJI-RC-Emulator | commit af822124249769f3fbe45ec24e4cc57903e7d1f3 (newer than tag v1.2) | `src/duml.py` and `src/usb_transport.py`, unchanged |
| `vgamepad` | https://pypi.org/project/vgamepad/ (sdist sha256 6ac247e6441e194a0277b46f6f9abc02d7995de5ed8dc495b67eddd214364a88) | 0.2.0 | The Windows Python files and the 64-bit `ViGEmClient.dll`. The bundled driver installers and `setup.py` were left out. `__init__.py` was shortened to the Windows import only. |

SimRC sends the remote only two of the read requests that DJI-RC-Emulator knows about: stick calibration (0x38) and raw stick positions (0xF5). See `../rm330_reader.py`.
