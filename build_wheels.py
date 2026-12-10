#!/usr/bin/env python3
"""Build platform-specific (win_amd64) PEP 427 wheels for tkinter-embed.

Produces wheels that install:
  - _tkinter.pyd, tkinter/, and Tcl/Tk DLLs into platlib (target dir or site-packages)
  - tcl/ into <dist>.data/data/tcl/ (maps to <target>/tcl/ with --target ., or
    <sys.prefix>/tcl/ with normal site-packages install)

Usage:
    python build_wheels.py                  # Build wheels for all src3.* versions
    python build_wheels.py 3.13 3.14        # Build only specific versions
    python build_wheels.py --patch 1        # Set package patch version (e.g. 3.14.1)
    python build_wheels.py --no-trim        # Keep demos/nmake/.lib files
"""

import argparse
import base64
import csv
import hashlib
import io
import re
import struct
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).parent.resolve()
DIST_NAME = "tkinter-embed"
NORMALIZED_DIST_NAME = "tkinter_embed"
PLATFORM_TAG = "win_amd64"

NON_RUNTIME_EXTENSIONS = (".lib", ".sh", ".c", ".h", ".exe")
NON_RUNTIME_DIR_SEGMENTS = ("demos", "nmake")

WINDOWS_SYSTEM_DLLS = {
    "kernel32.dll",
    "advapi32.dll",
    "netapi32.dll",
    "user32.dll",
    "userenv.dll",
    "ws2_32.dll",
    "gdi32.dll",
    "winspool.drv",
    "shell32.dll",
    "ole32.dll",
    "comdlg32.dll",
    "comctl32.dll",
    "imm32.dll",
    "vcruntime140.dll",
    "ucrtbase.dll",
    "shlwapi.dll",
    "oleaut32.dll",
    "rpcrt4.dll",
    "msvcrt.dll",
}


def should_skip_member(relative_path: str) -> bool:
    """Return True for dev/demo files not needed at runtime (always keeps license.terms)."""
    normalized = relative_path.replace("\\", "/").strip("/")
    if not normalized:
        return True

    parts = [part.lower() for part in normalized.split("/")]
    filename = parts[-1]
    if filename == "license.terms":
        return False

    if any(seg in parts for seg in NON_RUNTIME_DIR_SEGMENTS):
        return True

    if filename.endswith(NON_RUNTIME_EXTENSIONS):
        return True

    return False


def normalize_output_path(relative_path: str) -> str:
    """Relocate demos/license.terms up one level when demos/ is stripped."""
    normalized = relative_path.replace("\\", "/")
    if normalized.lower().endswith("/demos/license.terms"):
        return normalized[: -len("/demos/license.terms")] + "/license.terms"
    return normalized


