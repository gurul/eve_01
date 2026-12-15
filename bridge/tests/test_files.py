"""core/files.py: the atomic private write and the tolerant JSON read every small store uses."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from eve_bridge.core import files


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize("umask", [0o000, 0o022, 0o077])
def test_a_new_file_and_a_replaced_open_one_are_private(tmp_path: Path, umask: int) -> None:
    new, was_open = tmp_path / "new.json", tmp_path / "open.json"
    was_open.write_text("old")
    was_open.chmod(0o644)
    before = os.umask(umask)
    try:
        files.write_text(new, "é")
        files.write_bytes(was_open, b"new", fsync=True)
    finally:
        os.umask(before)
    assert new.read_bytes() == "é".encode() and was_open.read_bytes() == b"new"
    assert (_mode(new), _mode(was_open)) == (0o600, 0o600)


def test_the_temporary_file_is_private_before_it_holds_anything(tmp_path: Path, monkeypatch) -> None:
    seen: list[tuple[int, bytes]] = []
    real = os.replace

    def replace(src, dst) -> None:
        seen.append((_mode(Path(src)), Path(dst).read_bytes()))
        real(src, dst)

    target = tmp_path / "a"
    target.write_bytes(b"old")
    monkeypatch.setattr(files.os, "replace", replace)
    files.write_bytes(target, b"new")
    assert seen == [(0o600, b"old")]                        # the old file is whole until the rename


def test_a_kept_mode_is_the_callers(tmp_path: Path) -> None:
    files.write_text(tmp_path / "note.md", "x", mode=0o644)
    assert _mode(tmp_path / "note.md") == 0o644


@pytest.mark.parametrize("step", ["replace", "chmod", "fsync"])
def test_a_failed_write_keeps_the_old_file_and_leaves_nothing_beside_it(tmp_path: Path, monkeypatch, step: str) -> None:
    target = tmp_path / "a"
    target.write_bytes(b"old")

    def boom(*a, **k) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files.os, step, boom)
    with pytest.raises(OSError):
        files.write_bytes(target, b"new", fsync=True)
    assert target.read_bytes() == b"old" and os.listdir(tmp_path) == ["a"]


def test_a_link_is_replaced_and_what_it_pointed_at_is_untouched(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.write_bytes(b"theirs")
    link = tmp_path / "link"
    link.symlink_to(outside)
    files.write_bytes(link, b"ours")
    assert outside.read_bytes() == b"theirs" and not link.is_symlink() and link.read_bytes() == b"ours"


def test_the_folder_is_the_callers_to_make(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        files.write_bytes(tmp_path / "missing" / "a", b"x")


def test_reading(tmp_path: Path) -> None:
    good, listed, broken, binary = (tmp_path / n for n in ("good", "list", "broken", "binary"))
    good.write_text('{"a": "é"}', encoding="utf-8")
    listed.write_text("[1]")
    broken.write_text('{"a"')
    binary.write_bytes(b"\xff\xfe")
    assert files.read_json(good) == files.read_dict(good) == {"a": "é"}
    assert files.read_json(listed) == [1] and files.read_dict(listed) == {}
    for path in (broken, binary, tmp_path / "missing", tmp_path):
        assert files.read_json(path) is None and files.read_dict(path) == {}
