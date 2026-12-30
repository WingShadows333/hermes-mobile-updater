#!/usr/bin/env python3
"""Keep the official Hermes Mobile APK installed and up to date without Google Play.

Two modes:

  --pull DIR      Download the newest APK split set for the package from Google
                  Play (via the anonymous Aurora-style token dispenser that
                  goopdl talks to), verify every file against goopdl's integrity
                  manifest, and leave the files in DIR for manual installation.

  (default)       Device mode: compare the versionCode installed on an adb-attached
                  phone with the one Play serves; if Play is newer, download +
                  verify and run `adb install-multiple -r -g`, then confirm the
                  installed versionCode equals the Play one.

Requirements: `goopdl` on PATH (or --goopdl) for Play metadata/downloads, and
`adb` (or --adb) in device mode. No Google account, no Play Store, no signing
changes — the APK is the one Google serves, byte for byte.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone

DEFAULT_PACKAGE = "ai.nousresearch.hermes.mobile"


def run(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def play_version(goopdl: str, package: str) -> tuple[str, int] | None:
    """(versionName, versionCode) that Play currently serves, or None."""
    out = run(goopdl, "info", package, timeout=240)
    text = out.stdout + out.stderr
    m = re.search(r"Version\s*[│|]\s*([0-9][^\s│|]*)\s*\((\d+)\)", text)
    return (m.group(1), int(m.group(2))) if m else None


def verify_manifest(directory: str, manifest: dict) -> bool:
    """Every manifest entry must match size and base64url(sha256), unpadded."""
    files = manifest.get("files") or []
    if not files:
        return False
    for f in files:
        path = os.path.join(directory, os.path.basename(f["path"]))
        if not os.path.exists(path) or os.path.getsize(path) != f.get("size"):
            return False
        digest = hashlib.sha256(open(path, "rb").read()).digest()
        if base64.urlsafe_b64encode(digest).decode().rstrip("=") != f["digest"]:
            return False
    return True


def download(goopdl: str, package: str, version_code: int, directory: str) -> list[str] | None:
    """Download + verify the split set; return APK paths or None on failure."""
    shutil.rmtree(directory, ignore_errors=True)
    os.makedirs(directory, exist_ok=True)
    manifest_path = os.path.join(directory, "manifest.json")
    res = run(goopdl, "download", package, "-o", directory, "--splits",
              "--version", str(version_code), "--integrity-manifest", manifest_path,
              timeout=900)
    try:
        manifest = json.load(open(manifest_path))
    except (OSError, ValueError):
        return None
    if res.returncode != 0 or not verify_manifest(directory, manifest):
        return None
    return sorted(os.path.join(directory, os.path.basename(f["path"]))
                  for f in manifest["files"])


def adb(adb_path: str, serial: str, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return run(adb_path, "-s", serial, *args, timeout=timeout)


def installed_version(adb_path: str, serial: str, package: str) -> int | None:
    out = adb(adb_path, serial, "shell",
              f"dumpsys package {package} | grep -m1 versionCode=", timeout=60).stdout
    m = re.search(r"versionCode=(\d+)", out)
    return int(m.group(1)) if m else None


def load_state(path: str) -> dict:
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return {}


def save_state(path: str, state: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, path)


def pull_mode(args) -> int:
    pv = play_version(args.goopdl, args.package)
    if not pv:
        print("Could not read the Play version (dispenser rate-limited? retry later).",
              file=sys.stderr)
        return 2
    name, vc = pv
    target = os.path.join(args.pull, f"{args.package}-{vc}")
    apks = download(args.goopdl, args.package, vc, target)
    if not apks:
        print("Download or verification failed; nothing saved.", file=sys.stderr)
        return 1
    print(f"{args.package} {name} (versionCode {vc}) -> {target}")
    for p in apks:
        print(f"  {os.path.basename(p)}  {os.path.getsize(p)} bytes")
    print("Install on a connected phone with:\n  "
          f"adb install-multiple -r -g {' '.join(apks)}")
    return 0


def watch_mode(args) -> int:
    state = load_state(args.state)
    state["last_check"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cur = installed_version(args.adb, args.serial, args.package)
    if cur is None:
        save_state(args.state, state)
        if not args.quiet:
            print(f"{args.package} is not installed on {args.serial}.")
        return 0
    pv = play_version(args.goopdl, args.package)
    if not pv:
        state["fail_count"] = state.get("fail_count", 0) + 1
        save_state(args.state, state)
        print(f"Play version lookup failed ({state['fail_count']}x); installed versionCode {cur}.")
        return 2
    name, vc = pv
    if vc <= cur:
        state.update(fail_count=0, installed_vc=cur)
        save_state(args.state, state)
        if not args.quiet:
            print(f"Up to date: {name} (versionCode {cur}).")
        return 0
    if args.dry_run:
        print(f"Update available: {name} (versionCode {vc}); {cur} installed.")
        return 0
    apks = download(args.goopdl, args.package, vc, os.path.join(args.work, str(vc)))
    if not apks:
        state["fail_count"] = state.get("fail_count", 0) + 1
        save_state(args.state, state)
        print(f"Download or verification failed for versionCode {vc}; still on {cur}.")
        return 1
    res = adb(args.adb, args.serial, "install-multiple", "-r", "-g", *apks, timeout=900)
    new = installed_version(args.adb, args.serial, args.package)
    if res.returncode != 0 or new != vc:
        state["fail_count"] = state.get("fail_count", 0) + 1
        save_state(args.state, state)
        print(f"Install failed for versionCode {vc} (installed {new}). "
              f"{(res.stdout or res.stderr).strip()[-300:]}")
        return 1
    state.update(fail_count=0, installed_vc=vc, installed_name=name)
    save_state(args.state, state)
    print(f"Updated to {name} (versionCode {vc}); verified installed {new}.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--package", default=DEFAULT_PACKAGE)
    p.add_argument("--goopdl", default="goopdl")
    p.add_argument("--adb", default="adb")
    p.add_argument("--pull", metavar="DIR", help="download + verify only, into DIR")
    p.add_argument("--serial", help="adb serial (device mode)")
    p.add_argument("--work", default=os.path.expanduser("~/.cache/hermes-mobile-updater"))
    p.add_argument("--state", default=os.path.expanduser("~/.cache/hermes-mobile-updater/state.json"))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--quiet", action="store_true")
    args = p.parse_args()
    if args.pull:
        return pull_mode(args)
    if not args.serial:
        p.error("device mode needs --serial (or use --pull DIR)")
    return watch_mode(args)


if __name__ == "__main__":
    sys.exit(main())
