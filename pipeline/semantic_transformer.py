import re
from typing import Dict, Optional, Tuple

from pipeline.content_artifact import ContentArtifact
from pipeline.obsidian_parser import IMAGE_EXT_PATTERN
from cache.publish_cache import PublishCache
from vault.vault_index import VaultIndex


class SemanticTransformer:
    """Rewrites markdown syntax to standard format and updates asset URLs.

    A single alternation regex finds either (a) a region we must NOT rewrite
    (fenced/inline code) or (b) one of three rewriteable constructs (wiki
    image embed, MD image, wikilink). The `_dispatch` callback inspects
    which named group matched and either preserves the match verbatim or
    produces the rewritten form. Doing image rewrites this way (instead of
    a pre-pass `str.replace`) means example syntax like `![[demo.png]]`
    inside a code fence stays untouched — same protection wikilinks get.

    Wikilinks ([[Note]] / [[Note|Display]]) resolve via VaultIndex
    (vault scan) + PublishCache (last published link). Targets that haven't
    been published yet — or don't exist in the vault — degrade to plain
    text since there's no useful URL to link to."""

    # IGNORECASE so .PNG/.JPG embeds are matched (Obsidian preserves the
    # original filename casing; phone screenshots often produce uppercase).
    # The wiki_img extension list is shared with ObsidianParser via
    # IMAGE_EXT_PATTERN so the parser collects exactly what we rewrite.
    PROTECTED_OR_REWRITE = re.compile(
        # Group `fenced`: triple-backtick OR triple-tilde code block (preserved
        # verbatim). CommonMark accepts both as fence delimiters; Obsidian
        # users encounter `~~~` most often when a code sample itself contains
        # triple backticks. Indented (4-space) code blocks are *not* protected
        # — they require line-based parsing rather than regex, and are rare
        # enough in modern markdown that the trade-off is acceptable.
        r'(?P<fenced>```[\s\S]*?```|~~~[\s\S]*?~~~)'
        # Group `inline`: inline code (preserved verbatim)
        r'|(?P<inline>`[^`\n]*`)'
        # Group `wiki_img`: ![[image.png]] embed (rewritten if uploaded)
        r'|!\[\[(?P<wiki_img>[^\]]+?\.' + IMAGE_EXT_PATTERN + r')\]\]'
        # Groups `md_alt`/`md_path`: ![alt](path) — only rewritten if path is
        # one of our tracked image local_paths AND we have a remote_url for it
        r'|!\[(?P<md_alt>[^\]]*)\]\((?P<md_path>[^)]+)\)'
        # Groups `wl_target`/`wl_alias`: [[Note]] / [[Note|Display]] — the
        # `(?<!\!)` lookbehind keeps this from matching inside ![[…]] embeds
        # whose extension wasn't in our list above.
        r'|(?<!\!)\[\[(?P<wl_target>[^|\]]+)(?:\|(?P<wl_alias>[^\]]+))?\]\]',
        re.IGNORECASE,
    )

    def __init__(
        self,
        vault_index: Optional[VaultIndex] = None,
        cache: Optional[PublishCache] = None,
        wp_site_url: Optional[str] = None,
    ):
        self.vault_index = vault_index
        self.cache = cache
        self.wp_site_url = wp_site_url.rstrip("/") if wp_site_url else None

    def transform(self, artifact: ContentArtifact) -> ContentArtifact:
        # Build a local_path -> (alt, remote_url) lookup. Only entries with a
        # populated remote_url participate in rewriting; failed uploads keep
        # their original Obsidian/MD syntax so the failure is visible in the
        # rendered post rather than silently broken.
        img_lookup: Dict[str, Tuple[str, str]] = {
            img.local_path: (img.alt_text or img.local_path, str(img.remote_url))
            for img in artifact.images
            if img.remote_url
        }

        artifact.raw_content = self.PROTECTED_OR_REWRITE.sub(
            lambda m: self._dispatch(m, img_lookup),
            artifact.raw_content,
        )
        return artifact

    def _dispatch(self, m: re.Match, img_lookup: Dict[str, Tuple[str, str]]) -> str:
        # Code regions: hand back the original match unchanged.
        if m.group("fenced") is not None or m.group("inline") is not None:
            return m.group(0)

        wiki_img = m.group("wiki_img")
        if wiki_img is not None:
            entry = img_lookup.get(wiki_img)
            if entry is None:
                return m.group(0)  # upload failed; keep Obsidian syntax visible
            alt, remote = entry
            return f"![{alt}]({remote})"

        md_path = m.group("md_path")
        if md_path is not None:
            entry = img_lookup.get(md_path)
            if entry is None:
                return m.group(0)  # external URL or untracked path; leave alone
            _, remote = entry
            return f"![{m.group('md_alt')}]({remote})"

        return self._rewrite_wikilink(m)

    def _rewrite_wikilink(self, m: re.Match) -> str:
        raw_target = m.group("wl_target").strip()
        alias = (m.group("wl_alias") or "").strip() or None
        # v1 drops anchors like #Heading or #^block; URL points at the note itself.
        target_no_anchor = raw_target.split("#", 1)[0]
        display = alias or raw_target

        url = self._resolve_url(target_no_anchor)
        if url is None:
            return display
        return f"[{display}]({url})"

    def _resolve_url(self, target: str) -> Optional[str]:
        if not self.vault_index or not self.cache:
            return None
        source_id = self.vault_index.resolve(target)
        if not source_id:
            return None
        entry = self.cache.get(source_id)
        if not entry:
            return None
        link = entry.get("link")
        if link:
            return link
        slug = entry.get("slug")
        if slug and self.wp_site_url:
            return f"{self.wp_site_url}/{slug}/"
        return None
