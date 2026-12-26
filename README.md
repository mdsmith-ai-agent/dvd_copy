# dvd_copy

A Linux command-line tool that copies DVDs to a destination folder and writes a `.nfo` metadata file (Kodi/Jellyfin/Emby-compatible) for each disc.

## Requirements

- Linux with Python 3.9+
- `udisks2` (provides `udisksctl`) and `gdbus` (from GLib) for mounting and
  ejecting, and `lsblk` (from util-linux) for detecting disc presence —
  present by default on desktop installs.

## Usage

```sh
python3 dvd_copy.py [--auto-eject] <destination>
```

For example:

```sh
python3 dvd_copy.py ~/dvds
python3 dvd_copy.py --auto-eject ~/dvds
```

`--auto-eject` ejects the disc automatically after each successful copy.

The destination folder is created if it does not exist.

## Process

1. Waits until a DVD-Video disc is present in an optical drive
   (polling `lsblk -J` for an `iso9660`/`udf` filesystem), mounts it with
   `udisksctl mount`, and confirms a `VIDEO_TS` folder in the mount point.
2. Asks for a **title** (required), a **year** (optional) and a
   **description** (optional).
3. Creates `<destination>/<Title>/` (title is sanitized for use as a folder name).
4. Copies the disc into that folder, preserving its structure.
5. Writes `VIDEO_TS.nfo` inside the `VIDEO_TS` folder, with `<title>`,
   `<year>` (if given), `<plot>` (the description) and `<dateadded>` tags.
6. After the copy, prompts you to eject the disc, unmounts and ejects it. Can continue with another disc or exit.

Press `Ctrl-C` at any time to exit.

## Creation
Code was created primarily through Muse Glimmer 1.5, with manual code review. Code is not exactly how I would write it, but it's decent, simple, and worked fine for the job I had.
