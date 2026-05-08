import logging
from pathlib import Path
from typing import Dict, List, Optional

from pipeline.obsidian_parser import extract_frontmatter
from vault._scan import iter_markdown_files

logger = logging.getLogger(__name__)


def find_publishable(
    vault_path: str,
    where: Optional[Dict[str, str]] = None,
    tags: Optional[List[str]] = None,
) -> List[str]:
    """Scan the vault for MD files matching the given frontmatter filters.

    `where` matches frontmatter scalars by case-insensitive string equality
    (so True == "true", 1 == "1"). `tags` requires every listed tag to appear
    in the note's `tags` frontmatter (list or singular string both accepted).
    Filters are AND'd. Returns sorted vault-relative POSIX paths.

    Returns [] when both filters are empty — callers must specify at least one,
    so we never accidentally match the entire vault."""
    if not where and not tags:
        return []

    where = where or {}
    tags = tags or []
    vault = Path(vault_path)
    matches: List[str] = []

    for md in iter_markdown_files(vault):
        try:
            text = md.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as e:
            logger.warning("vault_query: skipping unreadable %s: %s", md, e)
            continue

        fm = extract_frontmatter(text)
        if not fm:
            # No frontmatter -> can't satisfy any filter.
            continue

        if not _match_where(fm, where):
            continue
        if not _match_tags(fm, tags):
            continue

        matches.append(md.relative_to(vault).as_posix())

    return sorted(matches)


def _match_where(fm: dict, where: Dict[str, str]) -> bool:
    for key, expected in where.items():
        if key not in fm:
            return False
        if str(fm[key]).strip().lower() != expected.strip().lower():
            return False
    return True


def _match_tags(fm: dict, required: List[str]) -> bool:
    if not required:
        return True
    raw = fm.get("tags")
    if isinstance(raw, str):
        fm_tags = [raw]
    elif isinstance(raw, list):
        fm_tags = raw
    else:
        return False
    fm_set = {str(t).lower() for t in fm_tags}
    return all(t.lower() in fm_set for t in required)
