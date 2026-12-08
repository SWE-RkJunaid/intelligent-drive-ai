import importlib.util

from app.core.config import REPO_ROOT

spec = importlib.util.spec_from_file_location("cleanup", REPO_ROOT / "scripts" / "cleanup.py")
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)


def _touch(root, relative):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    return path


def test_removes_only_regenerable_files(tmp_path):
    removed = [
        _touch(tmp_path, "backend/app/__pycache__/a.pyc"),
        _touch(tmp_path, ".pytest_cache/v"),
        _touch(tmp_path, "data/tmp/clip.mp4"),
    ]
    kept = [
        _touch(tmp_path, "models/vehicle_detection/best.pt"),
        _touch(tmp_path, "models/__pycache__/keep.pyc"),
        _touch(tmp_path, ".venv/lib/__pycache__/keep.pyc"),
        _touch(tmp_path, "data/idai.db"),
        _touch(tmp_path, "data/clips/crash.mp4"),
        _touch(tmp_path, "backend/app/main.py"),
    ]
    cleanup.clean(tmp_path)
    assert not any(path.exists() for path in removed)
    assert all(path.exists() for path in kept)


def test_dry_run_deletes_nothing(tmp_path):
    cached = _touch(tmp_path, "__pycache__/a.pyc")
    targets, _ = cleanup.clean(tmp_path, dry_run=True)
    assert targets and cached.exists()


def test_symlinked_data_folder_is_left_alone(tmp_path):
    root, outside = tmp_path / "repo", tmp_path / "outside"
    precious = _touch(outside, "tmp/precious.txt")
    root.mkdir()
    (root / "data").symlink_to(outside)
    cleanup.clean(root)
    assert precious.exists()
