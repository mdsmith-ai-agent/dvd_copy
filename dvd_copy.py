#!/usr/bin/env python3
"""Copy DVDs to a destination folder, with Kodi/Jellyfin/Emby-compatible .nfo metadata.

Usage:
    python3 dvd_copy.py <destination>

The destination folder is created if necessary. Discs are mounted via udisks2 (udisksctl), 
so an active desktop session is required to avoid needing a password to mount.
Each disc is copied in its entirety to <destination>/<Title>/ and a VIDEO_TS.nfo file is written inside the VIDEO_TS folder.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

try:
    import readline
except ImportError:
    pass  # input() falls back to plain stdio reading

POLL_INTERVAL = 2.0
MAX_FOLDER_NAME = 100
ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def ensure_destination(path: Path) -> None:
    """Create the destination folder if needed and verify write access."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        sys.exit(f"Error: cannot create destination folder {path}: {exc}")
    if not path.is_dir():
        sys.exit(f"Error: destination {path} is not a directory")
    if not os.access(path, os.W_OK):
        sys.exit(f"Error: destination folder {path} is not writable")


def lsblk_info(device: Path) -> dict:
    """Return the `lsblk -J` entry for `device` ({} on error)."""
    try:
        result = subprocess.run(
            ["lsblk", "-J", "-b", "-o", "NAME,FSTYPE,MOUNTPOINTS", str(device)],
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError:
        sys.exit("Error: lsblk not found. Install the util-linux package.")
    if result.returncode != 0:
        return {}
    try:
        return json.loads(result.stdout)["blockdevices"][0]
    except (ValueError, KeyError, IndexError):
        return {}


def mounted_disc(entry: dict):
    """Return the mount point in an `lsblk` entry containing VIDEO_TS, else None."""
    for mountpoint in entry.get("mountpoints", []):
        if mountpoint and (Path(mountpoint) / "VIDEO_TS").is_dir():
            return Path(mountpoint)
    return None


def wait_for_disc():
    """Poll until a DVD is present, mount it via udisks2, return (device, mountpoint)."""
    print("Waiting for a DVD to be inserted...", flush=True)
    devices = sorted(Path("/dev").glob("sr*"))
    if not devices:
        sys.exit("Error: no optical drive found (/dev/sr*). "
                 "Connect a disk drive and try again.")
    while True:
        for device in devices:
            entry = lsblk_info(device)
            if entry.get("fstype") not in {"iso9660", "udf"}:
                continue
            mountpoint = mounted_disc(entry)
            if mountpoint:
                print(f"Disc detected: {device} mounted at {mountpoint}")
                return str(device), mountpoint
            print(f"Disc present in {device}; mounting...")
            result = subprocess.run(
                ["udisksctl", "mount", "-b", str(device)],
                capture_output=True, text=True, check=False,
            )
            if result.returncode != 0:
                print(f"Could not mount {device}: {result.stderr.strip() or 'unknown error'}")
                continue
            mountpoint = mounted_disc(lsblk_info(device))
            if mountpoint:
                print(f"Disc mounted: {device} at {mountpoint}")
                return str(device), mountpoint
            print(f"Mounted {device}, but no VIDEO_TS folder found yet.")
        time.sleep(POLL_INTERVAL)


def wait_until_disc_removed(device: str) -> None:
    """Poll until the device is no longer mounted."""
    print("Waiting for the disc to be ejected...", flush=True)
    while True:
        entry = lsblk_info(Path(device))
        if entry and not mounted_disc(entry):
            return
        time.sleep(POLL_INTERVAL)


def read_description() -> str:
    """Read a multi-line description; a line containing only '.' ends it."""
    print("Description (optional). Enter lines, then a line with only '.' to finish:")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if line.strip() == ".":
            break
        lines.append(line)
    return "\n".join(lines).strip()


def prompt_metadata():
    """Ask for a title (required), a year (optional) and a description (optional, multi-line)."""
    while True:
        title = input("Title: ").strip()
        if title:
            break
        print("Title must not be empty.")
    while True:
        year = input("Year (optional): ").strip()
        if not year or (year.isdigit() and len(year) == 4):
            break
        print("Year must be a 4-digit number or blank.")
    description = read_description()
    while description:
        print(f"\nDescription:\n{description}\n")
        if input("Is the description OK? [y/N]: ").strip().lower().startswith("y"):
            break
        description = read_description()
    return title, year, description


def sanitize_title(title: str) -> str:
    """Turn a title into a safe folder name."""
    cleaned = ILLEGAL_CHARS.sub(" ", title)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "Untitled"
    return cleaned[:MAX_FOLDER_NAME].strip(" .") or "Untitled"


def unique_folder(destination: Path, title: str) -> Path:
    """Return a non-existing folder path based on the sanitized title."""
    base = sanitize_title(title)
    candidate = destination / base
    suffix = 2
    while candidate.exists():
        candidate = destination / f"{base} {suffix}"
        suffix += 1
    return candidate


def format_size(num_bytes: int) -> str:
    """Format a byte count as e.g. '1.2 GB'."""
    if num_bytes >= 1024**3:
        return f"{num_bytes / 1024**3:.1f} GB"
    if num_bytes >= 1024**2:
        return f"{num_bytes / 1024**2:.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes} B"


def copy_disc(src: Path, dst: Path) -> None:
    """Copy the src tree to dst, contents only (no permissions/timestamps).

    Prints a progress bar to stderr after each file, based on the
    total size found by a pre-scan.
    """
    total = 0
    for dirpath, _dirnames, filenames in os.walk(src):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    done = 0
    for dirpath, _dirnames, filenames in os.walk(src):
        rel = Path(dirpath).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for name in filenames:
            source = Path(dirpath) / name
            stat = source.stat()
            shutil.copyfile(source, dst / rel / name)
            if total:
                done += stat.st_size
                percent = int(done * 100 / total)
                filled = percent * 20 // 100
                sys.stderr.write(
                    f"\rCopying [{'█' * filled}{'░' * (20 - filled)}] "
                    f"{percent}% ({format_size(done)} / {format_size(total)})\033[K"
                )
                sys.stderr.flush()
    if total:
        sys.stderr.write("\n")
        sys.stderr.flush()


def write_nfo(folder: Path, title: str, year: str, description: str) -> None:
    """Write a Kodi/Jellyfin/Emby-compatible VIDEO_TS.nfo inside VIDEO_TS/."""
    movie = ET.Element("movie")
    ET.SubElement(movie, "title").text = title
    if year:
        ET.SubElement(movie, "year").text = year
    if description:
        ET.SubElement(movie, "plot").text = description
    ET.SubElement(movie, "dateadded").text = datetime.now().strftime(
        "%Y-%m-%dT%H:%M:%S"
    )
    tree = ET.ElementTree(movie)
    ET.indent(tree, space="  ")
    tree.write(folder / "VIDEO_TS" / "VIDEO_TS.nfo", encoding="utf-8", xml_declaration=True)


def gdbus_call(object_path: str, method: str, *args: str):
    """Run one gdbus call on the system bus. Return the result or None on failure."""
    try:
        result = subprocess.run(
            ["gdbus", "call", "--system", "--dest", "org.freedesktop.UDisks2",
             "--object-path", object_path, "--method", method, *args],
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError:
        return None
    return result if result.returncode == 0 else None


def eject_disc(device: str) -> None:
    """Unmount, then eject via udisks2 (Drive.Eject)."""
    subprocess.run(
        ["udisksctl", "unmount", "-b", device],
        capture_output=True, text=True, check=False,
    )
    block = f"/org/freedesktop/UDisks2/block_devices/{Path(device).name}"
    result = gdbus_call(
        block, "org.freedesktop.DBus.Properties.Get",
        "org.freedesktop.UDisks2.Block", "Drive",
    )
    match = (
        re.search(r"(/org/freedesktop/UDisks2/drives/[^\s']+)", result.stdout)
        if result else None
    )
    if not match:
        print(f"Could not eject {device} automatically. "
              "Please eject the disc manually.")
        return
    if not gdbus_call(match.group(1), "org.freedesktop.UDisks2.Drive.Eject", "{}"):
        print(f"Could not eject {device} automatically. "
              "Please eject the disc manually.")


def ask_continue() -> bool:
    return input("Copy another disc? [y/N]: ").strip().lower().startswith("y")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Copy DVDs to a destination folder with an accompanying .nfo file."
    )
    parser.add_argument("destination", type=Path, help="destination folder")
    parser.add_argument(
        "--auto-eject", action="store_true",
        help="eject the disc automatically after each successful copy",
    )
    args = parser.parse_args()

    ensure_destination(args.destination)
    print(f"Destination: {args.destination}")

    try:
        while True:
            device, mountpoint = wait_for_disc()
            title, year, description = prompt_metadata()
            folder = unique_folder(args.destination, title)
            print(f"Copying {mountpoint} to {folder} ...")
            try:
                copy_disc(mountpoint, folder)
            except OSError as exc:
                print()
                print(f"Error: copy failed: {exc}")
                if not ask_continue():
                    break
                continue
            write_nfo(folder, title, year, description)
            print(f"Done: {folder}")

            if not args.auto_eject:
                input("\nPress Enter to eject the disc...")
            eject_disc(device)
            wait_until_disc_removed(device)

            if not ask_continue():
                break
    except (KeyboardInterrupt, EOFError):
        print()
        print("Exiting.")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
