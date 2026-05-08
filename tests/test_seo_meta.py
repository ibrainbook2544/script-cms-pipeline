"""Tests for build_seo_meta: plugin selection, empty-fallback short-circuit."""

from pipeline.content_artifact import AISemantics, ContentArtifact
from publishers.wp.seo_meta import build_seo_meta


def _artifact(semantics=None, title="My Title"):
    return ContentArtifact(
        source_id="x.md", title=title, slug="t", raw_content="",
        semantics=semantics,
    )


def _full_semantics():
    return AISemantics(
        summary="One-line summary.",
        seo_title="Refined SEO Title",
        seo_keywords=["one", "two", "three"],
    )


def test_none_returns_empty():
    assert build_seo_meta(_artifact(_full_semantics()), "none") == {}


def test_unknown_plugin_returns_empty(caplog):
    out = build_seo_meta(_artifact(_full_semantics()), "wrong")
    assert out == {}


def test_empty_ai_fallback_short_circuits():
    # AI fallback: summary='', keywords=[], seo_title==artifact.title
    s = AISemantics(summary="", seo_title="My Title", seo_keywords=[])
    assert build_seo_meta(_artifact(s, title="My Title"), "yoast") == {}


def test_yoast_keys_emitted():
    out = build_seo_meta(_artifact(_full_semantics()), "yoast")
    assert out["_yoast_wpseo_title"] == "Refined SEO Title"
    assert out["_yoast_wpseo_metadesc"] == "One-line summary."
    assert out["_yoast_wpseo_focuskw"] == "one"
    assert "rank_math_title" not in out


def test_rankmath_keys_emitted():
    out = build_seo_meta(_artifact(_full_semantics()), "rankmath")
    assert out["rank_math_title"] == "Refined SEO Title"
    assert out["rank_math_description"] == "One-line summary."
    assert out["rank_math_focus_keyword"] == "one"
    assert "_yoast_wpseo_title" not in out


def test_all_emits_both():
    out = build_seo_meta(_artifact(_full_semantics()), "all")
    assert "_yoast_wpseo_title" in out
    assert "rank_math_title" in out
