import hashlib
import logging
import re
from pathlib import Path

import yaml
from slugify import slugify

from pipeline.content_artifact import ContentArtifact, ImageResource

logger = logging.getLogger(__name__)

FRONTMATTER_RE = re.compile(r'^---[\s\S]+?---')

# Frontmatter keys checked, in priority order, when looking for a cover image.
COVER_KEYS = ("cover", "featured_image", "banner")

# Image extensions we recognize in `![[wiki-embed.ext]]` and rewrite. Shared
# with semantic_transformer so the parser and the rewriter agree on which
# embeds to track. Keep lowercase here; the regex compiles with IGNORECASE
# so phone screenshots (`.PNG`, `.JPG`, `.HEIC`) match too.
IMAGE_EXTENSIONS = ("png", "jpg", "jpeg", "gif", "webp", "svg", "heic")
IMAGE_EXT_PATTERN = "(?:" + "|".join(IMAGE_EXTENSIONS) + ")"

IMAGE_EMBED_RE = re.compile(
    r'!\[\[(.*?\.' + IMAGE_EXT_PATTERN + r')\]\]',
    re.IGNORECASE,
)
MD_IMAGE_RE = re.compile(r'!\[(.*?)\]\((.*?)\)')


def extract_frontmatter(text: str) -> dict:
    """Parse YAML frontmatter (between leading --- markers) into a dict.

    Returns {} if no frontmatter is present or YAML parsing fails. Module-level
    so vault_query can reuse it for filter scans without instantiating a parser.

    Uses a slice — match[3:-3] — to peel off the leading and trailing `---`
    delimiters. Earlier versions used `.strip('---')`, which strips matching
    *characters* from each end, so a value ending in `-` (e.g. `key: bar-`)
    on the last line would have its trailing dash silently eaten."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}
    try:
        return yaml.safe_load(match.group(0)[3:-3]) or {}
    except yaml.YAMLError:
        return {}


def _slugify_title(title: str) -> str:
    """Slugify with non-ASCII fallback. python-slugify transliterates CJK/emoji
    away; if the result is empty we fall back to a deterministic hash so the
    same title always produces the same slug and the URL stays valid."""
    s = slugify(title, lowercase=True)
    if s:
        return s
    return "post-" + hashlib.md5(title.encode("utf-8")).hexdigest()[:10]


class ObsidianParser:
    """Parser to convert Obsidian MD files into ContentArtifact objects"""
    def __init__(self, vault_path: str):
        self.vault_path = Path(vault_path)

    def parse_file(self, file_rel_path: str) -> ContentArtifact:
        full_path = self.vault_path / file_rel_path
        if not full_path.exists():
            raise FileNotFoundError(f"File not found: {full_path}")

        with open(full_path, "r", encoding="utf-8") as f:
            raw_text = f.read()

        metadata = extract_frontmatter(raw_text)
        content_body = self._strip_frontmatter(raw_text)
        images = self._collect_images(content_body)

        title = metadata.get("title") or full_path.stem
        slug = metadata.get("slug") or _slugify_title(title)

        cover = self._extract_cover(metadata)
        # If the cover is also embedded in the body, drop the body entry so
        # AssetProcessor doesn't upload it to PicGo while WordPressPublisher
        # uploads the same file to WP's media library — the cover would end
        # up duplicated across two stores. The cover wins because WP needs
        # the media-library copy for `featured_media` to work.
        if cover:
            images = [img for img in images if img.local_path != cover]

        # `author` is left as None when the frontmatter doesn't set it, so
        # WordPressPublisher knows to skip the lookup entirely and let WP
        # default to the authenticated user.
        author_raw = metadata.get("author")
        author = str(author_raw).strip() if author_raw else None

        return ContentArtifact(
            source_id=file_rel_path,
            title=title,
            slug=slug,
            raw_content=content_body,
            images=images,
            cover_image_path=cover,
            author=author or None,
            tags=metadata.get("tags", []) or [],
            categories=metadata.get("categories", ["Uncategorized"]) or ["Uncategorized"],
        )

    @staticmethod
    def _extract_cover(metadata: dict) -> str | None:
        for key in COVER_KEYS:
            val = metadata.get(key)
            if not val:
                continue
            if isinstance(val, str):
                # Obsidian sometimes stores cover as `![[image.png]]`; strip braces.
                stripped = val.strip()
                if stripped.startswith("![[") and stripped.endswith("]]"):
                    stripped = stripped[3:-2]
                elif stripped.startswith("[[") and stripped.endswith("]]"):
                    stripped = stripped[2:-2]
                return stripped or None
            logger.warning("Frontmatter %r has unexpected type %s; skipping", key, type(val))
        return None

    def _strip_frontmatter(self, text: str) -> str:
        return FRONTMATTER_RE.sub('', text).strip()

    def _collect_images(self, text: str) -> list[ImageResource]:
        images = []
        # Find ![[image.png]] (case-insensitive extension)
        for img in IMAGE_EMBED_RE.findall(text):
            images.append(ImageResource(local_path=img))
        # Find ![alt](image.png). Filter out remote URLs (http://, https://,
        # data:) — case-insensitive so HTTPS:// and similar typos still skip.
        for alt, path in MD_IMAGE_RE.findall(text):
            if not path.lower().startswith(("http://", "https://", "data:")):
                images.append(ImageResource(local_path=path, alt_text=alt))
        return images
