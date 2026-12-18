# PyInstaller spec: python -m PyInstaller firmware-manager.spec
# Run tools/fetch_openblt.py first so vendor/openblt holds libopenblt.dll and BootCommander.exe.
from pathlib import Path

root = Path(SPECPATH)
vendor = root / "vendor" / "openblt"
datas = [(str(root / "src" / "firmware_manager" / "resources"), "firmware_manager/resources")]
if vendor.is_dir():
    datas.append((str(vendor), "openblt"))

a = Analysis(
    [str(root / "tools" / "launcher.py")],
    pathex=[str(root / "src")],
    datas=datas,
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
