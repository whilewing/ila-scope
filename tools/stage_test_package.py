"""Assemble the Windows test package WITHOUT producing a ZIP.

Same staging rules as packaging/windows/finalize_windows_package.py (launcher is
ASCII+CRLF, required files present, SHA256SUMS written), but the archive step is
skipped on purpose: the customer tests the folder in place.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from shutil import copy2

ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(pkg: Path) -> int:
    exe = pkg / "ILA_Scope.exe"
    if not exe.is_file():
        print(f"MISSING {exe}")
        return 2
    if (pkg / "config" / "vivado_path.txt").exists():
        print("REFUSE machine-local config/vivado_path.txt inside package")
        return 2

    launcher = ROOT / "packaging" / "windows" / "Start_ILA_Scope.cmd"
    text = launcher.read_text(encoding="utf-8")
    for probe in ("vivado_path.txt", "--vivado-bat", "set /p"):
        if probe not in text:
            print(f"LAUNCHER BAD: missing {probe}")
            return 2

    files = {
        ROOT / "packaging" / "windows" / "ila_profile.yaml": pkg / "profiles" / "ila_profile.yaml",
        launcher: pkg / "Start_ILA_Scope.cmd",
        ROOT / "packaging" / "windows" / "README.md": pkg / "README.md",
        ROOT / "docs" / "ila-scope-manual.md": pkg / "docs" / "ila-scope-manual.md",
    }
    for source, target in files.items():
        if not source.is_file():
            print(f"STAGING INPUT MISSING {source}")
            return 2
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.suffix.lower() == ".cmd":
            body = source.read_text(encoding="utf-8").replace("\r\n", "\n")
            target.write_bytes(body.replace("\n", "\r\n").encode("ascii"))
        else:
            copy2(source, target)

    required = [pkg / "ILA_Scope.exe", pkg / "_internal", pkg / "Start_ILA_Scope.cmd",
                pkg / "README.md", pkg / "profiles" / "ila_profile.yaml",
                pkg / "docs" / "ila-scope-manual.md"]
    missing = [str(p) for p in required if not p.exists()]
    if missing:
        print("INCOMPLETE: " + ", ".join(missing))
        return 2

    manifest = pkg / "SHA256SUMS.txt"
    # Runtime state must not be hashed: the app rewrites its profile, capture
    # CSVs/logs and .Xil caches as soon as the customer uses it, so including
    # them would make every post-use check report a false mismatch.
    runtime_dirs = {"work", "profiles", "config", ".Xil"}
    rows = []
    for path in sorted(p for p in pkg.rglob("*") if p.is_file() and p != manifest):
        rel = path.relative_to(pkg)
        if rel.parts and rel.parts[0] in runtime_dirs:
            continue
        rows.append(f"{sha256(path)}  {rel.as_posix()}")
    manifest.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")

    print(f"PACKAGE_DIR={pkg}")
    print(f"FILES={len(rows) + 1} (runtime dirs excluded from manifest)")
    print("ZIP=SKIPPED (test build, folder only)")
    return 0


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (
        ROOT / "dist" / "ILA_Scope_0.3.3_test_20261021" / "ILA_Scope"
    )
    raise SystemExit(main(target))
