import logging
from pathlib import Path
from typing import Dict, Optional

from vault._scan import iter_markdown_files

logger = logging.getLogger(__name__)


class VaultIndex:
    """Maps Obsidian wikilink targets (note names) to source IDs (vault-relative MD paths).

    Built once per pipeline run by scanning the vault for *.md files. Used by
    SemanticTransformer to resolve [[Note Name]] → source_id, which is then
    looked up in PublishCache to get the actual WP permalink. Lookup is
    case-insensitive and matches by filename (last path segment), mirroring
    Obsidian's default wikilink resolution."""

    def __init__(self, vault_path: str):
        self.vault_path = Path(vault_path)
        self._by_name: Dict[str, str] = {}
        self._scan()

    def _scan(self) -> None:
        for md in iter_markdown_files(self.vault_path):
            rel = md.relative_to(self.vault_path).as_posix()
            key = md.stem.lower()
            existing = self._by_name.get(key)
            if existing and existing != rel:
                # Duplicate name in different folders; first wins.
                logger.warning(
                    "VaultIndex: duplicate name '%s', keeping %s over %s",
                    md.stem, existing, rel,
                )
                continue
            self._by_name[key] = rel

    def resolve(self, target: str) -> Optional[str]:
        """Resolve 'Some Note' or 'folder/Some Note' to the matching source_id, or None."""
        # Obsidian matches by name regardless of folder prefix in the wikilink.
        name = target.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        return self._by_name.get(name.lower())
