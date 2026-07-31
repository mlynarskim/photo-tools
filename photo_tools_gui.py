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
from dataclasses import dataclass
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


@dataclass(frozen=True)
class MovePlan:
    source: Path
    target: Path


class OperationCancelled(Exception):
    pass


def _check_cancelled(stop_event: threading.Event) -> None:
    if stop_event.is_set():
        raise OperationCancelled


def find_media_cancellable(
    source: Path,
    stop_event: threading.Event,
    skip_dir: Path | None = None,
) -> list[Path]:
    files = []
    for item in source.rglob("*"):
        _check_cancelled(stop_event)
        if item.is_file() and item.suffix.lower() in ALL_EXTENSIONS:
            if skip_dir is None or not item.is_relative_to(skip_dir):
                files.append(item)
    return sorted(files)


def unique_planned_dest(dest_path: Path, reserved: set[Path]) -> Path:
    candidate = dest_path
    counter = 1
    while candidate.exists() or candidate in reserved:
        candidate = dest_path.parent / f"{dest_path.stem}_{counter}{dest_path.suffix}"
        counter += 1
    reserved.add(candidate)
    return candidate


def scan_organize(
    source: Path,
    dest: Path,
    no_new_dirs: bool,
    log,
    stop_event: threading.Event,
) -> list[MovePlan]:
    log("Scanning for photos and videos...")
    files = find_media_cancellable(source, stop_event)
    if not files:
        log("No photos or videos found.")
        return []

    photos = sum(f.suffix.lower() in IMAGE_EXTENSIONS for f in files)
    videos = len(files) - photos
    log(f"Found {photos} photos and {videos} videos.")
    log("Reading dates and preparing the move preview...\n")

    plans: list[MovePlan] = []
    reserved: set[Path] = set()
    skipped = errors = 0
    for file_path in files:
        _check_cancelled(stop_event)
        try:
            date = get_media_date(file_path)
            target_dir = dest / str(date.year) / f"{date.month:02d}"
            if not target_dir.exists() and no_new_dirs:
                log(f"SKIP  {file_path.resolve()}")
                log(f"      Destination folder does not exist: {target_dir.resolve()}\n")
                skipped += 1
                continue

            requested_target = target_dir / file_path.name
            if file_path.resolve() == requested_target.resolve():
                log(f"SKIP  {file_path.resolve()}")
                log("      File is already in the correct folder.\n")
                skipped += 1
                continue
            target_path = unique_planned_dest(requested_target, reserved)

            plans.append(MovePlan(file_path, target_path))
            log(f"FILE  {file_path.resolve()}")
            log(f"TO    {target_path.resolve()}\n")
        except OperationCancelled:
            raise
        except Exception as exc:
            log(f"ERROR {file_path.resolve()}")
            log(f"      {exc}\n")
            errors += 1

    log(
        f"Scan complete: {len(plans)} ready to move, "
        f"{skipped} skipped, {errors} errors."
    )
    if plans:
        log("Review the paths above, then click Move Files.")
    return plans


def file_hash_cancellable(path: Path, stop_event: threading.Event) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as file_obj:
        while chunk := file_obj.read(65536):
            _check_cancelled(stop_event)
            digest.update(chunk)
    return digest.hexdigest()