def read_pe_imports(data: bytes) -> list[str]:
    """Read imported DLL names from a Windows PE (.dll / .pyd) binary."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        return []
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off : pe_off + 4] != b"PE\x00\x00":
        return []
    num_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_size = struct.unpack_from("<H", data, pe_off + 20)[0]
    magic = struct.unpack_from("<H", data, pe_off + 24)[0]
    dd_off = pe_off + 24 + (112 if magic == 0x20B else 96)
    imp_rva, _ = struct.unpack_from("<II", data, dd_off + 8)
    if imp_rva == 0:
        return []

    sec_off = pe_off + 24 + opt_size
    sections = []
    for i in range(num_sec):
        s = sec_off + i * 40
        vsize, vrva, rsize, roff = struct.unpack_from("<IIII", data, s + 8)
        sections.append((vrva, max(vsize, rsize), roff))

    def rva_to_off(rva: int) -> int | None:
        for vrva, sz, roff in sections:
            if vrva <= rva < vrva + sz:
                return roff + (rva - vrva)
        return None

    off = rva_to_off(imp_rva)
    if off is None:
        return []

    imports = []
    while off + 20 <= len(data):
        _, _, _, name_rva, _ = struct.unpack_from("<IIIII", data, off)
        if name_rva == 0:
            break
        noff = rva_to_off(name_rva)
        if noff is None:
            break
        end = data.index(b"\x00", noff)
        imports.append(data[noff:end].decode("ascii", errors="ignore"))
        off += 20
    return imports


def check_wheel_dll_deps(wheel_path: Path) -> list[tuple[str, str]]:
    """Return list of (binary, missing_dll) for top-level .pyd/.dll files in wheel."""
    missing = []
    with zipfile.ZipFile(wheel_path, "r") as zf:
        bundled = {Path(n).name.lower() for n in zf.namelist()}
        for name in zf.namelist():
            if "/" not in name and name.lower().endswith((".pyd", ".dll")):
                for imp in read_pe_imports(zf.read(name)):
                    low = imp.lower()
                    if (
                        low.startswith("api-ms-")
                        or low.startswith("python3")
                        or low in WINDOWS_SYSTEM_DLLS
                        or low in bundled
                    ):
                        continue
                    missing.append((name, imp))
    return missing


def discover_versions() -> list[str]:
    versions = []
    for path in ROOT_DIR.iterdir():
        if path.is_dir():
            match = re.fullmatch(r"src(\d+\.\d+)", path.name)
            if match and (path / "tkinter_embed" / "data.zip").is_file():
                versions.append(match.group(1))
    return sorted(versions, key=lambda v: tuple(int(p) for p in v.split(".")))


def hash_bytes(data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    encoded = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return f"sha256={encoded}"


def build_metadata(python_version: str, package_version: str, readme: str) -> bytes:
    lines = [
        "Metadata-Version: 2.1",
        f"Name: {DIST_NAME}",
        f"Version: {package_version}",
        "Summary: Tkinter for Windows Embedded Python",
        "Author: Tanix",
        "Author-email: tanixlu@foxmail.com",
        f"Classifier: Programming Language :: Python :: {python_version}",
        "Classifier: Operating System :: Microsoft :: Windows",
        "Classifier: Topic :: Software Development",
        f"Requires-Python: =={python_version}.*",
        "Description-Content-Type: text/markdown",
        "",
        readme,
    ]
    return "\n".join(lines).encode("utf-8")


def build_wheel_file(py_tag: str) -> bytes:
    lines = [
        "Wheel-Version: 1.0",
        "Generator: tkinter-embed build_wheels.py",
        "Root-Is-Purelib: false",
        f"Tag: {py_tag}-{py_tag}-{PLATFORM_TAG}",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def build_wheel(
    python_version: str,
    patch_version: int,
    output_dir: Path,
    trim: bool = True,
) -> Path:
    major, minor = python_version.split(".")
    py_tag = f"cp{major}{minor}"
    package_version = f"{python_version}.{patch_version}"

    src_dir = ROOT_DIR / f"src{python_version}"
    data_zip_path = src_dir / "tkinter_embed" / "data.zip"
    if not data_zip_path.is_file():
        raise FileNotFoundError(
            f"Missing data.zip for Python {python_version}: {data_zip_path}"
        )

    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    dist_info = f"{NORMALIZED_DIST_NAME}-{package_version}.dist-info"
    data_dir = f"{NORMALIZED_DIST_NAME}-{package_version}.data/data"
    wheel_name = (
        f"{NORMALIZED_DIST_NAME}-{package_version}-{py_tag}-{py_tag}-{PLATFORM_TAG}.whl"
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    wheel_path = output_dir / wheel_name

    records: list[tuple[str, str, str]] = []
    written_paths: set[str] = set()
    skipped_count = 0

    def write_entry(zf: zipfile.ZipFile, arcname: str, data: bytes) -> None:
        arcname = arcname.replace("\\", "/")
        if arcname in written_paths:
            return
        written_paths.add(arcname)
        zf.writestr(arcname, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        records.append((arcname, hash_bytes(data), str(len(data))))

    prefix = f"{py_tag}/"
    with zipfile.ZipFile(wheel_path, "w") as wheel_zip:
        # 1. Repack runtime files from data.zip:
        #    - tcl/ goes into <dist>.data/data/tcl/ so both --target . and normal
        #      site-packages installs place tcl/ at sys.prefix/tcl/
        #    - _tkinter.pyd, tkinter/, and DLLs go into platlib root
        with zipfile.ZipFile(data_zip_path, "r") as data_zip:
            for info in data_zip.infolist():
                if info.is_dir() or not info.filename.startswith(prefix):
                    continue

                relative_path = info.filename[len(prefix) :]
                if not relative_path:
                    continue

                if trim and should_skip_member(relative_path):
                    skipped_count += 1
                    continue

                dest_path = (
                    normalize_output_path(relative_path) if trim else relative_path
                )
                if dest_path.startswith("tcl/"):
                    dest_path = f"{data_dir}/{dest_path}"
                write_entry(wheel_zip, dest_path, data_zip.read(info.filename))

        # 2. Keep empty tkinter_embed package for backwards compatibility
        init_file = src_dir / "tkinter_embed" / "__init__.py"
        init_bytes = init_file.read_bytes() if init_file.is_file() else b""
        write_entry(wheel_zip, f"{NORMALIZED_DIST_NAME}/__init__.py", init_bytes)

        # 3. Write PEP 427 .dist-info metadata
        write_entry(
            wheel_zip,
            f"{dist_info}/METADATA",
            build_metadata(python_version, package_version, readme),
        )
        write_entry(wheel_zip, f"{dist_info}/WHEEL", build_wheel_file(py_tag))
        write_entry(
            wheel_zip,
            f"{dist_info}/top_level.txt",
            b"_tkinter\ntkinter\ntkinter_embed\n",
        )

        # 4. Write RECORD (unhashed entry for RECORD itself)
        record_path = f"{dist_info}/RECORD"
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        for row in records:
            writer.writerow(row)
        writer.writerow((record_path, "", ""))
        wheel_zip.writestr(
            record_path,
            buf.getvalue().encode("utf-8"),
            compress_type=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        )

    size_mb = wheel_path.stat().st_size / (1024 * 1024)
    print(
        f"Built {wheel_path.name} "
        f"({size_mb:.2f} MB, {len(records)} files, trimmed {skipped_count} non-runtime files)"
    )
    missing_deps = check_wheel_dll_deps(wheel_path)
    if missing_deps:
        deps_str = ", ".join(f"{src} -> {dll}" for src, dll in missing_deps)
        print(f"  WARNING: Missing DLL dependencies in {wheel_path.name}: {deps_str}")
    return wheel_path


def main() -> None:
    available = discover_versions()
    parser = argparse.ArgumentParser(
        description="Build win_amd64 platform wheels for tkinter-embed."
    )
    parser.add_argument(
        "versions",
        nargs="*",
        help=f"Python versions to build (default: all discovered: {', '.join(available)})",
    )
    parser.add_argument(
        "--patch",
        type=int,
        default=0,
        help="Package patch version (e.g. 0 -> 3.14.0, default: 0)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT_DIR / "dist",
        help="Output directory for built wheels (default: ./dist)",
    )
    parser.add_argument(
        "--no-trim",
        action="store_true",
        help="Do not strip demos/nmake/.lib non-runtime files",
    )
    args = parser.parse_args()

    target_versions = args.versions or available
    for ver in target_versions:
        if ver not in available:
            raise SystemExit(
                f"Unknown Python version '{ver}'. Available: {', '.join(available)}"
            )

    for ver in target_versions:
        build_wheel(
            python_version=ver,
            patch_version=args.patch,
            output_dir=args.output_dir,
            trim=not args.no_trim,
        )


if __name__ == "__main__":
    main()
