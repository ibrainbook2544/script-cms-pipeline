"""Tests for ObsidianParser: frontmatter, slug fallback, cover extraction,
image collection, cover-vs-body dedup."""

from pipeline.obsidian_parser import (
    ObsidianParser,
    _slugify_title,
    extract_frontmatter,
)


def test_extract_frontmatter_missing():
    assert extract_frontmatter("no frontmatter here") == {}


def test_extract_frontmatter_preserves_trailing_dash():
    """Regression: an earlier version used .strip('---') which character-stripped
    legitimate trailing dashes from values on the last line."""
    fm = extract_frontmatter("---\nslug: my-post-\nkey: end-with-dash-\n---\nbody")
    assert fm == {"slug": "my-post-", "key": "end-with-dash-"}


def test_extract_frontmatter_invalid_yaml_returns_empty():
    assert extract_frontmatter("---\n: : : :\n---\nbody") == {}


def test_slugify_unhandleable_input_falls_back_to_hash():
    """python-slugify transliterates CJK via pinyin (unidecode), so the
    hash fallback only triggers on input it genuinely can't handle —
    pure emoji is the canonical example."""
    s = _slugify_title("🚀🎉🌟")
    assert s.startswith("post-") and len(s) == len("post-") + 10
    # Deterministic — same input → same slug
    assert s == _slugify_title("🚀🎉🌟")


def test_slugify_cjk_uses_pinyin_transliteration():
    """python-slugify hands CJK to unidecode, which produces pinyin. We
    accept that — the slug is at least URL-safe and stable."""
    s = _slugify_title("我的笔记")
    assert s and s.replace("-", "").isalnum()


def test_slugify_ascii_uses_python_slugify():
    assert _slugify_title("My Cool Post") == "my-cool-post"


def test_parse_file_full_flow(tmp_path):
    md = tmp_path / "note.md"
    md.write_text("""---
title: Hello
slug: hello-world
author: Alice
cover: hero.png
tags: [blog, demo]
---
Body with ![[hero.png]] (cover) and ![[shot.PNG]] (uppercase, body-only).
""", encoding="utf-8")
    art = ObsidianParser(str(tmp_path)).parse_file("note.md")

    assert art.title == "Hello"
    assert art.slug == "hello-world"
    assert art.author == "Alice"
    assert art.cover_image_path == "hero.png"
    assert art.tags == ["blog", "demo"]
    # Cover is filtered out of images even though it's also in the body;
    # uppercase .PNG is collected (case-insensitive extension).
    assert [img.local_path for img in art.images] == ["shot.PNG"]


def test_parse_file_cover_in_obsidian_embed_syntax(tmp_path):
    md = tmp_path / "note.md"
    md.write_text("""---
title: T
cover: "![[hero.jpg]]"
---
""", encoding="utf-8")
    art = ObsidianParser(str(tmp_path)).parse_file("note.md")
    assert art.cover_image_path == "hero.jpg"


def test_parse_file_no_frontmatter_falls_back(tmp_path):
    md = tmp_path / "Plain Note.md"
    md.write_text("Just body.", encoding="utf-8")
    art = ObsidianParser(str(tmp_path)).parse_file("Plain Note.md")
    assert art.title == "Plain Note"
    assert art.slug == "plain-note"
    assert art.author is None
    assert art.categories == ["Uncategorized"]


def test_parse_file_skips_remote_image_urls(tmp_path):
    md = tmp_path / "x.md"
    md.write_text(
        "![remote](https://example.com/x.png) "
        "![also-remote](HTTPS://example.com/y.png) "
        "![local](relative.png)",
        encoding="utf-8",
    )
    art = ObsidianParser(str(tmp_path)).parse_file("x.md")
    assert [img.local_path for img in art.images] == ["relative.png"]