def scan_duplicates(
    source: Path,
    dupes_dest: Path,
    log,
    progress_cb,
    stop_event: threading.Event,
) -> list[MovePlan]:
    log("Scanning for photos and videos...")
    files = find_media_cancellable(source, stop_event, dupes_dest)
    if not files:
        log("No files found.")
        return []

    log(f"Found {len(files)} files.")
    log("Detected files:")
    for file_path in files:
        _check_cancelled(stop_event)
        log(f"FILE  {file_path.resolve()}")
    log("\nGrouping by size...")
    by_size: defaultdict[int, list[Path]] = defaultdict(list)
    for file_path in files:
        _check_cancelled(stop_event)
        try:
            by_size[file_path.stat().st_size].append(file_path)
        except OSError as exc:
            log(f"ERROR {file_path.resolve()}: {exc}")

    candidates = [group for group in by_size.values() if len(group) > 1]
    candidate_count = sum(len(group) for group in candidates)
    log(f"Files to compare by content: {candidate_count}.")

    by_hash: defaultdict[str, list[Path]] = defaultdict(list)
    done = 0
    for group in candidates:
        for file_path in group:
            _check_cancelled(stop_event)
            try:
                by_hash[file_hash_cancellable(file_path, stop_event)].append(file_path)
            except OperationCancelled:
                raise
            except Exception as exc:
                log(f"ERROR {file_path.resolve()}: {exc}")
            finally:
                done += 1
                progress_cb(done, candidate_count)

    exact_groups = {key: paths for key, paths in by_hash.items() if len(paths) > 1}
    already_matched = {file_path for paths in exact_groups.values() for file_path in paths}

    by_name: defaultdict[str, list[Path]] = defaultdict(list)
    for file_path in files:
        _check_cancelled(stop_event)
        if file_path not in already_matched:
            by_name[file_path.name.lower()].append(file_path)
    name_groups = {key: paths for key, paths in by_name.items() if len(paths) > 1}
    already_matched |= {file_path for paths in name_groups.values() for file_path in paths}

    by_size_ext: defaultdict[tuple, list[Path]] = defaultdict(list)
    for file_path in files:
        _check_cancelled(stop_event)
        if file_path not in already_matched:
            try:
                by_size_ext[
                    (file_path.stat().st_size, file_path.suffix.lower())
                ].append(file_path)
            except OSError as exc:
                log(f"ERROR {file_path.resolve()}: {exc}")
    size_groups = {
        f"size:{key[0]}:{key[1]}": paths
        for key, paths in by_size_ext.items()
        if len(paths) > 1
    }

    groups: dict[str, list[Path]] = {}
    groups.update({f"hash:{key}": paths for key, paths in exact_groups.items()})
    groups.update({f"name:{key}": paths for key, paths in name_groups.items()})
    groups.update(size_groups)
    if not groups:
        log("\nScan complete: no duplicates found.")
        return []

    total_dupes = sum(len(paths) - 1 for paths in groups.values())
    log(f"\nFound {len(groups)} duplicate groups and {total_dupes} files to move.")
    log("Full preview:\n")

    plans: list[MovePlan] = []
    reserved: set[Path] = set()
    for key, paths in groups.items():
        _check_cancelled(stop_event)
        paths_sorted = sorted(paths, key=lambda path: (path.stat().st_mtime, str(path)))
        original = paths_sorted[0]
        if key.startswith("hash:"):
            label = "exact match"
        elif key.startswith("name:"):
            label = "same filename"
        else:
            label = "same size, review recommended"
        log(f"GROUP {label}")
        log(f"KEEP  {original.resolve()}")
        for duplicate in paths_sorted[1:]:
            relative_path = duplicate.relative_to(source)
            target_path = unique_planned_dest(dupes_dest / relative_path, reserved)
            plans.append(MovePlan(duplicate, target_path))
            log(f"FILE  {duplicate.resolve()}")
            log(f"TO    {target_path.resolve()}")
        log("")

    log(f"Scan complete: {len(plans)} duplicate files ready to move.")
    log("Review the paths above, then click Move Files.")
    return plans


def move_planned_files(
    plans: list[MovePlan],
    log,
    stop_event: threading.Event,
) -> tuple[list[MovePlan], list[MovePlan]]:
    moved: list[MovePlan] = []
    remaining: list[MovePlan] = []
    for index, plan in enumerate(plans):
        if stop_event.is_set():
            remaining.extend(plans[index:])
            break
        try:
            if not plan.source.exists():
                raise FileNotFoundError(f"Source file no longer exists: {plan.source}")
            target = plan.target
            if target.exists():
                target = unique_dest(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(plan.source), str(target))
            completed = MovePlan(plan.source, target)
            moved.append(completed)
            log(f"MOVED {plan.source.resolve()}")
            log(f"TO    {target.resolve()}\n")
        except Exception as exc:
            remaining.append(plan)
            log(f"ERROR {plan.source.resolve()}")
            log(f"      {exc}\n")

    if stop_event.is_set():
        log(f"Stopped. Moved {len(moved)} files. {len(remaining)} remain.")
    else:
        log(f"Move complete: {len(moved)} moved, {len(remaining)} not moved.")
    return moved, remaining


