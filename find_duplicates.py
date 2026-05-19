#!/usr/bin/env python3
"""
Skrypt do wykrywania i przenoszenia duplikatów zdjęć i filmów.
Porównuje zawartość pliku (MD5) — dwa pliki o tym samym hashu są identyczne.
Rozmiar używany jako szybki pre-filtr (nie liczy hashu jeśli rozmiary różne).
Duplikaty trafiają do: <źródło>/Duplikaty/

Użycie:
  python find_duplicates.py '/Volumes/Toshiba 1TB/Zdjecia'
  python find_duplicates.py '/Volumes/Toshiba 1TB/Zdjecia' --dry-run
"""

import argparse
import hashlib
import shutil
import sys
from collections import defaultdict
from pathlib import Path

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tiff", ".tif", ".webp", ".bmp", ".gif", ".raw", ".cr2", ".nef", ".orf", ".arw", ".dng"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".3gp", ".wmv", ".flv", ".mts", ".m2ts", ".mpg", ".mpeg"}
ALL_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

DUPLICATES_DIR_NAME = "Duplikaty"

def file_hash(path: Path, chunk_size: int = 65536) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()

def find_media(source: Path, skip_dir: Path) -> list[Path]:
    files = []
    for item in source.rglob("*"):
        if item.is_file() and item.suffix.lower() in ALL_EXTENSIONS:
            if not item.is_relative_to(skip_dir):
                files.append(item)
    return sorted(files)

def unique_dest(dest_path: Path) -> Path:
    if not dest_path.exists():
        return dest_path
    stem = dest_path.stem
    suffix = dest_path.suffix
    parent = dest_path.parent
    counter = 1
    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1

def collect_duplicate_groups(files: list[Path]) -> dict[str, list[Path]]:
    """
    Three passes:
    1. [exact]  same size + same MD5   — byte-identical, catches renamed files too
    2. [name]   same filename, different folder — catches re-compressed photos
    3. [size?]  same size + same extension, different name — possible duplicate, needs review
    """
    # Pass 1: exact (size pre-filter + hash)
    by_size: defaultdict[int, list[Path]] = defaultdict(list)
    for f in files:
        by_size[f.stat().st_size].append(f)

    size_candidates = [g for g in by_size.values() if len(g) > 1]
    candidate_count = sum(len(g) for g in size_candidates)
    print(f"Files to hash-check: {candidate_count} (rest have unique size).")

    by_hash: defaultdict[str, list[Path]] = defaultdict(list)
    done = 0
    for group in size_candidates:
        for f in group:
            try:
                by_hash[file_hash(f)].append(f)
                done += 1
                if done % 100 == 0:
                    print(f"  Hashing: {done}/{candidate_count}...", end="\r")
            except Exception as e:
                print(f"\n  ERROR: {f} — {e}", file=sys.stderr)
    if candidate_count:
        print()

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

    return groups


def move_duplicates(groups: dict[str, list[Path]], source: Path,
                    duplicates_dir: Path, dry_run: bool) -> None:
    total_dupes = sum(len(v) - 1 for v in groups.values())
    exact_n  = sum(1 for k in groups if k.startswith("hash:"))
    name_n   = sum(1 for k in groups if k.startswith("name:"))
    size_n   = sum(1 for k in groups if k.startswith("size:"))
    print(f"Found {len(groups)} duplicate groups ({total_dupes} files to move):")
    print(f"  {exact_n} exact  |  {name_n} by filename  |  {size_n} by size (review recommended)")
    if dry_run:
        print("Preview mode — no files will be moved.\n")

    moved = errors = 0
    for key, paths in groups.items():
        # Keep the oldest file (lowest mtime) as the original — the rest are moved
        paths_sorted = sorted(paths, key=lambda p: (p.stat().st_mtime, str(p)))
        original = paths_sorted[0]

        if key.startswith("hash:"):
            label = "[exact] "
        elif key.startswith("name:"):
            label = "[name]  "
        else:
            label = "[size?] "

        print(f"\n  {label} KEEP → {original.relative_to(source)}")
        for dupe in paths_sorted[1:]:
            rel = dupe.relative_to(source)
            target_path = unique_dest(duplicates_dir / rel)
            print(f"           MOVE → {duplicates_dir.name}/{rel}")
            if not dry_run:
                try:
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dupe), str(target_path))
                    moved += 1
                except Exception as e:
                    print(f"    ERROR: {e}", file=sys.stderr)
                    errors += 1

    print(f"\nDone: moved {moved}, errors {errors}.")
    if not dry_run and moved:
        print(f"Duplicates folder: {duplicates_dir}")
        print("Review [size?] matches manually before deleting.")


def find_duplicates(source: Path, dry_run: bool) -> None:
    duplicates_dir = source / DUPLICATES_DIR_NAME
    files = find_media(source, duplicates_dir)

    if not files:
        print("No files found.")
        return

    print(f"Found {len(files)} files. Grouping by size...")
    groups = collect_duplicate_groups(files)

    if not groups:
        print("No duplicates found.")
        return

    move_duplicates(groups, source, duplicates_dir, dry_run)


def main() -> None:
    parser = argparse.ArgumentParser(description="Find and move duplicate photos and videos.")
    parser.add_argument("source", help="Folder to scan")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be moved without actually moving")
    args = parser.parse_args()

    source = Path(args.source).expanduser().resolve()
    if not source.is_dir():
        print(f"Error: folder not found: {source}", file=sys.stderr)
        sys.exit(1)

    find_duplicates(source, args.dry_run)

if __name__ == "__main__":
    main()
