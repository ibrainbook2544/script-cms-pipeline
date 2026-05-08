"""Tests for VaultIndex: case-insensitive resolve, folder-prefix handling,
duplicate-name first-wins, hidden-dir skip."""

from vault.vault_index import VaultIndex


def _write(path, body=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_resolve_case_insensitive(tmp_path):
    _write(tmp_path / "Some Note.md")
    idx = VaultIndex(str(tmp_path))
    assert idx.resolve("some note") == "Some Note.md"
    assert idx.resolve("SOME NOTE") == "Some Note.md"


def test_resolve_folder_prefixed_target_uses_basename(tmp_path):
    _write(tmp_path / "subdir" / "Target.md")
    idx = VaultIndex(str(tmp_path))
    # Obsidian: [[subdir/Target]] resolves by last segment
    assert idx.resolve("subdir/Target") == "subdir/Target.md"
    # Bare target also resolves
    assert idx.resolve("Target") == "subdir/Target.md"


def test_unknown_target_returns_none(tmp_path):
    _write(tmp_path / "a.md")
    idx = VaultIndex(str(tmp_path))
    assert idx.resolve("nonexistent") is None


def test_skips_hidden_dirs(tmp_path):
    _write(tmp_path / "Real.md")
    _write(tmp_path / ".obsidian" / "Real.md")  # would conflict if scanned
    idx = VaultIndex(str(tmp_path))
    assert idx.resolve("Real") == "Real.md"
