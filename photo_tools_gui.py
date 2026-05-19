#!/usr/bin/env python3
"""
Photo Tools GUI — sort and deduplicate photos and videos.
Requires only built-in tkinter. Optional: Pillow (EXIF), ffmpeg (video dates).
"""

import base64
import hashlib
import io
import json
import shutil
import subprocess
import sys
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, scrolledtext, ttk
import tkinter as tk

APP_ICON_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAABMUlEQVR42u2asQ3CMBAAUzMENWIk"
    "6kzCTBmCGRiAmg2CXERCIiH222//O3eSCwok7mQg8WcYAAAAAAAAFLnen3PqOqx4NyFKyLuOcOgA"
    "JeVdRug6gIac+UiWpdVjeJQvFsGzfHaEGh8ukPX+9/izikXQkI1FKr8VoXkACVL5tQjN5Pc4j5Mo"
    "RGqA5Aha8kF4b8VEMB9AIr4XIuc3oGkAifxahJx/gaoB/sk/XvP0/fp0uWVHULke0Nj6QX5ZQXxt"
    "Sb4KZgNsyedGcBkgdgdsRegiQBCLke86QOxyGaCUvFYEdgABCNA2QGyEbq4DJBHcXwmm3gh1dy9Q"
    "+27QRQCt8wDTAbRPhFwE0DwTrDIfsHwqXGU4Yn0u4C6AxmSoi/EYA1JG5DwsceynyQAAAAAA6vMB"
    "zjleWAlAggAAAAAASUVORK5CYII="
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tiff", ".tif",
                    ".webp", ".bmp", ".gif", ".raw", ".cr2", ".nef", ".orf", ".arw", ".dng"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".3gp", ".wmv",
                    ".flv", ".mts", ".m2ts", ".mpg", ".mpeg"}
ALL_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

# ---------------------------------------------------------------------------
# Organize logic
# ---------------------------------------------------------------------------

def get_exif_date(path: Path) -> datetime | None:
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS
        with Image.open(path) as img:
            exif_data = img._getexif()
            if not exif_data:
                return None
            for tag_id, value in exif_data.items():
                if TAGS.get(tag_id) == "DateTimeOriginal":
                    return datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return None

def get_video_date(path: Path) -> datetime | None:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
            capture_output=True, text=True, timeout=10
        )
        tags = json.loads(result.stdout).get("format", {}).get("tags", {})
        for key in ("creation_time", "com.apple.quicktime.creationdate"):
            if key in tags:
                for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
                    try:
                        return datetime.strptime(tags[key][:26], fmt)
                    except ValueError:
                        continue
    except Exception:
        pass
    return None

def get_file_date(path: Path) -> datetime:
    stat = path.stat()
    ts = min(stat.st_mtime, stat.st_ctime) if stat.st_ctime else stat.st_mtime
    return datetime.fromtimestamp(ts)

def get_media_date(path: Path) -> datetime:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return get_exif_date(path) or get_file_date(path)
    if ext in VIDEO_EXTENSIONS:
        return get_video_date(path) or get_file_date(path)
    return get_file_date(path)

def find_media(source: Path, skip_dir: Path | None = None) -> list[Path]:
    files = []
    for item in source.rglob("*"):
        if item.is_file() and item.suffix.lower() in ALL_EXTENSIONS:
            if skip_dir is None or not item.is_relative_to(skip_dir):
                files.append(item)
    return sorted(files)

def unique_dest(dest_path: Path) -> Path:
    if not dest_path.exists():
        return dest_path
    stem, suffix, parent = dest_path.stem, dest_path.suffix, dest_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1

