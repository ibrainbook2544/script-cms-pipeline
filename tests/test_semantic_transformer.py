"""Tests for SemanticTransformer: code-block protection (``` / ~~~ / inline),
image rewrite via remote_url lookup, wikilink resolution + plain-text fallback."""

from unittest.mock import MagicMock

from pipeline.content_artifact import ContentArtifact, ImageResource
from pipeline.semantic_transformer import SemanticTransformer


def _artifact(content: str, images=None) -> ContentArtifact:
    return ContentArtifact(
        source_id="x.md", title="T", slug="t",
        raw_content=content,
        images=images or [],
    )


def test_uploaded_image_is_rewritten():
    img = ImageResource(
        local_path="demo.png",
        remote_url="https://cdn.example.com/demo.png",
        alt_text="Demo",
    )
    out = SemanticTransformer().transform(
        _artifact("![[demo.png]]", images=[img])
    ).raw_content
    assert out == "![Demo](https://cdn.example.com/demo.png)"


def test_failed_upload_keeps_obsidian_syntax():
    """Image with no remote_url means upload failed; the rewriter must
    leave the embed visible so the failure surfaces in the rendered post."""
    img = ImageResource(local_path="missing.png")  # no remote_url
    out = SemanticTransformer().transform(
        _artifact("![[missing.png]]", images=[img])
    ).raw_content
    assert "![[missing.png]]" in out


def test_backtick_fence_protects_both_wikilinks_and_images():
    img = ImageResource(
        local_path="demo.png",
        remote_url="https://cdn.example.com/demo.png",
    )
    out = SemanticTransformer().transform(_artifact(
        "```\n[[Note]] and ![[demo.png]] inside fence\n```",
        images=[img],
    )).raw_content
    assert "[[Note]]" in out
    assert "![[demo.png]] inside fence" in out


def test_tilde_fence_also_protects():
    img = ImageResource(
        local_path="demo.png",
        remote_url="https://cdn.example.com/demo.png",
    )
    out = SemanticTransformer().transform(_artifact(
        "~~~\n[[Note]] and ![[demo.png]]\n~~~",
        images=[img],
    )).raw_content
    assert "[[Note]]" in out
    assert "![[demo.png]]" in out


def test_inline_code_protects():
    out = SemanticTransformer().transform(
        _artifact("Inline `[[Note]]` should stay literal")
    ).raw_content
    assert "`[[Note]]`" in out


def test_uppercase_extension_matches():
    img = ImageResource(
        local_path="phone.HEIC",
        remote_url="https://cdn.example.com/phone.HEIC",
    )
    out = SemanticTransformer().transform(
        _artifact("![[phone.HEIC]]", images=[img])
    ).raw_content
    # The Obsidian embed syntax disappears (it got rewritten),
    # and the standard MD image points at the remote URL.
    assert "![[phone.HEIC]]" not in out
    assert out == "![phone.HEIC](https://cdn.example.com/phone.HEIC)"


def test_wikilink_unknown_target_falls_back_to_plain_text():
    out = SemanticTransformer().transform(
        _artifact("See [[Unknown Note]] for details.")
    ).raw_content
    assert out == "See Unknown Note for details."


def test_wikilink_resolves_via_index_and_cache():
    vault_index = MagicMock()
    vault_index.resolve.return_value = "real.md"
    cache = MagicMock()
    cache.get.return_value = {
        "remote_id": "1", "title": "Real", "slug": "real-note",
        "link": "https://blog.example.com/real-note/",
        "content_md5": "x", "status": "publish", "last_published_at": "0",
    }
    xform = SemanticTransformer(vault_index=vault_index, cache=cache)
    out = xform.transform(_artifact("See [[Real Note|the real one]].")).raw_content
    assert out == "See [the real one](https://blog.example.com/real-note/)."


def test_wikilink_anchor_stripped():
    vault_index = MagicMock()
    vault_index.resolve.return_value = "real.md"
    cache = MagicMock()
    cache.get.return_value = {
        "remote_id": "1", "title": "Real", "slug": "real",
        "link": "https://x/y/",
        "content_md5": "x", "status": "publish", "last_published_at": "0",
    }
    xform = SemanticTransformer(vault_index=vault_index, cache=cache)
    out = xform.transform(_artifact("[[Real Note#Heading]]")).raw_content
    # Display text retains the anchor; URL points at the note itself
    assert out == "[Real Note#Heading](https://x/y/)"
    # Anchor stripped before resolve()
    vault_index.resolve.assert_called_with("Real Note")
