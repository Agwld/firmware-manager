# SUFST Firmware Manager

Desktop app for the Southampton University Formula Student Team to see what firmware is on every
PCB of the car and program any board over the car's CAN bus (or USB) without opening an enclosure or
plugging in an ST-Link.

![Home page](docs/home.png)

![Home page, light mode](docs/home-light.png)

## What it does

- **Home page.** A centred row of board cards (a carousel when there are more boards than fit).
  Each card shows the board's picture, a live dot (answering on the bus or not), the version on
  the board and a status: *Latest*, *N newer builds*, *Local build*, *Unrecorded version*, *Last
  programming failed* or *No record*. Underneath: what the team programmed recently, and the **car
  state** (matches a saved package, or what changed since the last one was loaded). Right-click
  the car state to copy what every board runs, for a test log or the team chat.
- **Board page.** Every GitHub build of the board's repo (one per commit, from CI) and every tagged
  release, newest first, with a branch filter. Commits that failed to build or failed checks are
  marked and can't be tagged. Program any build, or your own local build. Right-click a version to
  see what changed since the build on the car, or open it on GitHub.
- **Program your build.** With the board's repo cloned through *Open code*, the board page offers
  the newest build in the repo's build folder, and looks again whenever you come back to the app.
  From VS Code, `SUFST-FirmwareManager --program` does the same (see below). Any build file can
  also be dropped on a board card or a board's page, or picked with Ctrl+O; a file that looks like
  another board's build (its repo, or a GitHub build of that board) gets a note before programming.
- **Programming** happens in the confirm dialog: the safety box turns into progress and a log in
  place. A failed run can be tried again right there; the laptop is kept awake meanwhile.
- **Programming history.** Every attempt is recorded (version, file SHA-256, who, which PC, how,
  result). Right-click an entry to program that version again (roll back after a test). A version
  someone programmed with an ST-Link can be recorded from what the board reports.
- **Firmware packages.** A named state of the whole car: an exact build for every board, planned by
  hand (e.g. *Launch control*, *Driverless*). Loading one programs only the boards that differ, and
  offers to try again for boards that were off. Each package keeps its exact files, so it still loads
  after GitHub has deleted old CI builds (90 days). Download gives a zip with a manifest.
- **Works offline at the track.** The versions lists and every file the packages need are kept on
  the PC, and programming records upload when you're back online.
- **Shared between everyone.** Boards, packages and history sync through a private GitHub repo, so
  every copy of the app shows the same state (see below).
- **Team roles.** team.json in the shared state repo gives each GitHub username a role: Viewer
  (sees everything), Programmer (also programs boards and loads packages) or Admin (also edits
  boards, packages, bootloaders, tools and the team, and tags releases). Admins edit it on the Team
  page. With no list, everyone has every permission; people not on a list are viewers. The app
  hides what a role can't do; give viewers read-only access to the state repo on GitHub so the
  shared state is protected outside the app too.
- **Bootloaders.** A page in the header holds one OpenBLT bootloader (.elf) per chip family. Boards
  with no bootloader, or an older one, are marked on their card and page, which install it over an
  ST-Link, using the OpenOCD that ships inside the app. The ST-Link reads the chip, the
  app picks the matching file and writes the board's CAN IDs into a settings block at the end of the
  bootloader (docs/bootloader-settings.md). The bootloader finds its CAN pins, buses and bitrates by listening. ST-Link is also a
  programming link next to CAN, USB, Serial and OTA.
- **Add and edit boards in the app**, with a picture and GitHub repo. Bootloader CAN IDs are assigned automatically. The
  picture works best as a transparent PNG render of the board (e.g. exported from the PCB tool's 3D
  view): it is drawn borderless on the card.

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

## Builds and releases

Each firmware repo's CI (`.github/workflows/firmware.yml`) builds every commit and uploads the
image as an artifact named `<file>--<image hash>`. The app lists one build per commit, named by its
short hash; tagging a build (*Tag as release…* on the board page, only for builds that passed every
check) turns it into a GitHub release named e.g. `v2.1`, with notes generated by GitHub.

A local build (a file you built yourself) is recorded with the commit it was built on and its
uncommitted changes, and its exact file is kept in the shared repo, so it can be programmed again
or put in a package.

## Working from VS Code

Add a task to the board's workspace (`.vscode/tasks.json`, keep it out of git if you like):

```json
{
  "label": "Program board",
  "type": "process",
  "command": "C:/Program Files/SUFST-FirmwareManager/SUFST-FirmwareManager.exe",
  "args": ["--program", "${workspaceFolder}"]
}
```

The app works out the board from the repo's GitHub remote, finds the newest build in the build
folder and opens the program dialog (nothing is programmed without a click). `--file <path>`
programs a specific file. Only one copy of the app runs: a second launch hands over to the first.

## Shared state

The shared state repo is `Agwld/sufst-car-state` (private; changeable only in the hidden developer
settings). Each person signs in with **Sign in to GitHub** in Settings; their account needs write
access to that repo and read access to the firmware repos.

```
boards.yaml                          board list
packages.json                          firmware packages and the one last loaded
libraries.json                       tools and libraries shown on their own screen
flashes/2026/12/<id>__vcu.json        one file per programming attempt, never edited
binaries/<image hash>.srec           exact files of local builds and of package builds
```

- The app pulls on start, every 5 minutes, and after every programming run. Click the sync status
  in the footer (or press F5) to sync now.
- Each programming record is a new file and its own commit ("VCU → v2.1.0 by adam via CAN"), so two people
  programming at once never conflict and the repo history doubles as an audit log.
- Offline (at the track), records queue locally and upload when you're back online.
- If two people edit the board list or the packages at the same time, the second save is refused,
  the other version is loaded, and a pop-up asks you to make your change again.
- The first PC to use an empty state repo seeds it with its board list.

Without a state repo the app works the same, but only for that PC.

## Running from source

```bash
pip install -e ".[dev]"
python tools/fetch_openblt.py      # downloads libopenblt.dll into vendor/openblt
python tools/fetch_openocd.py      # downloads OpenOCD (ST-Link) into vendor/openocd
python -m firmware_manager          # add --simulate to try it without hardware (one run only)
python -m firmware_manager --check  # says whether LibOpenBLT, OpenOCD and the PEAK driver load
```

User data (settings, local history cache, downloaded firmware, board pictures) lives in
`%LOCALAPPDATA%\SUFST-FirmwareManager`. Settings → "Open data folder" opens it.

## Building the Windows app

```bash
python tools/fetch_openblt.py
python tools/fetch_openocd.py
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
  packages.py        firmware packages
  status.py        what a board's tile says
  localbuild.py    where a local build came from (commit, changes, CI match)
  handoff.py       --program from the IDE, single instance
  flasher/         libopenblt.py, simulated.py
  ui/              Qt windows and dialogs
tools/             fetch_openblt.py, PyInstaller launcher
tests/
```

## Licence note

OpenBLT, including LibOpenBLT, is GPLv3 (or a commercial licence from Feaser).
The Windows build bundles those binaries, so if the app is shared outside the team, distribute it
under GPLv3-compatible terms.
