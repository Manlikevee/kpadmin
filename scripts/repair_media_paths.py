"""Move downloaded Cloudinary media into MEDIA_ROOT and repair database names.

Run on the server after the downloaded assets and database fixture are in place:

    python scripts/repair_media_paths.py          # dry run
    python scripts/repair_media_paths.py --apply  # move files and update rows
"""
import argparse
import hashlib
import os
import sys
from pathlib import Path, PurePosixPath

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "kingsportal.settings")

import django

django.setup()

from django.conf import settings
from bible.models import BibleTranslation
from church.models import GalleryImage, Pastor, Story


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".tif", ".tiff", ".bmp")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".webm", ".m4v", ".avi", ".mkv", ".mpeg", ".mpg", ".3gp")
RAW_EXTENSIONS = (".json", ".pdf", ".txt", ".zip")


def safe_relative_name(name):
    name = name.replace("\\", "/").lstrip("/")
    path = PurePosixPath(name)
    if not name or ".." in path.parts:
        raise ValueError("unsafe or empty stored file path")
    return path.as_posix()


def paths_for_record(name, extensions):
    old_name = safe_relative_name(name)
    prefix = settings.MEDIA_URL.lstrip("/")
    prefix = prefix if prefix.endswith("/") else prefix + "/"
    clean_name = old_name[len(prefix):] if old_name.startswith(prefix) else old_name

    root = Path(settings.MEDIA_ROOT).resolve()

    def under_root(relative):
        result = (root / relative).resolve()
        result.relative_to(root)
        return result

    # Prefer the normalized local location if a previous copy already exists.
    search_names = [clean_name]
    if clean_name != old_name:
        search_names.append(old_name)

    sources = []
    for relative in search_names:
        relative_sources = []
        candidate = under_root(relative)
        if candidate.is_file():
            relative_sources.append((candidate, relative))

        # Cloudinary's image/video storage removes the suffix from public IDs.
        if not relative_sources and candidate.suffix.lower() not in extensions:
            for extension in extensions:
                with_extension = Path(str(candidate) + extension)
                if with_extension.is_file():
                    rel = with_extension.relative_to(root).as_posix()
                    relative_sources.append((with_extension, rel))
        if relative_sources:
            sources = relative_sources
            break

    unique = {str(source): (source, relative) for source, relative in sources}
    if len(unique) != 1:
        return None, None, "no file found" if not unique else "multiple matching files found"

    source, source_relative = next(iter(unique.values()))
    source_suffix = source.suffix.lower()
    clean_path = PurePosixPath(clean_name)
    if clean_path.suffix.lower() in extensions:
        destination_relative = clean_path.as_posix()
    elif source_suffix in extensions:
        destination_relative = clean_path.as_posix() + source_suffix
    else:
        return None, None, "file has no recognized extension"

    destination = under_root(destination_relative)
    if destination.exists() and destination != source:
        if file_hash(destination) != file_hash(source):
            return None, None, "destination exists with different contents"
        source = destination

    return source, destination, destination_relative


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def records():
    for obj in Pastor._base_manager.exclude(photo="").iterator():
        yield obj, "photo", IMAGE_EXTENSIONS
    for obj in GalleryImage._base_manager.exclude(image="").iterator():
        yield obj, "image", IMAGE_EXTENSIONS
    for obj in Story._base_manager.exclude(media="").iterator():
        yield obj, "media", IMAGE_EXTENSIONS + VIDEO_EXTENSIONS
    for obj in BibleTranslation._base_manager.exclude(file="").iterator():
        yield obj, "file", RAW_EXTENSIONS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="move files and update database records")
    args = parser.parse_args()

    plans = []
    problems = []
    for obj, field_name, extensions in records():
        old_name = getattr(obj, field_name).name
        try:
            source, destination, result = paths_for_record(old_name, extensions)
        except (ValueError, OSError) as exc:
            source, destination, result = None, None, str(exc)

        if source is None:
            problems.append((obj._meta.label, obj.pk, old_name, result))
            continue
        plans.append((obj, field_name, source, destination, result))

    action = "APPLY" if args.apply else "DRY RUN"
    print(f"{action}: {len(plans)} media paths ready; {len(problems)} need attention.")
    for obj, field_name, source, destination, new_name in plans:
        print(f"{obj._meta.label} pk={obj.pk}: {getattr(obj, field_name).name} -> {new_name}")
    for label, pk, old_name, reason in problems:
        print(f"SKIP {label} pk={pk} {old_name}: {reason}")

    if not args.apply:
        print("No files or database rows changed. Review this output, then rerun with --apply.")
        return 0
    if problems:
        print("Applying matching files only; skipped records will remain unchanged for now.")

    for obj, field_name, source, destination, new_name in plans:
        moved = source != destination
        if moved:
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.replace(destination)
        try:
            updated = obj.__class__._base_manager.filter(pk=obj.pk).update(**{field_name: new_name})
            if not updated:
                raise RuntimeError(f"Could not update {obj._meta.label} pk={obj.pk}; record was not found")
        except Exception:
            # Keep the file and row in sync if the database write fails.
            if moved and destination.exists() and not source.exists():
                source.parent.mkdir(parents=True, exist_ok=True)
                destination.replace(source)
            raise

    print(f"Updated {len(plans)} records. Keep a backup of the old media folder until the site is verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
