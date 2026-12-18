"""Patch portable zip with Local Agent security/autostart files (no storage wipe)."""
from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "dist" / "DongdaemunReceiving-offline-portable-win-x64-v0.2.0.zip"
OUT = ROOT / "dist" / "DongdaemunReceiving-offline-portable-win-x64-v0.2.1.zip"

UPDATES: dict[str, Path] = {
    "DongdaemunReceiving/backend/app/main.py": ROOT / "backend/app/main.py",
    "DongdaemunReceiving/backend/app/agent_security.py": ROOT / "backend/app/agent_security.py",
    "DongdaemunReceiving/backend/app/agent_middleware.py": ROOT / "backend/app/agent_middleware.py",
    "DongdaemunReceiving/backend/app/pair_ui.py": ROOT / "backend/app/pair_ui.py",
    "DongdaemunReceiving/packaging/install-autostart.ps1": ROOT / "packaging/install-autostart.ps1",
    "DongdaemunReceiving/packaging/uninstall-autostart.ps1": ROOT / "packaging/uninstall-autostart.ps1",
    "DongdaemunReceiving/packaging/install-autostart.bat": ROOT / "packaging/install-autostart.bat",
    "DongdaemunReceiving/packaging/uninstall-autostart.bat": ROOT / "packaging/uninstall-autostart.bat",
    "DongdaemunReceiving/packaging/show-pairing-code.ps1": ROOT / "packaging/show-pairing-code.ps1",
    "DongdaemunReceiving/packaging/show-pairing-code.bat": ROOT / "packaging/show-pairing-code.bat",
    "DongdaemunReceiving/packaging/start.ps1": ROOT / "packaging/start.ps1",
    "DongdaemunReceiving/packaging/TOKEN_STORAGE.md": ROOT / "packaging/TOKEN_STORAGE.md",
    "DongdaemunReceiving/packaging/create-desktop-shortcut.ps1": ROOT
    / "packaging/create-desktop-shortcut.ps1",
}


def main() -> None:
    if not SRC.is_file():
        raise SystemExit(f"missing source zip: {SRC}")
    for path in UPDATES.values():
        if not path.is_file():
            raise SystemExit(f"missing file: {path}")

    replace_names = set(UPDATES)
    tmp = OUT.with_suffix(".partial.zip")
    if tmp.exists():
        tmp.unlink()

    print(f"source={SRC} size={SRC.stat().st_size}")
    copied = 0
    skipped = 0
    with zipfile.ZipFile(SRC, "r") as zin, zipfile.ZipFile(
        tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
    ) as zout:
        for info in zin.infolist():
            if info.filename in replace_names:
                skipped += 1
                continue
            data = zin.read(info.filename)
            new_info = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
            new_info.compress_type = zipfile.ZIP_DEFLATED
            new_info.external_attr = info.external_attr
            zout.writestr(new_info, data)
            copied += 1
            if copied % 500 == 0:
                print(f"  copied {copied}…")
        for arc, path in UPDATES.items():
            data = path.read_bytes()
            zout.writestr(arc, data)
            print(f"  + {arc} ({len(data)} bytes)")

    if OUT.exists():
        OUT.unlink()
    tmp.rename(OUT)
    print(f"DONE copied={copied} skipped={skipped} out={OUT} size={OUT.stat().st_size}")


if __name__ == "__main__":
    main()
