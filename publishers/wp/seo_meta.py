import logging
from typing import Dict

from pipeline.content_artifact import ContentArtifact

logger = logging.getLogger(__name__)

VALID_PLUGINS = {"none", "yoast", "rankmath", "all"}


def build_seo_meta(artifact: ContentArtifact, plugin: str) -> Dict[str, str]:
    """Map AISemantics to a post-meta dict for the chosen WP SEO plugin.

    Returns {} when plugin is 'none', when the value is unrecognized, or when
    AI enrichment produced nothing useful (empty fallback path).

    Server-side requirement: the WP REST API silently rejects writes to meta
    keys that aren't registered with show_in_rest=true. See
    wp-mu-plugin/seo-meta-rest.php for a one-time mu-plugin that registers
    the keys this function emits."""
    if plugin == "none":
        return {}
    if plugin not in VALID_PLUGINS:
        logger.warning("Unknown WP_SEO_PLUGIN value '%s'; skipping SEO meta", plugin)
        return {}

    s = artifact.semantics
    if not s:
        return {}

    # AI fallback leaves summary empty, seo_keywords empty, seo_title == title.
    # Don't write empty SEO fields to WP in that case.
    if not s.summary and not s.seo_keywords and s.seo_title == artifact.title:
        return {}

    focus_kw = s.seo_keywords[0] if s.seo_keywords else ""

    meta: Dict[str, str] = {}
    if plugin in ("yoast", "all"):
        if s.seo_title:
            meta["_yoast_wpseo_title"] = s.seo_title
        if s.summary:
            meta["_yoast_wpseo_metadesc"] = s.summary
        if focus_kw:
            meta["_yoast_wpseo_focuskw"] = focus_kw
    if plugin in ("rankmath", "all"):
        if s.seo_title:
            meta["rank_math_title"] = s.seo_title
        if s.summary:
            meta["rank_math_description"] = s.summary
        if focus_kw:
            meta["rank_math_focus_keyword"] = focus_kw
    return meta
