import asyncio
import json
import logging

from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage

from pipeline.content_artifact import ContentArtifact, AISemantics

logger = logging.getLogger(__name__)

# Soft cap on raw_content sent to Claude. The SDK + model can take much more,
# but truncating keeps latency and token cost predictable for batch runs.
# Empirically 30k chars covers >95% of long-form blog posts in full.
CONTENT_CHAR_LIMIT = 30_000


class AIEnrichmentProcessor:
    """Uses Claude via claude-agent-sdk (reusing the local Claude Code login)
    to generate summary and SEO metadata. Requires the Claude Code CLI to be
    installed and already authenticated."""

    SCHEMA = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "seo_title": {"type": "string"},
            "seo_keywords": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
        "required": ["summary", "seo_title", "seo_keywords"],
    }

    def process(self, artifact: ContentArtifact) -> ContentArtifact:
        logger.info("Enriching semantics via AI for: %s", artifact.title)
        try:
            data = asyncio.run(
                self._enrich(artifact.title, artifact.raw_content[:CONTENT_CHAR_LIMIT])
            )
            artifact.semantics = AISemantics(
                summary=data.get("summary", ""),
                seo_title=data.get("seo_title", artifact.title),
                seo_keywords=data.get("seo_keywords", []),
                key_points=[],
            )
        except Exception as e:
            logger.error("AI enrichment failed: %s", e)
            artifact.semantics = AISemantics(
                summary="", seo_title=artifact.title, seo_keywords=[]
            )
        return artifact

    async def _enrich(self, title: str, content: str) -> dict:
        options = ClaudeAgentOptions(
            output_format={"type": "json_schema", "schema": self.SCHEMA},
        )
        prompt = (
            "Analyze this Markdown article and produce SEO metadata. "
            "Return JSON with `summary` (<=150 chars, in the same language as the content), "
            "`seo_title` (refined version of the article title, in the same language), "
            "and `seo_keywords` (exactly 5 items, in the same language).\n\n"
            f"Title: {title}\n\n"
            f"Content:\n{content}"
        )

        # Drain the iterator fully — returning early leaves the SDK's async
        # generator dangling and triggers an aclose() race during shutdown.
        structured = None
        raw = None
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                structured = getattr(message, "structured_output", None) or structured
                raw = getattr(message, "result", None) or raw

        if structured:
            return structured
        if raw:
            return json.loads(raw)
        raise RuntimeError("Claude returned no usable output")
