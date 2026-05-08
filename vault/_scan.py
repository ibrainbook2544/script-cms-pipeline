"""Shared vault traversal helper.

Used by VaultIndex (wikilink resolution) and find_publishable (batch filter)
so both stages agree on what counts as a publishable note. The rule:
- skip any path component starting with `.` (Obsidian's `.obsidian/`,
  `.trash/`, the surrounding `.git/`, etc.),
- skip a small set of named offenders (`node_modules`, …) that don't start
  with `.` but should never contain blog content.

The check is on path components, not just the file name, so a note buried
under `notes/.archive/draft.md` is also skipped."""

from pathlib import Path
from typing import Iterator

# Tool-managed directories that don't already start with a dot. Add cautiously
# — anything here is hidden from both wikilink targets and batch publishing.
SKIP_DIR_NAMES = frozenset({
    "node_modules",
})


def _is_excluded(parts: tuple) -> bool:
    return any(p.startswith(".") or p in SKIP_DIR_NAMES for p in parts)


def iter_markdown_files(vault: Path) -> Iterator[Path]:
    """Yield every `.md` file under `vault` that lives outside hidden/tool
    directories. Vault-relative paths are computed by the caller."""
    for md in vault.rglob("*.md"):
        if _is_excluded(md.relative_to(vault).parts[:-1]):
            continue
        yield md