def reverse_moved_files(
    history: list[MovePlan],
    log,
    stop_event: threading.Event,
) -> list[MovePlan]:
    reversed_count = 0
    reversed_indexes: set[int] = set()
    ordered = list(enumerate(history))

    for original_index, plan in reversed(ordered):
        if stop_event.is_set():
            break
        try:
            if not plan.target.exists():
                raise FileNotFoundError(f"Moved file no longer exists: {plan.target}")
            if plan.source.exists():
                raise FileExistsError(f"Original path is already occupied: {plan.source}")
            plan.source.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(plan.target), str(plan.source))
            reversed_count += 1
            reversed_indexes.add(original_index)
            log(f"RESTORED {plan.target.resolve()}")
            log(f"TO       {plan.source.resolve()}\n")
        except Exception as exc:
            log(f"ERROR {plan.target.resolve()}")
            log(f"      {exc}\n")

    not_reversed = [
        plan for index, plan in ordered
        if index not in reversed_indexes
    ]

    if stop_event.is_set():
        log(f"Reverse stopped. Restored {reversed_count} files.")
    else:
        log(
            f"Reverse complete: {reversed_count} restored, "
            f"{len(not_reversed)} not restored."
        )
    return not_reversed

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
        self.org_plan: list[MovePlan] = []
        self.org_history: list[MovePlan] = []
        self.org_stop_event = threading.Event()
        self.dup_plan: list[MovePlan] = []
        self.dup_history: list[MovePlan] = []
        self.dup_stop_event = threading.Event()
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
        self.org_existing = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            opts,
            text="Only existing folders",
            variable=self.org_existing,
        ).pack(side="left", padx=(0, 20))
        ttk.Label(
            opts,
            text="Scanning only creates a preview. Nothing moves until you click Move Files.",
            foreground="gray",
        ).pack(side="left")

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=3, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.org_btn = ttk.Button(
            btn_row,
            text="Start Scan",
            command=self._start_organize,
        )
        self.org_btn.pack(side="left")
        self.org_move_btn = ttk.Button(
            btn_row,
            text="Move Files",
            command=self._move_organize,
            state="disabled",
        )
        self.org_move_btn.pack(side="left", padx=(8, 0))
        self.org_stop_btn = ttk.Button(
            btn_row,
            text="Stop",
            command=self._stop_organize,
            state="disabled",
        )
        self.org_stop_btn.pack(side="left", padx=(8, 0))
        self.org_reverse_btn = ttk.Button(
            btn_row,
            text="Reverse Changes",
            command=self._reverse_organize,
            state="disabled",
        )
        self.org_reverse_btn.pack(side="left", padx=(8, 0))
        ttk.Button(
            btn_row,
            text="Clear log",
            command=lambda: self._clear_log(self.org_log),
        ).pack(side="left", padx=8)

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

        ttk.Label(
            frame,
            text="Scanning only creates a preview. Nothing moves until you click Move Files.",
            foreground="gray",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=6)

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.dup_btn = ttk.Button(
            btn_row,
            text="Start Scan",
            command=self._start_duplicates,
        )
        self.dup_btn.pack(side="left")
        self.dup_move_btn = ttk.Button(
            btn_row,
            text="Move Files",
            command=self._move_duplicates,
            state="disabled",
        )
        self.dup_move_btn.pack(side="left", padx=(8, 0))
        self.dup_stop_btn = ttk.Button(
            btn_row,
            text="Stop",
            command=self._stop_duplicates,
            state="disabled",
        )
        self.dup_stop_btn.pack(side="left", padx=(8, 0))
        self.dup_reverse_btn = ttk.Button(
            btn_row,
            text="Reverse Changes",
            command=self._reverse_duplicates,
            state="disabled",
        )
        self.dup_reverse_btn.pack(side="left", padx=(8, 0))
        ttk.Button(
            btn_row,
            text="Clear log",
            command=lambda: self._clear_log(self.dup_log),
        ).pack(side="left", padx=8)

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

        source = Path(src).expanduser().resolve()
        dest = Path(dst).expanduser().resolve()
        if not source.is_dir():
            self._append_log(self.org_log, f"Error: folder not found: {source}")
            return

        self.org_plan = []
        self.org_stop_event = threading.Event()
        self.org_btn.configure(state="disabled")
        self.org_move_btn.configure(state="disabled")
        self.org_reverse_btn.configure(state="disabled")
        self.org_stop_btn.configure(state="normal")
        self.org_progress.start(10)
        log = self._make_logger(self.org_log)
        log(f"SCAN START {datetime.now().strftime('%H:%M:%S')}")
        only_existing_folders = self.org_existing.get()

        def task():
            plans: list[MovePlan] = []
            cancelled = False
            try:
                plans = scan_organize(
                    source,
                    dest,
                    only_existing_folders,
                    log,
                    self.org_stop_event,
                )
            except OperationCancelled:
                cancelled = True
                log("Scan stopped. No files were moved.")
            except Exception as exc:
                cancelled = True
                log(f"Scan failed: {exc}")
            finally:
                self.after(0, self._finish_organize_scan, plans, cancelled)

        threading.Thread(target=task, daemon=True).start()

    def _finish_organize_scan(self, plans: list[MovePlan], cancelled: bool):
        self.org_progress.stop()
        self.org_plan = [] if cancelled else plans
        self.org_btn.configure(state="normal")
        self.org_stop_btn.configure(state="disabled")
        self.org_move_btn.configure(state="normal" if self.org_plan else "disabled")
        self.org_reverse_btn.configure(
            state="normal" if self.org_history else "disabled"
        )

    def _move_organize(self):
        if not self.org_plan:
            return
        plans = list(self.org_plan)
        self.org_stop_event = threading.Event()
        self.org_btn.configure(state="disabled")
        self.org_move_btn.configure(state="disabled")
        self.org_reverse_btn.configure(state="disabled")
        self.org_stop_btn.configure(state="normal")
        self.org_progress.start(10)
        log = self._make_logger(self.org_log)
        log(f"\nMOVE START {datetime.now().strftime('%H:%M:%S')}")

        def task():
            moved, remaining = move_planned_files(
                plans,
                log,
                self.org_stop_event,
            )
            self.after(0, self._finish_organize_move, moved, remaining)

        threading.Thread(target=task, daemon=True).start()

    def _finish_organize_move(
        self,
        moved: list[MovePlan],
        remaining: list[MovePlan],
    ):
        self.org_progress.stop()
        self.org_history.extend(moved)
        self.org_plan = remaining
        self.org_btn.configure(state="normal")
        self.org_stop_btn.configure(state="disabled")
        self.org_move_btn.configure(state="normal" if remaining else "disabled")
        self.org_reverse_btn.configure(
            state="normal" if self.org_history else "disabled"
        )

    def _stop_organize(self):
        self.org_stop_event.set()
        self.org_stop_btn.configure(state="disabled")
        self._append_log(
            self.org_log,
            "Stop requested. Finishing the current file safely...",
        )

    def _reverse_organize(self):
        if not self.org_history:
            return
        history = list(self.org_history)
        self.org_plan = []
        self.org_stop_event = threading.Event()
        self.org_btn.configure(state="disabled")
        self.org_move_btn.configure(state="disabled")
        self.org_reverse_btn.configure(state="disabled")
        self.org_stop_btn.configure(state="normal")
        self.org_progress.start(10)
        log = self._make_logger(self.org_log)
        log(f"\nREVERSE START {datetime.now().strftime('%H:%M:%S')}")

        def task():
            remaining = reverse_moved_files(
                history,
                log,
                self.org_stop_event,
            )
            self.after(0, self._finish_organize_reverse, remaining)

        threading.Thread(target=task, daemon=True).start()

    def _finish_organize_reverse(self, remaining: list[MovePlan]):
        self.org_progress.stop()
        self.org_history = remaining
        self.org_btn.configure(state="normal")
        self.org_stop_btn.configure(state="disabled")
        self.org_move_btn.configure(state="disabled")
        self.org_reverse_btn.configure(
            state="normal" if self.org_history else "disabled"
        )

    def _start_duplicates(self):
        src = self.dup_src.get().strip()
        if not src:
            self._append_log(self.dup_log, "Please select a folder to scan.")
            return

        source = Path(src).expanduser().resolve()
        dst_raw = self.dup_dst.get().strip()
        dupes_dest = (
            Path(dst_raw).expanduser().resolve()
            if dst_raw
            else source / "Duplicates"
        )

        if not source.is_dir():
            self._append_log(self.dup_log, f"Error: folder not found: {source}")
            return

        self.dup_plan = []
        self.dup_stop_event = threading.Event()
        self.dup_btn.configure(state="disabled")
        self.dup_move_btn.configure(state="disabled")
        self.dup_reverse_btn.configure(state="disabled")
        self.dup_stop_btn.configure(state="normal")
        self.dup_progress["value"] = 0
        log = self._make_logger(self.dup_log)
        log(f"SCAN START {datetime.now().strftime('%H:%M:%S')}")

        def progress_cb(done, total):
            pct = int(done / total * 100) if total else 0
            self.after(0, lambda: self.dup_progress.configure(value=pct))

        def task():
            plans: list[MovePlan] = []
            cancelled = False
            try:
                plans = scan_duplicates(
                    source,
                    dupes_dest,
                    log,
                    progress_cb,
                    self.dup_stop_event,
                )
            except OperationCancelled:
                cancelled = True
                log("Scan stopped. No files were moved.")
            except Exception as exc:
                cancelled = True
                log(f"Scan failed: {exc}")
            finally:
                self.after(0, self._finish_duplicates_scan, plans, cancelled)

        threading.Thread(target=task, daemon=True).start()

    def _finish_duplicates_scan(self, plans: list[MovePlan], cancelled: bool):
        self.dup_plan = [] if cancelled else plans
        self.dup_btn.configure(state="normal")
        self.dup_stop_btn.configure(state="disabled")
        self.dup_move_btn.configure(state="normal" if self.dup_plan else "disabled")
        self.dup_reverse_btn.configure(
            state="normal" if self.dup_history else "disabled"
        )

    def _move_duplicates(self):
        if not self.dup_plan:
            return
        plans = list(self.dup_plan)
        self.dup_stop_event = threading.Event()
        self.dup_btn.configure(state="disabled")
        self.dup_move_btn.configure(state="disabled")
        self.dup_reverse_btn.configure(state="disabled")
        self.dup_stop_btn.configure(state="normal")
        log = self._make_logger(self.dup_log)
        log(f"\nMOVE START {datetime.now().strftime('%H:%M:%S')}")

        def task():
            moved, remaining = move_planned_files(
                plans,
                log,
                self.dup_stop_event,
            )
            self.after(0, self._finish_duplicates_move, moved, remaining)

        threading.Thread(target=task, daemon=True).start()

    def _finish_duplicates_move(
        self,
        moved: list[MovePlan],
        remaining: list[MovePlan],
    ):
        self.dup_history.extend(moved)
        self.dup_plan = remaining
        self.dup_btn.configure(state="normal")
        self.dup_stop_btn.configure(state="disabled")
        self.dup_move_btn.configure(state="normal" if remaining else "disabled")
        self.dup_reverse_btn.configure(
            state="normal" if self.dup_history else "disabled"
        )

    def _stop_duplicates(self):
        self.dup_stop_event.set()
        self.dup_stop_btn.configure(state="disabled")
        self._append_log(
            self.dup_log,
            "Stop requested. Finishing the current file safely...",
        )

    def _reverse_duplicates(self):
        if not self.dup_history:
            return
        history = list(self.dup_history)
        self.dup_plan = []
        self.dup_stop_event = threading.Event()
        self.dup_btn.configure(state="disabled")
        self.dup_move_btn.configure(state="disabled")
        self.dup_reverse_btn.configure(state="disabled")
        self.dup_stop_btn.configure(state="normal")
        log = self._make_logger(self.dup_log)
        log(f"\nREVERSE START {datetime.now().strftime('%H:%M:%S')}")

        def task():
            remaining = reverse_moved_files(
                history,
                log,
                self.dup_stop_event,
            )
            self.after(0, self._finish_duplicates_reverse, remaining)

        threading.Thread(target=task, daemon=True).start()

    def _finish_duplicates_reverse(self, remaining: list[MovePlan]):
        self.dup_history = remaining
        self.dup_btn.configure(state="normal")
        self.dup_stop_btn.configure(state="disabled")
        self.dup_move_btn.configure(state="disabled")
        self.dup_reverse_btn.configure(
            state="normal" if self.dup_history else "disabled"
        )


if __name__ == "__main__":
    app = PhotoToolsApp()
    app.mainloop()
