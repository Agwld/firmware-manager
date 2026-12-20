# SUFST Firmware Manager

Desktop app for the Southampton University Formula Student Team to see what firmware is on every
PCB of the car and program any board over the car's CAN bus (or USB) without opening an enclosure or
plugging in an ST-Link.

![Home page](docs/home.png)

![Home page, light mode](docs/home-light.png)

## What it does

- **Home page.** A centred row of board cards (it becomes a carousel when there are more boards
  than fit). Each card shows the board's picture, the version on the car and a status:
  *Current*, *Update to vX*, *Last programming failed*, *Local build* or *No record*. Underneath are the
  latest programming from the whole team and the active firmware package. Right-click a card to edit it.
- **Light and dark mode**, switched from the header and remembered.
- **Firmware manager per board.** Lists the board's GitHub releases with notes and assets. Program
  any release, or a local `.srec` for testing. Progress, a full log and a cancel button are shown.
  Downgrades and pre-releases ask for confirmation.
- **Programming history.** Every attempt is recorded (version, file SHA-256, who, which PC, how, result)
  and can be exported to CSV.
- **Firmware packages.** A named set of versions the whole car should run, e.g. "FSG Endurance".
  The home page shows which boards don't match the active package and programs them in one go.
  "Snapshot car" makes a package from what is on the car now. (Stored as `suites.json`.)
- **Shared between everyone.** Boards, packages and history sync through a private GitHub repo, so
  every copy of the app shows the same state (see below).
- **Add and edit boards in the app**, with a picture, GitHub repo and CAN-S slot. The picture works
  best as a transparent PNG render of the board (e.g. exported from the PCB tool's 3D view): it is
  drawn borderless on the card.

![Firmware manager](docs/board.png)

## How programming works

Every board runs the [OpenBLT](https://github.com/feaser/openblt) bootloader. The app talks to it
with **LibOpenBLT**, the same library OpenBLT's own **BootCommander** tool is built on, using XCP:

| Link | Use | Notes |
|---|---|---|
| CAN | Car umbilical, all boards on CAN-S | Any adapter LibOpenBLT supports. On Windows: PEAK PCAN-USB, Kvaser, Vector, IXXAT, Lawicel CANUSB. Default 1 Mbit/s. |
| USB | Laptop plugged straight into a board | OpenBLT's USB device class (WinUSB) |
| Serial | UART | |
| TCP/IP | Future Wi-Fi OTA | |

The app ships with `libopenblt.dll` and calls it directly, so there is nothing to install or
choose. It mirrors BootCommander's sequence: connect, info-table check, erase in 32 KiB chunks,
program in 256 byte chunks, start the new firmware. Run with `--simulate` to try the app without
hardware.

### One bus, many boards

All boards share CAN-S, so each board's bootloader must use its **own XCP CAN id pair**. Bootloader
traffic lives in 0x7E4–0x7FE (lowest priority on the bus) as a **pool of 13 slots** that boards
claim: slot *n* uses CMD = 0x7E5 + 2n (PC → board, OpenBLT `BOOT_COM_CAN_RX_MSG_ID`) and
RESP = CMD + 1 (board → PC, `BOOT_COM_CAN_TX_MSG_ID`), 11-bit at 1 Mbit/s. `boards.yaml` stores just
`can_slot`; the app works out the ids. 0x7E4 is kept for app-level discovery and "enter bootloader"
requests (not used by the app yet). The app never sends XCP CONNECT to probe, because that reboots a
running board into its bootloader.
When you add or edit a board, the app shows which slots are free and which board holds each one,
and refuses duplicates. "Custom ids" is there for anything off-scheme. The ids must match the
board's bootloader build.

| Slot | CMD | RESP | Default claim |
|---|---|---|---|
| 0 | 0x7E5 | 0x7E6 | VCU (CAN, USB) |
| 1 | 0x7E7 | 0x7E8 | Dashboard (CAN, USB not yet confirmed) |
| 2–12 | 0x7E9…0x7FD | 0x7EA…0x7FE | free |

Each board also lists the links it can be programmed over, and the app stops you picking one it doesn't support.

If the board's application doesn't jump to the bootloader on request, the app keeps retrying the
connect for 30 s so you can power-cycle the board.

## Firmware releases

The app reads GitHub releases from each board's repo and programs the asset matching the board's
pattern (default `*.srec`; a `.zip` with a `.srec` inside also works). Releases without a programmable
file are shown greyed out. Each firmware repo needs a CI job that publishes `.srec` (and `.elf`,
`.bin`, `.zip`) on every version tag.

## Shared state

Settings → GitHub → **Shared state repo**, e.g. `Agwld/sufst-car-state` (keep it private). Each user
needs a GitHub token (fine-grained, *Contents: read and write* on that repo, plus read access to the
firmware repos) in Settings.

```
boards.yaml                          board list
suites.json                          firmware packages and the active one
flashes/2026/12/<id>__vcu.json        one file per programming attempt, never edited
```

- The app pulls on start, every 5 minutes, and after every programming run. "Sync now" is in the toolbar.
- Each programming record is a new file and its own commit ("VCU → v2.1.0 by adam via CAN"), so two people
  programming at once never conflict and the repo history doubles as an audit log.
- Offline (at the track), records queue locally and upload when you're back online.
- If two people edit the board list at the same time, the second save is refused, the other
  version is loaded, and the app asks you to redo the edit.
- The first PC to use an empty state repo seeds it with its board list.

Without a state repo the app works the same, but only for that PC.

## Running from source

```bash
pip install -e ".[dev]"
python tools/fetch_openblt.py      # downloads libopenblt.dll into vendor/openblt
python -m firmware_manager          # add --simulate to try it without hardware
```

User data (settings, local history cache, downloaded firmware, board pictures) lives in
`%LOCALAPPDATA%\SUFST-FirmwareManager`. Settings → "Open data folder" opens it.

## Building the Windows app

```bash
python tools/fetch_openblt.py
python -m PyInstaller firmware-manager.spec
```

The output is `dist/SUFST-FirmwareManager/SUFST-FirmwareManager.exe`. GitHub Actions does this on
every push and attaches a zip to a GitHub release whenever a `v*` tag is pushed.

## Tests

```bash
QT_QPA_PLATFORM=offscreen python -m pytest
```

Includes an end-to-end test that drives the real LibOpenBLT through a complete firmware update
against a simulated OpenBLT bootloader (`tests/xcp_sim.py`). On Linux, build `libopenblt.so` from
OpenBLT's `Host/Source/LibOpenBLT` and point `SUFST_FM_OPENBLT_DIR` at it to run that test (CI does
this).

## Layout

```
src/firmware_manager/
  config.py        boards (boards.yaml) and settings
  github.py        releases and downloads
  history.py       program history (SQLite)
  sharedstate.py   sync through the GitHub state repo
  suites.py        firmware packages (called suites in code)
  status.py        up to date / update available logic
  flasher/         libopenblt.py, simulated.py
  ui/              Qt windows and dialogs
tools/             fetch_openblt.py, PyInstaller launcher
tests/
```

## Licence note

OpenBLT, including LibOpenBLT, is GPLv3 (or a commercial licence from Feaser).
The Windows build bundles those binaries, so if the app is shared outside the team, distribute it
under GPLv3-compatible terms.
