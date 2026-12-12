from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
from shutil import copy2
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "dist" / "ILA_Scope"
ARCHIVE = ROOT / "dist" / "ILA_Scope_Offline.zip"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main(package_dir: str | None = None, archive_path: str | None = None) -> None:
    pkg = Path(package_dir).resolve() if package_dir else PKG
    archive = Path(archive_path).resolve() if archive_path else ARCHIVE
    exe = pkg / "ILA_Scope.exe"
    if not exe.is_file():
        raise SystemExit(f"PyInstaller output missing: {exe}")

    launcher = ROOT / "packaging" / "windows" / "Start_ILA_Scope.cmd"
    launcher_text = launcher.read_text(encoding="utf-8")
    if "vivado_path.txt" not in launcher_text or "--vivado-bat" not in launcher_text or "set /p" not in launcher_text.lower():
        raise SystemExit("Windows launcher must prompt for and pass a customer-local Vivado path")
    if (pkg / "config" / "vivado_path.txt").exists():
        raise SystemExit("Refusing to package a machine-local config/vivado_path.txt")

    files = {
        ROOT / "packaging" / "windows" / "ila_profile.yaml": pkg / "profiles" / "ila_profile.yaml",
        launcher: pkg / "Start_ILA_Scope.cmd",
        ROOT / "packaging" / "windows" / "README.md": pkg / "README.md",
        ROOT / "docs" / "ila-scope-manual.md": pkg / "docs" / "ila-scope-manual.md",
    }
    # Illustrated Chinese quick-start guide ships when the author-supplied DOCX
    # is kept in the repo (docs/user_guide.docx); skip silently for old trees.
    user_guide = ROOT / "docs" / "user_guide.docx"
    if user_guide.is_file():
        files[user_guide] = pkg / "docs" / "user_guide.docx"
    for source, target in files.items():
        if not source.is_file():
            raise SystemExit(f"required package input missing: {source}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.suffix.lower() == ".cmd":
            # cmd.exe requires an ASCII, BOM-free launcher with CRLF lines.
            text = source.read_text(encoding="utf-8").replace("\r\n", "\n")
            target.write_bytes(text.replace("\n", "\r\n").encode("ascii"))
        else:
            copy2(source, target)

    required = [
        pkg / "ILA_Scope.exe",
        pkg / "_internal",
        pkg / "Start_ILA_Scope.cmd",
        pkg / "README.md",
        pkg / "profiles" / "ila_profile.yaml",
        pkg / "docs" / "ila-scope-manual.md",
    ]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        raise SystemExit("package staging incomplete: " + ", ".join(missing))

    manifest = pkg / "SHA256SUMS.txt"
    rows = []
    runtime_dirs = {"work", "profiles", "config", ".Xil"}
    for path in sorted(p for p in pkg.rglob("*") if p.is_file() and p != manifest):
        if path.relative_to(pkg).parts[0] in runtime_dirs:
            continue
        rows.append(f"{sha256(path)}  {path.relative_to(pkg).as_posix()}")
    manifest.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")

    archive.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(p for p in pkg.rglob("*") if p.is_file()):
            zf.write(path, path.relative_to(pkg).as_posix())
    with ZipFile(archive) as zf:
        bad = zf.testzip()
        if bad:
            raise SystemExit(f"ZIP CRC check failed: {bad}")
        names = set(zf.namelist())
        for rel in (
            "ILA_Scope.exe",
            "Start_ILA_Scope.cmd",
            "README.md",
            "profiles/ila_profile.yaml",
            "docs/ila-scope-manual.md",
            "SHA256SUMS.txt",
        ):
            if rel not in names:
                raise SystemExit(f"ZIP missing required member: {rel}")
        count = len(names)
    print(f"PACKAGE_DIR={pkg}")
    print(f"PACKAGE_ZIP={archive}")
    print(f"PACKAGE_FILES={len(rows) + 1}")
    print(f"ZIP_ENTRIES={count}")
    print(f"ZIP_BYTES={archive.stat().st_size}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package-dir", help="PyInstaller onedir output to assemble")
    parser.add_argument("--archive", help="Destination ZIP path (defaults to dist/ILA_Scope_Offline.zip)")
    args = parser.parse_args()
    main(args.package_dir, args.archive)
