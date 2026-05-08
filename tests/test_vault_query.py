"""Tests for find_publishable: frontmatter filter, tag filter, hidden-dir skip."""

from vault.vault_query import find_publishable


def _write(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_returns_empty_when_no_filters(tmp_path):
    _write(tmp_path / "a.md", "---\npublish: true\n---\nbody")
    assert find_publishable(str(tmp_path)) == []


def test_where_matches_case_insensitive_scalar(tmp_path):
    _write(tmp_path / "a.md", "---\npublish: true\n---\n")
    _write(tmp_path / "b.md", "---\npublish: false\n---\n")
    _write(tmp_path / "c.md", "---\nstatus: ready\n---\n")
    # bool True stringifies to "True", which lowercases to "true"
    assert find_publishable(str(tmp_path), where={"publish": "true"}) == ["a.md"]


def test_tag_filter_requires_all_tags(tmp_path):
    _write(tmp_path / "a.md", "---\ntags: [blog, demo]\n---\n")
    _write(tmp_path / "b.md", "---\ntags: [blog]\n---\n")
    _write(tmp_path / "c.md", "---\ntags: demo\n---\n")  # singular string
    assert find_publishable(str(tmp_path), tags=["blog"]) == ["a.md", "b.md"]
    assert find_publishable(str(tmp_path), tags=["blog", "demo"]) == ["a.md"]


def test_skips_hidden_dirs(tmp_path):
    _write(tmp_path / "good.md", "---\npublish: true\n---\n")
    _write(tmp_path / ".obsidian" / "config.md", "---\npublish: true\n---\n")
    _write(tmp_path / ".trash" / "deleted.md", "---\npublish: true\n---\n")
    _write(tmp_path / "node_modules" / "dep.md", "---\npublish: true\n---\n")
    matches = find_publishable(str(tmp_path), where={"publish": "true"})
    assert matches == ["good.md"]


def test_filters_are_anded(tmp_path):
    _write(tmp_path / "a.md", "---\npublish: true\ntags: [blog]\n---\n")
    _write(tmp_path / "b.md", "---\npublish: true\ntags: [draft]\n---\n")
    matches = find_publishable(str(tmp_path),
                                where={"publish": "true"}, tags=["blog"])
    assert matches == ["a.md"]
