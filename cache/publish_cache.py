import json
import hashlib
import logging
from pathlib import Path
from typing import NotRequired, Optional, Tuple, TypedDict

logger = logging.getLogger(__name__)

CACHE_VERSION = 2


class CacheEntry(TypedDict):
    # Platform-agnostic remote identifier (WP int as str, Ghost UUID, file path...).
    # Stored as str so the same schema works across publishers.
    remote_id: str
    content_md5: str
    title: str
    slug: str
    status: str
    last_published_at: str
    # Permalink returned by the publisher. Populated on subsequent publishes;
    # SemanticTransformer reads this for wikilink resolution.
    link: NotRequired[str]


class PublishCache:
    """JSON-backed cache mapping source_id -> last published post.

    Used to (a) skip the pipeline when source MD5 is unchanged and
    (b) update the existing remote post instead of creating a duplicate."""

    def __init__(self, cache_path: Path):
        self.path = cache_path
        self._data, migrated = self._load()
        # Persist a v1->v2 migration immediately. Otherwise, if the run is
        # all-SKIPPED (no upserts, no drops), the on-disk file stays in v1
        # form and we re-migrate every subsequent run.
        if migrated:
            self._flush()

    def _load(self) -> Tuple[dict, bool]:
        """Returns (data, was_migrated)."""
        if not self.path.exists():
            return {"version": CACHE_VERSION, "entries": {}}, False
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Cache load failed (%s); starting fresh", e)
            return {"version": CACHE_VERSION, "entries": {}}, False

        version = data.get("version")
        if version == CACHE_VERSION:
            return data, False
        if version == 1:
            return self._migrate_v1_to_v2(data), True
        logger.warning(
            "Unknown cache version %r in %s; starting fresh", version, self.path
        )
        return {"version": CACHE_VERSION, "entries": {}}, False

    @staticmethod
    def _migrate_v1_to_v2(data: dict) -> dict:
        # v1 had `wp_post_id: int`; v2 uses `remote_id: str` so the schema
        # works for non-WP publishers without losing the user's idempotency state.
        migrated_entries = {}
        for sid, entry in data.get("entries", {}).items():
            new_entry = dict(entry)
            if "wp_post_id" in new_entry and "remote_id" not in new_entry:
                new_entry["remote_id"] = str(new_entry.pop("wp_post_id"))
            migrated_entries[sid] = new_entry
        logger.info(
            "Migrated %d cache entries from v1 to v2", len(migrated_entries)
        )
        return {"version": CACHE_VERSION, "entries": migrated_entries}

    def get(self, source_id: str) -> Optional[CacheEntry]:
        return self._data["entries"].get(source_id)

    def upsert(self, source_id: str, entry: CacheEntry) -> None:
        self._data["entries"][source_id] = entry
        self._flush()

    def drop(self, source_id: str) -> None:
        self._data["entries"].pop(source_id, None)
        self._flush()

    def _flush(self) -> None:
        # Atomic write so a crash mid-write can't corrupt the cache.
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self.path)


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()
