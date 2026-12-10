#!/usr/bin/env python3
"""Build and publish win_amd64 PEP 427 wheels for tkinter-embed.

Fetches official CPython Windows AMD64 tcltk.msi packages directly from
python.org, caches them locally under .cache/ (gitignored), builds trimmed
win_amd64 wheels, and enforces git-clean/git-pushed + up-to-date wheel checks
before publishing.

Usage:
    python build.py build                         # Build all supported versions (patch 0)
    python build.py build 3.13 3.14 --patch 2     # Build specific versions with patch 2
    python build.py build --offline --patch 2     # Build using cached MSIs only
    python build.py publish --patch 2             # Verify git, auto-build if stale, publish via uv
    python build.py publish --patch 2 --dry-run   # Verify everything without uploading
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).parent.resolve()
CACHE_DIR = ROOT_DIR / ".cache"
MSI_CACHE_DIR = CACHE_DIR / "msi"
EXTRACTED_CACHE_DIR = CACHE_DIR / "extracted"
VERSIONS_CACHE_FILE = CACHE_DIR / "versions.json"

DIST_NAME = "tkinter-embed"
NORMALIZED_DIST_NAME = "tkinter_embed"
PLATFORM_TAG = "win_amd64"

DEFAULT_MINORS = ["3.8", "3.9", "3.10", "3.11", "3.12", "3.13", "3.14", "3.15"]
PYTHON_WINDOWS_DOWNLOADS_URL = "https://www.python.org/downloads/windows/"
PYTHON_FTP_BASE = "https://www.python.org/ftp/python"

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


def version_tuple(ver: str) -> tuple[int, ...]:
    return tuple(int(p) for p in ver.split("."))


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


def fetch_latest_versions(minors: list[str], offline: bool = False) -> dict[str, str]:
    """Resolve latest official 64-bit Windows CPython release for each minor version."""
    cached: dict[str, str] = {}
    if VERSIONS_CACHE_FILE.is_file():
        try:
            cached = json.loads(VERSIONS_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            cached = {}

    # Also inspect already-extracted cache dirs as fallback
    if EXTRACTED_CACHE_DIR.is_dir():
        for d in EXTRACTED_CACHE_DIR.iterdir():
            if d.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", d.name):
                minor = ".".join(d.name.split(".")[:2])
                if minor not in cached or version_tuple(d.name) > version_tuple(cached[minor]):
                    cached[minor] = d.name

    if offline:
        resolved = {}
        for m in minors:
            if m not in cached:
                raise SystemExit(
                    f"Offline mode: no cached release found for Python {m} under {CACHE_DIR}"
                )
            resolved[m] = cached[m]
        return resolved

    print(f"Checking latest Windows AMD64 releases from {PYTHON_WINDOWS_DOWNLOADS_URL} ...")
    req = urllib.request.Request(
        PYTHON_WINDOWS_DOWNLOADS_URL,
        headers={"User-Agent": "tkinter-embed-builder/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    found: dict[str, list[str]] = {}
    pattern = re.compile(
        r"https://www\.python\.org/ftp/python/(\d+\.\d+\.\d+)/python-\1-amd64\.exe"
    )
    for match in pattern.finditer(html):
        full = match.group(1)
        minor = ".".join(full.split(".")[:2])
        found.setdefault(minor, []).append(full)

    resolved: dict[str, str] = {}
    for m in minors:
        candidates = found.get(m, [])
        if candidates:
            latest = max(set(candidates), key=version_tuple)
            resolved[m] = latest
            cached[m] = latest
        elif m in cached:
            print(f"  Note: Python {m} not listed on downloads page; using cached {cached[m]}")
            resolved[m] = cached[m]
        else:
            raise SystemExit(f"Could not find a 64-bit Windows release for Python {m}")

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    VERSIONS_CACHE_FILE.write_text(
        json.dumps(dict(sorted(cached.items(), key=lambda kv: version_tuple(kv[0]))), indent=2),
        encoding="utf-8",
    )
    return resolved


def ensure_extracted_tcltk(full_version: str, offline: bool = False) -> Path:
    """Download and extract official amd64/tcltk.msi into .cache/ if not already cached."""
    extract_dir = EXTRACTED_CACHE_DIR / full_version
    marker = extract_dir / ".complete"
    if marker.is_file() and (extract_dir / "DLLs").is_dir() and (extract_dir / "tcl").is_dir():
        return extract_dir

    msi_path = MSI_CACHE_DIR / f"tcltk-{full_version}.msi"
    if not msi_path.is_file():
        if offline:
            raise SystemExit(f"Offline mode: missing cached MSI {msi_path}")
        MSI_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        url = f"{PYTHON_FTP_BASE}/{full_version}/amd64/tcltk.msi"
        print(f"Downloading {url} ...")
        tmp_path = msi_path.with_suffix(".msi.part")
        req = urllib.request.Request(url, headers={"User-Agent": "tkinter-embed-builder/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_path, "wb") as dst:
            shutil.copyfileobj(resp, dst)
        tmp_path.replace(msi_path)

    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    print(f"Extracting {msi_path.name} -> {extract_dir} ...")
    res = subprocess.run(
        ["msiexec.exe", "/a", str(msi_path), "/qn", f"TARGETDIR={extract_dir}"],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"msiexec failed (exit {res.returncode}) for {msi_path}: {res.stderr or res.stdout}"
        )

    # Remove the redundant copy of .msi that msiexec /a places in TARGETDIR
    for copied_msi in extract_dir.glob("*.msi"):
        copied_msi.unlink(missing_ok=True)

    marker.write_text(full_version, encoding="utf-8")
    return extract_dir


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
        "Generator: tkinter-embed build.py",
        "Root-Is-Purelib: false",
        f"Tag: {py_tag}-{py_tag}-{PLATFORM_TAG}",
        "",
    ]
    return "\n".join(lines).encode("utf-8")


def wheel_filename(python_version: str, patch_version: int) -> str:
    major, minor = python_version.split(".")
    py_tag = f"cp{major}{minor}"
    package_version = f"{python_version}.{patch_version}"
    return f"{NORMALIZED_DIST_NAME}-{package_version}-{py_tag}-{py_tag}-{PLATFORM_TAG}.whl"


def is_wheel_up_to_date(
    wheel_path: Path, python_version: str, patch_version: int, readme: str
) -> bool:
    """Verify wheel exists and its embedded METADATA matches current README.md."""
    if not wheel_path.is_file():
        return False
    package_version = f"{python_version}.{patch_version}"
    expected_metadata = build_metadata(python_version, package_version, readme)
    metadata_member = f"{NORMALIZED_DIST_NAME}-{package_version}.dist-info/METADATA"
    try:
        with zipfile.ZipFile(wheel_path, "r") as zf:
            if metadata_member not in zf.namelist():
                return False
            return zf.read(metadata_member) == expected_metadata
    except zipfile.BadZipFile:
        return False


def build_wheel(
    python_version: str,
    full_version: str,
    patch_version: int,
    output_dir: Path,
    trim: bool = True,
    offline: bool = False,
) -> Path:
    extract_dir = ensure_extracted_tcltk(full_version, offline=offline)
    major, minor = python_version.split(".")
    py_tag = f"cp{major}{minor}"
    package_version = f"{python_version}.{patch_version}"

    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    dist_info = f"{NORMALIZED_DIST_NAME}-{package_version}.dist-info"
    data_dir = f"{NORMALIZED_DIST_NAME}-{package_version}.data/data"
    output_dir.mkdir(parents=True, exist_ok=True)
    wheel_path = output_dir / wheel_filename(python_version, patch_version)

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

    def collect_source_files() -> list[tuple[str, Path]]:
        items: list[tuple[str, Path]] = []
        # 1. DLLs/* -> root (platlib)
        dlls_dir = extract_dir / "DLLs"
        for p in sorted(dlls_dir.iterdir()):
            if p.is_file():
                items.append((p.name, p))
        # 2. Lib/tkinter/** -> tkinter/**
        tk_dir = extract_dir / "Lib" / "tkinter"
        for p in sorted(tk_dir.rglob("*")):
            if p.is_file():
                items.append((f"tkinter/{p.relative_to(tk_dir).as_posix()}", p))
        # 3. tcl/** -> tcl/**
        tcl_dir = extract_dir / "tcl"
        for p in sorted(tcl_dir.rglob("*")):
            if p.is_file():
                items.append((f"tcl/{p.relative_to(tcl_dir).as_posix()}", p))
        return items

    with zipfile.ZipFile(wheel_path, "w") as wheel_zip:
        for relative_path, src_file in collect_source_files():
            if trim and should_skip_member(relative_path):
                skipped_count += 1
                continue

            dest_path = normalize_output_path(relative_path) if trim else relative_path
            if dest_path.startswith("tcl/"):
                dest_path = f"{data_dir}/{dest_path}"
            write_entry(wheel_zip, dest_path, src_file.read_bytes())

        # Empty tkinter_embed package for backwards compatibility
        write_entry(wheel_zip, f"{NORMALIZED_DIST_NAME}/__init__.py", b"")

        # PEP 427 .dist-info metadata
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

        # RECORD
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
        f"Built {wheel_path.name} (from CPython {full_version}, "
        f"{size_mb:.2f} MB, {len(records)} files, trimmed {skipped_count})"
    )
    missing_deps = check_wheel_dll_deps(wheel_path)
    if missing_deps:
        deps_str = ", ".join(f"{src} -> {dll}" for src, dll in missing_deps)
        raise RuntimeError(f"Missing DLL dependencies in {wheel_path.name}: {deps_str}")
    return wheel_path


def verify_git_clean_and_pushed() -> None:
    """Ensure git working tree is clean and current branch is pushed to its upstream."""
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
    )
    if status.returncode != 0:
        raise SystemExit(f"Failed to run 'git status': {status.stderr.strip()}")
    if status.stdout.strip():
        raise SystemExit(
            "Refusing to publish: git working tree has uncommitted changes.\n"
            "Please commit and push your changes first (or pass --allow-dirty to override):\n"
            + status.stdout.strip()
        )

    ahead = subprocess.run(
        ["git", "rev-list", "--count", "@{u}..HEAD"],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
    )
    if ahead.returncode != 0:
        raise SystemExit(
            f"Refusing to publish: could not check upstream sync ({ahead.stderr.strip()}).\n"
            "Push your branch to origin first (or pass --allow-dirty to override)."
        )
    ahead_count = int(ahead.stdout.strip() or "0")
    if ahead_count > 0:
        raise SystemExit(
            f"Refusing to publish: local branch is {ahead_count} commit(s) ahead of upstream.\n"
            "Run 'git push' first so GitHub and PyPI stay in sync."
        )
    print("Git check passed: working tree is clean and synced with upstream.")


def cmd_build(args: argparse.Namespace) -> list[Path]:
    minors = args.versions or DEFAULT_MINORS
    resolved = fetch_latest_versions(minors, offline=args.offline)

    if args.clean and args.output_dir.is_dir():
        for old in args.output_dir.glob("*.whl"):
            old.unlink()

    built: list[Path] = []
    for minor in minors:
        whl = build_wheel(
            python_version=minor,
            full_version=resolved[minor],
            patch_version=args.patch,
            output_dir=args.output_dir,
            trim=not args.no_trim,
            offline=args.offline,
        )
        built.append(whl)
    return built


def cmd_publish(args: argparse.Namespace) -> None:
    if not args.allow_dirty:
        verify_git_clean_and_pushed()

    minors = args.versions or DEFAULT_MINORS
    resolved = fetch_latest_versions(minors, offline=args.offline)
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")

    wheels_to_publish: list[Path] = []
    for minor in minors:
        whl = args.output_dir / wheel_filename(minor, args.patch)
        if not args.force_rebuild and is_wheel_up_to_date(whl, minor, args.patch, readme):
            print(f"Up-to-date: {whl.name}")
        else:
            reason = "missing" if not whl.is_file() else "stale (README/metadata changed)"
            if args.force_rebuild:
                reason = "forced rebuild"
            print(f"Rebuilding {whl.name} ({reason}) ...")
            whl = build_wheel(
                python_version=minor,
                full_version=resolved[minor],
                patch_version=args.patch,
                output_dir=args.output_dir,
                trim=not args.no_trim,
                offline=args.offline,
            )
        wheels_to_publish.append(whl)

    wheel_args = [str(w) for w in wheels_to_publish]
    if args.tool == "uv":
        cmd = ["uv", "publish"]
        if args.token:
            cmd += ["--token", args.token]
        cmd += wheel_args
    else:
        cmd = [sys.executable, "-m", "twine", "upload"]
        token = args.token or os.environ.get("UV_PUBLISH_TOKEN")
        if token:
            cmd += ["-u", "__token__", "-p", token]
        cmd += wheel_args

    display_cmd = [
        "<REDACTED>" if (i > 0 and cmd[i - 1] in ("--token", "-p")) else c
        for i, c in enumerate(cmd)
    ]
    print("Publish command:", " ".join(display_cmd))

    if args.dry_run:
        print("Dry-run complete: no files were uploaded.")
        return

    res = subprocess.run(cmd, cwd=ROOT_DIR)
    if res.returncode != 0:
        raise SystemExit(res.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch official CPython tcltk, build win_amd64 wheels, and publish to PyPI."
    )
    sub = parser.add_subparsers(dest="command")

    def add_common_args(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "versions",
            nargs="*",
            help=f"Python minor versions (default: {', '.join(DEFAULT_MINORS)})",
        )
        p.add_argument(
            "--patch",
            type=int,
            default=0,
            help="Package patch version (e.g. 2 -> 3.14.2, default: 0)",
        )
        p.add_argument(
            "--output-dir",
            type=Path,
            default=ROOT_DIR / "dist",
            help="Output directory for built wheels (default: ./dist)",
        )
        p.add_argument(
            "--offline",
            action="store_true",
            help="Use cached MSIs in .cache/ without querying python.org",
        )
        p.add_argument(
            "--no-trim",
            action="store_true",
            help="Do not strip demos/nmake/.lib non-runtime files",
        )

    p_build = sub.add_parser("build", help="Download/cache official tcltk and build wheels")
    add_common_args(p_build)
    p_build.add_argument(
        "--clean",
        action="store_true",
        help="Remove existing .whl files in output directory before building",
    )

    p_pub = sub.add_parser(
        "publish",
        help="Verify git is clean & pushed, auto-build missing/stale wheels, and publish",
    )
    add_common_args(p_pub)
    p_pub.add_argument(
        "--tool",
        choices=["uv", "twine"],
        default="uv",
        help="Upload tool to use (default: uv)",
    )
    p_pub.add_argument(
        "--token",
        default=None,
        help="PyPI API token (defaults to UV_PUBLISH_TOKEN env var)",
    )
    p_pub.add_argument(
        "--force-rebuild",
        action="store_true",
        help="Always rebuild wheels before publishing even if metadata matches",
    )
    p_pub.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Skip git clean & upstream sync checks",
    )
    p_pub.add_argument(
        "--dry-run",
        action="store_true",
        help="Run all checks and builds without uploading",
    )

    args = parser.parse_args()
    if args.command == "build":
        cmd_build(args)
    elif args.command == "publish":
        cmd_publish(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
