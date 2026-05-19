#!/usr/bin/env python3
"""
Skrypt do grupowania zdjęć i filmów według roku i miesiąca.
Czyta datę z danych EXIF (zdjęcia) lub metadanych wideo, a jeśli brak — z daty pliku.
Tworzy strukturę: <cel>/YYYY/MM/plik.jpg

Użycie:
  python organize_photos.py /ścieżka/do/zdjęć
  python organize_photos.py /ścieżka/do/zdjęć --dest /ścieżka/docelowa
  python organize_photos.py /ścieżka/do/zdjęć --dry-run
"""

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".tiff", ".tif", ".webp", ".bmp", ".gif", ".raw", ".cr2", ".nef", ".orf", ".arw", ".dng"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".3gp", ".wmv", ".flv", ".mts", ".m2ts", ".mpg", ".mpeg"}
ALL_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS

def get_exif_date(path: Path) -> datetime | None:
    try:
        from PIL import Image
        from PIL.ExifTags import TAGS
        with Image.open(path) as img:
            exif_data = img._getexif()
            if not exif_data:
                return None
            for tag_id, value in exif_data.items():
                tag = TAGS.get(tag_id, tag_id)
                if tag == "DateTimeOriginal":
                    return datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
    except Exception:
        pass
    return None

def get_video_date(path: Path) -> datetime | None:
    try:
        import subprocess, json
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
            capture_output=True, text=True, timeout=10
        )
        data = json.loads(result.stdout)
        tags = data.get("format", {}).get("tags", {})
        for key in ("creation_time", "com.apple.quicktime.creationdate"):
            if key in tags:
                value = tags[key]
                for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
                    try:
                        return datetime.strptime(value[:26], fmt)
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
    elif ext in VIDEO_EXTENSIONS:
        return get_video_date(path) or get_file_date(path)
    return get_file_date(path)

def find_media(source: Path) -> list[Path]:
    files = []
    for item in source.rglob("*"):
        if item.is_file() and item.suffix.lower() in ALL_EXTENSIONS:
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

def organize(source: Path, dest: Path, dry_run: bool, no_new_dirs: bool = False) -> None:
    files = find_media(source)
    if not files:
        print("Nie znaleziono żadnych zdjęć ani filmów.")
        return

    photos = [f for f in files if f.suffix.lower() in IMAGE_EXTENSIONS]
    videos = [f for f in files if f.suffix.lower() in VIDEO_EXTENSIONS]
    print(f"Znaleziono {len(photos)} zdjęć i {len(videos)} filmów w: {source}")
    if dry_run:
        print("Tryb dry-run — żadne pliki nie zostaną przeniesione.\n")

    moved = 0
    skipped = 0
    errors = 0

    for f in files:
        try:
            date = get_media_date(f)
            target_dir = dest / str(date.year) / f"{date.month:02d}"
            target_path = unique_dest(target_dir / f.name)

            rel = f.relative_to(source) if f.is_relative_to(source) else f
            kind = "🎬" if f.suffix.lower() in VIDEO_EXTENSIONS else "📷"
            print(f"  {kind} {rel}  →  {target_path.relative_to(dest)}")

            if not target_dir.exists() and no_new_dirs:
                print(f"     ↳ pominięto — folder {target_dir.relative_to(dest)} nie istnieje")
                skipped += 1
                continue

            if not dry_run:
                target_dir.mkdir(parents=True, exist_ok=True)
                if f.resolve() == target_path.resolve():
                    skipped += 1
                    continue
                shutil.move(str(f), str(target_path))
            moved += 1
        except Exception as e:
            print(f"  BŁĄD: {f} — {e}", file=sys.stderr)
            errors += 1

    print(f"\nPodsumowanie: {'(dry-run) ' if dry_run else ''}przeniesiono {moved}, pominięto {skipped}, błędów {errors}.")

    if not dry_run:
        remove_empty_dirs(source)

def remove_empty_dirs(root: Path) -> None:
    removed = 0
    # bottom-up — najpierw najgłębsze podfoldery
    for dirpath in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if not dirpath.is_dir() or dirpath == root:
            continue
        has_files = any(True for _ in dirpath.rglob("*") if _.is_file())
        if not has_files:
            try:
                dirpath.rmdir() if not any(dirpath.iterdir()) else shutil.rmtree(dirpath)
                print(f"  Usunięto pusty folder: {dirpath}")
                removed += 1
            except Exception as e:
                print(f"  BŁĄD przy usuwaniu {dirpath}: {e}", file=sys.stderr)
    if removed:
        print(f"Usunięto {removed} pustych folderów.")
    else:
        print("Brak pustych folderów do usunięcia.")

def main() -> None:
    parser = argparse.ArgumentParser(description="Grupuje zdjęcia i filmy według roku i miesiąca.")
    parser.add_argument("source", help="Katalog ze zdjęciami/filmami")
    parser.add_argument("--dest", help="Katalog docelowy (domyślnie: ten sam co źródło)")
    parser.add_argument("--dry-run", action="store_true", help="Pokaż co zostałoby przeniesione, bez faktycznego przenoszenia")
    parser.add_argument("--tylko-istniejace-foldery", action="store_true", help="Przenieś tylko do folderów które już istnieją w celu, nie twórz nowych")
    args = parser.parse_args()

    source = Path(args.source).expanduser().resolve()
    dest = Path(args.dest).expanduser().resolve() if args.dest else source

    if not source.is_dir():
        print(f"Błąd: katalog nie istnieje: {source}", file=sys.stderr)
        sys.exit(1)

    try:
        from PIL import Image  # noqa: F401
    except ImportError:
        print("Uwaga: biblioteka Pillow nie jest zainstalowana — daty zdjęć będą brane z pliku, nie z EXIF.")
        print("  Aby zainstalować: pip install Pillow\n")

    organize(source, dest, args.dry_run, args.tylko_istniejace_foldery)

if __name__ == "__main__":
    main()