def run_organize(source: Path, dest: Path, dry_run: bool, no_new_dirs: bool, log) -> None:
    files = find_media(source)
    if not files:
        log("No photos or videos found.")
        return

    photos = [f for f in files if f.suffix.lower() in IMAGE_EXTENSIONS]
    videos = [f for f in files if f.suffix.lower() in VIDEO_EXTENSIONS]
    log(f"Found {len(photos)} photos and {len(videos)} videos.")
    if dry_run:
        log("Preview mode — no files will be moved.\n")

    moved = skipped = errors = 0
    for f in files:
        try:
            date = get_media_date(f)
            target_dir = dest / str(date.year) / f"{date.month:02d}"
            target_path = unique_dest(target_dir / f.name)
            rel = f.relative_to(source) if f.is_relative_to(source) else f

            if not target_dir.exists() and no_new_dirs:
                log(f"  Skipped (folder missing): {rel}")
                skipped += 1
                continue

            log(f"  {'[preview] ' if dry_run else ''}→ {target_dir.relative_to(dest) / f.name}")
            if not dry_run:
                target_dir.mkdir(parents=True, exist_ok=True)
                if f.resolve() == target_path.resolve():
                    skipped += 1
                    continue
                shutil.move(str(f), str(target_path))
            moved += 1
        except Exception as e:
            log(f"  ERROR: {f.name} — {e}")
            errors += 1

    log(f"\nDone: moved {moved}, skipped {skipped}, errors {errors}.")

    if not dry_run:
        log("\nRemoving empty folders...")
        removed = 0
        for dirpath in sorted(source.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if not dirpath.is_dir() or dirpath == source:
                continue
            if not any(True for _ in dirpath.rglob("*") if _.is_file()):
                try:
                    shutil.rmtree(dirpath)
                    log(f"  Removed: {dirpath.name}/")
                    removed += 1
                except Exception as e:
                    log(f"  ERROR removing {dirpath.name}: {e}")
        log(f"Removed {removed} empty folders." if removed else "No empty folders found.")

# ---------------------------------------------------------------------------
# Duplicates logic
# ---------------------------------------------------------------------------

def file_hash(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def run_find_duplicates(source: Path, dupes_dest: Path, dry_run: bool, log, progress_cb) -> None:
    files = find_media(source, dupes_dest)
    if not files:
        log("No files found.")
        return

    log(f"Found {len(files)} files. Grouping by size...")

    # Pass 1: exact duplicates via size + hash
    by_size: defaultdict[int, list[Path]] = defaultdict(list)
    for f in files:
        by_size[f.stat().st_size].append(f)

    candidates = [g for g in by_size.values() if len(g) > 1]
    candidate_count = sum(len(g) for g in candidates)
    log(f"Files to hash-check: {candidate_count}.")

    by_hash: defaultdict[str, list[Path]] = defaultdict(list)
    done = 0
    for group in candidates:
        for f in group:
            try:
                by_hash[file_hash(f)].append(f)
                done += 1
                if done % 50 == 0:
                    progress_cb(done, candidate_count)
                    log(f"  Hashing: {done}/{candidate_count}...")
            except Exception as e:
                log(f"  ERROR: {f.name} — {e}")

    progress_cb(candidate_count, candidate_count)
    exact_groups = {h: p for h, p in by_hash.items() if len(p) > 1}
    already_matched = {f for paths in exact_groups.values() for f in paths}

    # Pass 2: same filename in different folders
    by_name: defaultdict[str, list[Path]] = defaultdict(list)
    for f in files:
        if f not in already_matched:
            by_name[f.name.lower()].append(f)
    name_groups = {n: p for n, p in by_name.items() if len(p) > 1}
    already_matched |= {f for paths in name_groups.values() for f in paths}

    # Pass 3: same size + same extension, different name (possible duplicate)
    by_size_ext: defaultdict[tuple, list[Path]] = defaultdict(list)
    for f in files:
        if f not in already_matched:
            by_size_ext[(f.stat().st_size, f.suffix.lower())].append(f)
    size_groups = {f"size:{k[0]}:{k[1]}": p
                   for k, p in by_size_ext.items() if len(p) > 1}

    groups: dict[str, list[Path]] = {}
    for h, paths in exact_groups.items():
        groups[f"hash:{h}"] = paths
    for name, paths in name_groups.items():
        groups[f"name:{name}"] = paths
    groups.update(size_groups)

    if not groups:
        log("\nNo duplicates found.")
        return

    total_dupes = sum(len(v) - 1 for v in groups.values())
    exact_count = sum(1 for k in groups if k.startswith("hash:"))
    name_count  = sum(1 for k in groups if k.startswith("name:"))
    size_count  = sum(1 for k in groups if k.startswith("size:"))
    log(f"\nFound {len(groups)} duplicate groups ({total_dupes} files):")
    log(f"  {exact_count} exact  |  {name_count} by filename  |  {size_count} by size (review recommended)")
    if dry_run:
        log("Preview mode — no files will be moved.\n")

    moved = errors = 0
    for key, paths in groups.items():
        paths_sorted = sorted(paths, key=lambda p: (p.stat().st_mtime, str(p)))
        original = paths_sorted[0]
        if key.startswith("hash:"):
            label = "[exact] "
        elif key.startswith("name:"):
            label = "[name]  "
        else:
            label = "[size?] "
        log(f"\n  {label} KEEP → {original.name}")
        for dupe in paths_sorted[1:]:
            try:
                rel = dupe.relative_to(source)
            except ValueError:
                rel = Path(dupe.name)
            target_path = unique_dest(dupes_dest / rel)
            log(f"           MOVE → {dupes_dest.name}/{rel}")
            if not dry_run:
                try:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dupe), str(target_path))
                    moved += 1
                except Exception as e:
                    log(f"    ERROR: {e}")
                    errors += 1

    log(f"\nDone: moved {moved}, errors {errors}.")
    if not dry_run and moved:
        log(f"Duplicates folder: {dupes_dest}")
        log("Review [size?] matches manually before deleting.")

# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------


class PhotoToolsApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Photo Tools")
        self.resizable(True, True)
        self.minsize(700, 600)
        self._set_icon()
        self._build_ui()

    def _set_icon(self):
        try:
            data = base64.b64decode(APP_ICON_B64)
            img = tk.PhotoImage(data=data)
            self.iconphoto(True, img)
            self._icon_ref = img  # prevent garbage collection
        except Exception:
            pass

    def _build_ui(self):
        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        self._build_organize_tab(notebook)
        self._build_duplicates_tab(notebook)

    # ------------------------------------------------------------------
    # Tab: Organize
    # ------------------------------------------------------------------

    def _build_organize_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=12)
        notebook.add(frame, text="  Organize  ")

        ttk.Label(frame, text="Source folder:").grid(row=0, column=0, sticky="w", pady=4)
        self.org_src = tk.StringVar()
        ttk.Entry(frame, textvariable=self.org_src, width=55).grid(row=0, column=1, padx=6)
        ttk.Button(frame, text="Browse…", command=lambda: self._pick_dir(self.org_src)).grid(row=0, column=2)

        ttk.Label(frame, text="Destination folder:").grid(row=1, column=0, sticky="w", pady=4)
        self.org_dst = tk.StringVar()
        ttk.Entry(frame, textvariable=self.org_dst, width=55).grid(row=1, column=1, padx=6)
        ttk.Button(frame, text="Browse…", command=lambda: self._pick_dir(self.org_dst)).grid(row=1, column=2)

        opts = ttk.Frame(frame)
        opts.grid(row=2, column=0, columnspan=3, sticky="w", pady=6)
        self.org_dryrun = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Preview (dry-run) — no files will be moved", variable=self.org_dryrun).pack(side="left", padx=(0, 20))
        self.org_existing = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Only existing folders", variable=self.org_existing).pack(side="left")

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=3, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.org_btn = ttk.Button(btn_row, text="▶  Start", command=self._start_organize)
        self.org_btn.pack(side="left")
        ttk.Button(btn_row, text="Clear log", command=lambda: self._clear_log(self.org_log)).pack(side="left", padx=8)

        self.org_progress = ttk.Progressbar(frame, mode="indeterminate")
        self.org_progress.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(0, 6))

        self.org_log = scrolledtext.ScrolledText(frame, height=18, font=("Menlo", 11), wrap="word")
        self.org_log.grid(row=5, column=0, columnspan=3, sticky="nsew")
        frame.rowconfigure(5, weight=1)
        frame.columnconfigure(1, weight=1)

    # ------------------------------------------------------------------
    # Tab: Duplicates
    # ------------------------------------------------------------------

    def _build_duplicates_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=12)
        notebook.add(frame, text="  Duplicates  ")

        ttk.Label(frame, text="Folder to scan:").grid(row=0, column=0, sticky="w", pady=4)
        self.dup_src = tk.StringVar()
        ttk.Entry(frame, textvariable=self.dup_src, width=55).grid(row=0, column=1, padx=6)
        ttk.Button(frame, text="Browse…", command=lambda: self._pick_dir(self.dup_src)).grid(row=0, column=2)

        ttk.Label(frame, text="Duplicates folder:").grid(row=1, column=0, sticky="w", pady=4)
        self.dup_dst = tk.StringVar()
        ttk.Entry(frame, textvariable=self.dup_dst, width=55).grid(row=1, column=1, padx=6)
        ttk.Button(frame, text="Browse…", command=lambda: self._pick_dir(self.dup_dst)).grid(row=1, column=2)
        ttk.Label(frame, text="(default: Duplicates subfolder inside source folder)",
                  foreground="gray").grid(row=2, column=1, sticky="w")

        opts = ttk.Frame(frame)
        opts.grid(row=3, column=0, columnspan=3, sticky="w", pady=6)
        self.dup_dryrun = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Preview (dry-run) — no files will be moved", variable=self.dup_dryrun).pack(side="left")

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.dup_btn = ttk.Button(btn_row, text="▶  Start", command=self._start_duplicates)
        self.dup_btn.pack(side="left")
        ttk.Button(btn_row, text="Clear log", command=lambda: self._clear_log(self.dup_log)).pack(side="left", padx=8)

        self.dup_progress = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.dup_progress.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(0, 6))

        self.dup_log = scrolledtext.ScrolledText(frame, height=18, font=("Menlo", 11), wrap="word")
        self.dup_log.grid(row=6, column=0, columnspan=3, sticky="nsew")
        frame.rowconfigure(6, weight=1)
        frame.columnconfigure(1, weight=1)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------


    def _pick_dir(self, var: tk.StringVar):
        path = filedialog.askdirectory()
        if path:
            var.set(path)

    def _clear_log(self, log_widget):
        log_widget.configure(state="normal")
        log_widget.delete("1.0", "end")

    def _append_log(self, log_widget, text: str):
        log_widget.configure(state="normal")
        log_widget.insert("end", text + "\n")
        log_widget.see("end")

    def _make_logger(self, log_widget):
        def log(msg: str):
            self.after(0, self._append_log, log_widget, msg)
        return log

    # ------------------------------------------------------------------
    # Run operations in background thread
    # ------------------------------------------------------------------

    def _start_organize(self):
        src = self.org_src.get().strip()
        dst = self.org_dst.get().strip() or src
        if not src:
            self._append_log(self.org_log, "Please select a source folder.")
            return

        source = Path(src)
        dest = Path(dst)
        if not source.is_dir():
            self._append_log(self.org_log, f"Error: folder not found: {source}")
            return

        self.org_btn.configure(state="disabled")
        self.org_progress.start(10)
        log = self._make_logger(self.org_log)
        log(f"--- Start {datetime.now().strftime('%H:%M:%S')} ---")

        def task():
            try:
                run_organize(source, dest, self.org_dryrun.get(), self.org_existing.get(), log)
            finally:
                self.after(0, self.org_progress.stop)
                self.after(0, lambda: self.org_btn.configure(state="normal"))

        threading.Thread(target=task, daemon=True).start()

    def _start_duplicates(self):
        src = self.dup_src.get().strip()
        if not src:
            self._append_log(self.dup_log, "Please select a folder to scan.")
            return

        source = Path(src)
        dst_raw = self.dup_dst.get().strip()
        dupes_dest = Path(dst_raw) if dst_raw else source / "Duplicates"

        if not source.is_dir():
            self._append_log(self.dup_log, f"Error: folder not found: {source}")
            return

        self.dup_btn.configure(state="disabled")
        self.dup_progress["value"] = 0
        log = self._make_logger(self.dup_log)
        log(f"--- Start {datetime.now().strftime('%H:%M:%S')} ---")

        def progress_cb(done, total):
            pct = int(done / total * 100) if total else 0
            self.after(0, lambda: self.dup_progress.configure(value=pct))

        def task():
            try:
                run_find_duplicates(source, dupes_dest, self.dup_dryrun.get(), log, progress_cb)
            finally:
                self.after(0, lambda: self.dup_btn.configure(state="normal"))

        threading.Thread(target=task, daemon=True).start()


if __name__ == "__main__":
    app = PhotoToolsApp()
    app.mainloop()
