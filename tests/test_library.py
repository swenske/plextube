import errno
import shutil
from pathlib import Path

import pytest

from plextube.config import Settings
from plextube.runtime import rt
from plextube.services import library


def test_incoming_dir_default_and_override(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.settings, "media_dir", tmp_path / "media")
    assert rt.incoming_dir == tmp_path / "media" / ".incoming"
    monkeypatch.setattr(rt.settings, "incoming_dir", tmp_path / "local")
    assert rt.incoming_dir == tmp_path / "local"
    assert library.incoming_dir(rt.incoming_dir, "abcdefghijk") == tmp_path / "local" / "abcdefghijk"


def test_empty_incoming_env_keeps_the_default(monkeypatch):
    monkeypatch.setenv("PLEXTUBE_INCOMING_DIR", "")
    assert Settings().incoming_dir is None
    monkeypatch.setenv("PLEXTUBE_INCOMING_DIR", "/incoming")
    assert Settings().incoming_dir == Path("/incoming")


def _files(tmp_path):
    src = tmp_path / "incoming" / "abcdefghijk" / "abcdefghijk.mp4"
    src.parent.mkdir(parents=True)
    src.write_bytes(b"video" * 1000)
    return src, tmp_path / "media" / "Chan" / "Season 2026" / "Chan - S2026E001 - t [abcdefghijk].mp4"


def test_move_same_filesystem_is_a_rename(tmp_path, monkeypatch):
    src, dst = _files(tmp_path)
    monkeypatch.setattr(shutil, "copyfile", lambda *a: pytest.fail("copied instead of renamed"))
    library.move_into_library(src, dst)
    assert dst.read_bytes() == b"video" * 1000 and not src.exists()


def _cross_device(monkeypatch, src):
    real = Path.replace

    def replace(self, target):
        if self == src:  # the incoming file lives on another filesystem than the library
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)


def test_move_across_filesystems_copies_under_a_hidden_name(tmp_path, monkeypatch):
    src, dst = _files(tmp_path)
    _cross_device(monkeypatch, src)
    real_copy = shutil.copyfile
    seen = []

    def copyfile(a, b):
        # while the copy runs, only the hidden temporary file exists next to the final name
        seen.append((Path(b).name, dst.exists()))
        return real_copy(a, b)

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    library.move_into_library(src, dst)
    assert seen == [(f".{dst.name}.part", False)]
    assert dst.read_bytes() == b"video" * 1000
    assert not src.exists()
    assert sorted(p.name for p in dst.parent.iterdir()) == [dst.name]


def test_failed_copy_leaves_nothing_in_the_library(tmp_path, monkeypatch):
    src, dst = _files(tmp_path)
    _cross_device(monkeypatch, src)

    def copyfile(a, b):
        Path(b).write_bytes(b"vid")  # partial
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    with pytest.raises(OSError):
        library.move_into_library(src, dst)
    assert src.exists() and list(dst.parent.iterdir()) == []


def test_other_rename_errors_are_raised(tmp_path, monkeypatch):
    src, dst = _files(tmp_path)

    def replace(self, target):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(PermissionError):
        library.move_into_library(src, dst)
    assert src.exists()


def test_clean_incoming_root_only_removes_download_folders(tmp_path):
    for name in ("dQw4w9WgXcQ", "abc-DEF_123"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "x.part").write_bytes(b"x")
    (tmp_path / "keep-me-please").mkdir()  # not a video id
    (tmp_path / "notes.txt").write_text("x")
    assert library.clean_incoming_root(tmp_path) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep-me-please", "notes.txt"]


def test_space_needed_and_check(tmp_path, monkeypatch):
    assert library.space_needed(600, 1080) == 3 * 600 * 1_000_000
    assert library.space_needed(None, 720) == 3 * 3600 * 500_000
    assert library.space_needed(60, None) == library.space_needed(60, 2160) == 3 * 60 * 4_000_000
    monkeypatch.setattr(library, "disk_usage", lambda p: (100 * 10**9, 2 * 10**9))
    library.check_space(tmp_path, 10**9)
    with pytest.raises(library.NotEnoughSpace, match=r"2\.0 GB free, about 5\.4 GB needed"):
        library.check_space(tmp_path, library.space_needed(1800, 1080))
