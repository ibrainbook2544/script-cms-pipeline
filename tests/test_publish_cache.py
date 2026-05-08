"""Tests for the idempotency cache: schema migration, atomic write,
get/upsert/drop semantics."""

import json

from cache.publish_cache import CACHE_VERSION, PublishCache, file_md5


def test_load_missing_file_returns_empty(tmp_path):
    cache = PublishCache(tmp_path / "cache.json")
    assert cache.get("anything") is None


def test_corrupted_json_starts_fresh(tmp_path):
    p = tmp_path / "cache.json"
    p.write_text("{not valid json", encoding="utf-8")
    cache = PublishCache(p)
    assert cache.get("anything") is None


def test_v1_migration_preserves_entries_and_persists(tmp_path):
    p = tmp_path / "cache.json"
    p.write_text(json.dumps({
        "version": 1,
        "entries": {
            "note.md": {
                "wp_post_id": 42,
                "content_md5": "abc",
                "title": "T", "slug": "t",
                "status": "draft",
                "last_published_at": "2025-01-01T00:00:00",
                "link": "https://example.com/t/",
            },
        },
    }), encoding="utf-8")

    PublishCache(p)  # construction triggers migration + flush

    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["version"] == CACHE_VERSION
    entry = on_disk["entries"]["note.md"]
    assert entry["remote_id"] == "42"
    assert "wp_post_id" not in entry
    # Untouched fields survive
    assert entry["link"] == "https://example.com/t/"


def test_upsert_get_drop_roundtrip(tmp_path):
    p = tmp_path / "cache.json"
    cache = PublishCache(p)
    cache.upsert("note.md", {
        "remote_id": "7", "content_md5": "x", "title": "n", "slug": "n",
        "status": "publish", "last_published_at": "2025-01-01",
    })
    assert cache.get("note.md")["remote_id"] == "7"

    # Atomic write: the .tmp file must not linger after successful upsert
    assert not (p.with_suffix(p.suffix + ".tmp")).exists()

    cache.drop("note.md")
    assert cache.get("note.md") is None


def test_unknown_version_starts_fresh(tmp_path):
    p = tmp_path / "cache.json"
    p.write_text(json.dumps({"version": 999, "entries": {"x.md": {"remote_id": "1"}}}),
                 encoding="utf-8")
    cache = PublishCache(p)
    assert cache.get("x.md") is None


def test_file_md5_is_streaming_and_deterministic(tmp_path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello world")
    h1 = file_md5(p)
    h2 = file_md5(p)
    assert h1 == h2 == "5eb63bbbe01eeed093cb22bb8f5acdc3"
