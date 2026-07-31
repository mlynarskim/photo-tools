# Photo Tools

A simple desktop app to organize and deduplicate your photo and video collection.

![Photo Tools](assets/icon.png)

---

## Features

### Organize
- Scans a folder recursively for photos and videos
- Reads the capture date from **EXIF metadata** (photos) or **video metadata** — falls back to file date if unavailable
- Shows every detected file with its full source and destination path before moving anything
- Enables **Move Files** only after a complete scan
- **Stop** safely stops scanning or moving after the current file
- **Reverse Changes** restores files moved during the current app session to their original folders
- Moves files into a `YYYY/MM/` folder structure
- **Only existing folders** option — moves files only into folders that already exist at the destination

### Find Duplicates
- Groups files by size as a fast pre-filter
- Computes **MD5 hash** of file contents for exact comparison — the only reliable way to detect identical files
- Shows a complete preview with full paths before moving duplicates
- Enables **Move Files** only after a complete scan
- Supports **Stop** and **Reverse Changes**
- Keeps the oldest file as the original, moves the rest to a `Duplicates/` folder

### Supported formats
| Type | Formats |
|------|---------|
| Photos | JPG, JPEG, PNG, HEIC, HEIF, TIFF, WEBP, BMP, GIF, RAW, CR2, NEF, ORF, ARW, DNG |
| Videos | MP4, MOV, AVI, MKV, M4V, 3GP, WMV, FLV, MTS, M2TS, MPG, MPEG |

---

## Download

Go to the [Releases](../../releases) page and download the file for your system:

| System | File |
|--------|------|
| macOS | `Photo-Tools-macOS` |
| Windows | `Photo-Tools-Windows.exe` |
| Linux | `Photo-Tools-Linux` |

**macOS / Linux** — after downloading, make it executable:
```bash
chmod +x Photo-Tools-macOS   # or Photo-Tools-Linux
./Photo-Tools-macOS
```

On macOS you may also need to allow it in **System Settings → Privacy & Security**.

---

## Run from source

**Requirements:** Python 3.10+

```bash
git clone https://github.com/mlynarskim/photo-tools.git
cd photo-tools
python3 photo_tools_gui.py
```

**Optional dependencies** (improve date accuracy):
```bash
pip install Pillow        # reads EXIF date from photos
brew install ffmpeg       # reads recording date from videos (macOS)
sudo apt install ffmpeg   # (Linux)
```

Without these the app still works — it falls back to the file's modification date.

---

## Build locally

```bash
pip install pyinstaller pillow
pyinstaller --onefile --windowed --name "Photo-Tools" photo_tools_gui.py
# output in dist/
```

---

## Safety

- Files are **never deleted** — duplicates are moved to a folder, not removed
- Scanning never moves files
- Moving starts only after reviewing the scan results and clicking **Move Files**
- **Reverse Changes** never overwrites a file that already exists at its original path
- If two files would end up with the same name, the second one gets a `_1`, `_2` suffix

---

## License

MIT
