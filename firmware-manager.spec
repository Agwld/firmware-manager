# PyInstaller spec: python -m PyInstaller firmware-manager.spec
# Run tools/fetch_openblt.py and tools/fetch_openocd.py first (vendor/openblt, vendor/openocd).
from pathlib import Path

root = Path(SPECPATH)
vendor = root / "vendor" / "openblt"
datas = [(str(root / "src" / "firmware_manager" / "resources"), "firmware_manager/resources")]
if vendor.is_dir():
    datas.append((str(vendor), "openblt"))
openocd = root / "vendor" / "openocd"   # tools/fetch_openocd.py: ST-Link programming
if openocd.is_dir():
    datas.append((str(openocd), "openocd"))

from PyInstaller.utils.hooks import collect_submodules

a = Analysis(
    [str(root / "tools" / "launcher.py")],
    pathex=[str(root / "src")],
    datas=datas,
    # python-can loads its adapter drivers by name at run time, so PyInstaller can't see them
    hiddenimports=collect_submodules("can.interfaces"),
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.Qt3DCore", "PySide6.QtMultimedia"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="SUFST-FirmwareManager",
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="SUFST-FirmwareManager")
