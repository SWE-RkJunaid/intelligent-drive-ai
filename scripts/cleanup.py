#!/usr/bin/env python3
"""Delete regenerable files only. Use --dry-run to preview.

Removes an allowlist: Python caches, dashboard build output and data/tmp.
Never enters models/, .venv*/, node_modules/ or .git/, and never follows symlinks.
The database, clips and logs under data/ are kept.
"""

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache"}
FIXED_TARGETS = ("dashboard/dist", "dashboard/node_modules/.vite", "data/tmp")
PROTECTED = {"models", ".venv", ".venv-model", "node_modules", ".git"}


def find_targets(root: Path) -> list[Path]:
    targets = []
    for current, directories, _files in os.walk(root, followlinks=False):
        here = Path(current)
        keep = []
        for name in directories:
            path = here / name
            if path.is_symlink() or name in PROTECTED:
                continue
            if name in CACHE_NAMES:
                targets.append(path)
            elif not (here == root and name == "data"):
                keep.append(name)
        directories[:] = keep

    for relative in FIXED_TARGETS:
        path = root / relative
        # resolve() differs from the path itself if any parent is a symlink
        if path.is_dir() and path.resolve() == root.resolve() / relative:
            targets.append(path)
    return sorted(targets)


def size_of(path: Path) -> int:
    return sum(f.lstat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())


def clean(root: Path, dry_run: bool = False) -> tuple[list[Path], int]:
    targets = find_targets(root)
    freed = 0
    for target in targets:
        freed += size_of(target)
        if not dry_run:
            shutil.rmtree(target)
    return targets, freed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    arguments = parser.parse_args()
    targets, freed = clean(ROOT, arguments.dry_run)
    verb = "Would remove" if arguments.dry_run else "Removed"
    for target in targets:
        print(f"{verb}: {target.relative_to(ROOT)}")
    print(f"{verb} {len(targets)} folder(s), {freed / 1024:.0f} KiB")


if __name__ == "__main__":
    main()
