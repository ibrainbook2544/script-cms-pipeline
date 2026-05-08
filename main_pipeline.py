import argparse
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dotenv import load_dotenv

from pipeline.obsidian_parser import ObsidianParser
from pipeline.asset_processor import AssetProcessor
from pipeline.semantic_transformer import SemanticTransformer
from pipeline.ai_processor import AIEnrichmentProcessor
from publishers.base_publisher import PublishStatus
from publishers.wp.wp_publisher import WordPressPublisher
from cache.publish_cache import PublishCache, file_md5
from vault.vault_index import VaultIndex
from vault.vault_query import find_publishable

logger = logging.getLogger(__name__)


@dataclass
class PipelineStages:
    """Bundle of stage instances reused across all files in a run.

    Constructed once (per run_single / run_batch), so per-instance state —
    WordPressPublisher's term cache, AssetProcessor's HTTP Session connection
    pool, the publisher's author cache — survives across files. Rebuilding
    these per file would reset that state and turn batch mode's ~10 HTTP
    calls per shared term into ~1000.

    Use as a context manager so the requests.Session pools held by
    AssetProcessor and WordPressPublisher are closed cleanly on exit. For
    a one-shot CLI run GC would handle it eventually, but explicit close
    avoids the ResourceWarning on `--verbose` and keeps things tidy if the
    bundle ever ends up reused inside a longer-lived process."""
    parser: ObsidianParser
    assets: AssetProcessor
    ai: AIEnrichmentProcessor
    transformer: SemanticTransformer
    publisher: WordPressPublisher

    def close(self) -> None:
        self.assets.session.close()
        self.publisher.session.close()

    def __enter__(self) -> "PipelineStages":
        return self

    def __exit__(self, *_) -> None:
        self.close()

REQUIRED_KEYS = (
    "VAULT_PATH",
    "PICGO_URL",
    "WP_SITE_URL",
    "WP_USERNAME",
    "WP_APP_PASSWORD",
)

PLACEHOLDERS = {
    "",
    "xxxx xxxx xxxx xxxx",
    "/path/to/your/obsidian/vault",
    "https://yourblog.com",
}

PROJECT_ROOT = Path(__file__).parent
DEFAULT_CACHE_PATH = PROJECT_ROOT / ".publish_cache.json"


class PipelineOutcome(Enum):
    CREATED = "created"
    UPDATED = "updated"
    SKIPPED = "skipped"
    FAILED = "failed"


def setup_logging(verbosity: int) -> None:
    """verbosity: -1 quiet (warnings+), 0 default (info+), 1 verbose (debug+)."""
    if verbosity <= -1:
        level = logging.WARNING
    elif verbosity >= 1:
        level = logging.DEBUG
    else:
        level = logging.INFO
    logging.basicConfig(
        level=level,
        format="%(levelname)s [%(name)s] %(message)s",
    )


def load_config() -> dict:
    # Anchor to project root so the script works regardless of cwd.
    load_dotenv(PROJECT_ROOT / ".env")
    cfg = {k: os.getenv(k, "") for k in REQUIRED_KEYS}
    bad = [k for k, v in cfg.items() if v in PLACEHOLDERS]
    if bad:
        # Use plain print here: this can fire before logging is set up.
        print(
            "Missing or placeholder config: "
            + ", ".join(bad)
            + ". Fill them in .env (see .env.example).",
            file=sys.stderr,
        )
        sys.exit(2)
    # Reject obviously-broken VAULT_PATH up front. Without this, a typo'd path
    # only surfaces once we try to read the first markdown file — for a batch
    # filter that would happen *after* find_publishable already silently
    # returned [] (because rglob on a missing path yields nothing).
    vault = Path(cfg["VAULT_PATH"]).expanduser()
    if not vault.is_dir():
        print(
            f"VAULT_PATH does not point to a directory: {vault}",
            file=sys.stderr,
        )
        sys.exit(2)
    cfg["VAULT_PATH"] = str(vault)
    return cfg


def _build_stages(cfg: dict, cache: PublishCache, vault_index: VaultIndex) -> PipelineStages:
    """Construct each stage exactly once. Stateful instances (Session pools,
    term cache, author cache) are shared across every file in the run."""
    return PipelineStages(
        parser=ObsidianParser(cfg["VAULT_PATH"]),
        assets=AssetProcessor(cfg["PICGO_URL"], cfg["VAULT_PATH"]),
        ai=AIEnrichmentProcessor(),
        transformer=SemanticTransformer(
            vault_index=vault_index,
            cache=cache,
            wp_site_url=cfg["WP_SITE_URL"],
        ),
        publisher=WordPressPublisher(
            cfg["WP_SITE_URL"],
            cfg["WP_USERNAME"],
            cfg["WP_APP_PASSWORD"],
            seo_plugin=os.getenv("WP_SEO_PLUGIN", "none").strip().lower(),
            vault_path=cfg["VAULT_PATH"],
        ),
    )


def _run_one(
    file_rel_path: str,
    status: str,
    force: bool,
    dry_run: bool,
    vault_path: str,
    cache: PublishCache,
    stages: PipelineStages,
) -> Tuple[PipelineOutcome, Optional[str]]:
    """Run the pipeline on one MD file. Returns (outcome, error_msg).

    error_msg is set only when outcome == FAILED. The caller is responsible for
    aggregation: single-file mode exits non-zero on failure; batch mode counts
    and continues.

    Cache write happens AFTER successful publish. If the cache write itself
    fails (rare — disk full, permissions), the post exists on WP but no local
    record of it; the next run would create a duplicate. Acceptable trade-off
    versus writing the cache speculatively before publish."""
    full_path = Path(vault_path) / file_rel_path
    if not full_path.exists():
        return PipelineOutcome.FAILED, f"File not found: {full_path}"

    current_md5 = file_md5(full_path)
    cached = cache.get(file_rel_path)

    if (
        not force
        and cached
        and cached["content_md5"] == current_md5
        and cached["status"] == status
    ):
        logger.info(
            "[%s] No changes since last publish (post #%s); skipping.",
            file_rel_path, cached["remote_id"],
        )
        return PipelineOutcome.SKIPPED, None

    artifact = stages.parser.parse_file(file_rel_path)
    artifact.status = status

    artifact = stages.assets.process(artifact)
    artifact = stages.ai.process(artifact)
    artifact = stages.transformer.transform(artifact)

    if dry_run:
        # print(), not logger.info — dry-run lines are the entire point of the
        # mode, so they must survive --quiet. Same rationale as the batch
        # summary at the bottom of run_batch().
        print(
            f"[{file_rel_path}] DRY RUN — would "
            f"{'update' if cached else 'create'} post "
            f"(title={artifact.title!r}, slug={artifact.slug!r}, "
            f"{len(artifact.images)} images, "
            f"{len(artifact.platform_meta.get('failed_uploads', []))} failed_uploads)"
        )
        return (PipelineOutcome.UPDATED if cached else PipelineOutcome.CREATED), None

    existing_id = cached["remote_id"] if cached else None
    result = stages.publisher.publish(artifact, existing_id=existing_id)

    if result.status == PublishStatus.NOT_FOUND:
        cache.drop(file_rel_path)
        result = stages.publisher.publish(artifact, existing_id=None)

    if result.status == PublishStatus.FAILED:
        return PipelineOutcome.FAILED, result.error

    if result.remote_id is None:
        return PipelineOutcome.FAILED, "Publisher returned no remote_id"

    entry = {
        "remote_id": result.remote_id,
        "content_md5": current_md5,
        "title": artifact.title,
        "slug": artifact.slug,
        "status": status,
        "last_published_at": datetime.now().astimezone().isoformat(),
    }
    if result.url:
        entry["link"] = result.url
    cache.upsert(file_rel_path, entry)

    if result.status == PublishStatus.UPDATED:
        logger.info("[%s] Updated WP Post ID: %s", file_rel_path, result.remote_id)
        return PipelineOutcome.UPDATED, None
    logger.info("[%s] Created WP Post ID: %s", file_rel_path, result.remote_id)
    return PipelineOutcome.CREATED, None


def run_single(file_rel_path: str, status: str, force: bool, dry_run: bool, cache_path: Path) -> None:
    cfg = load_config()
    cache = PublishCache(cache_path)
    vault_index = VaultIndex(cfg["VAULT_PATH"])
    with _build_stages(cfg, cache, vault_index) as stages:
        try:
            outcome, error = _run_one(
                file_rel_path, status, force, dry_run,
                cfg["VAULT_PATH"], cache, stages,
            )
        except Exception:
            logger.exception("Critical error in pipeline")
            sys.exit(1)
    if outcome == PipelineOutcome.FAILED:
        logger.error("Publish failed: %s", error)
        sys.exit(1)


def run_batch(
    where: Dict[str, str],
    tags: List[str],
    status: str,
    force: bool,
    dry_run: bool,
    cache_path: Path,
) -> None:
    cfg = load_config()
    cache = PublishCache(cache_path)
    vault_index = VaultIndex(cfg["VAULT_PATH"])

    selected = find_publishable(cfg["VAULT_PATH"], where=where, tags=tags)
    if not selected:
        logger.info("No files matched the given filter.")
        return

    logger.info("Selected %d file(s) for batch publish.", len(selected))
    counts = {o: 0 for o in PipelineOutcome}
    failures: List[Tuple[str, str]] = []

    with _build_stages(cfg, cache, vault_index) as stages:
        for rel in selected:
            try:
                outcome, error = _run_one(
                    rel, status, force, dry_run,
                    cfg["VAULT_PATH"], cache, stages,
                )
            except Exception as e:
                logger.exception("Unhandled exception while publishing %s", rel)
                outcome, error = PipelineOutcome.FAILED, str(e)
            counts[outcome] += 1
            if outcome == PipelineOutcome.FAILED:
                failures.append((rel, error or "unknown error"))

    # Final summary uses print() not logger: it's the human-readable report
    # that batch users want even with --quiet. Logger output may be filtered.
    print()
    prefix = "[DRY RUN] " if dry_run else ""
    print(
        f"{prefix}Batch summary: {len(selected)} selected | "
        f"{counts[PipelineOutcome.CREATED]} created | "
        f"{counts[PipelineOutcome.UPDATED]} updated | "
        f"{counts[PipelineOutcome.SKIPPED]} skipped | "
        f"{counts[PipelineOutcome.FAILED]} failed"
    )
    if failures:
        print("Failed:")
        for rel, err in failures:
            print(f"  - {rel}: {err}")


def _parse_where(raw: str) -> Dict[str, str]:
    """Parse '--where key=value,k2=v2' into a dict. Empty string -> {}."""
    out: Dict[str, str] = {}
    if not raw:
        return out
    for pair in raw.split(","):
        if "=" not in pair:
            logger.warning("Ignoring malformed --where pair: %r (expected key=value)", pair)
            continue
        k, v = pair.split("=", 1)
        out[k.strip()] = v.strip()
    return out


if __name__ == "__main__":
    cli_parser = argparse.ArgumentParser(
        description="Obsidian to WordPress Content Pipeline"
    )
    cli_parser.add_argument(
        "file",
        nargs="?",
        help="Relative path to the MD file in vault (omit for batch mode)",
    )
    cli_parser.add_argument(
        "--status",
        choices=["draft", "publish"],
        default="draft",
        help="Post status",
    )
    cli_parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore the cache and republish even if the source MD5 is unchanged",
    )
    cli_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run all stages including AI but skip the actual WP publish call. "
             "Cache is NOT updated. Useful for previewing batch selection or "
             "validating semantic output without touching the live site.",
    )
    cli_parser.add_argument(
        "--where",
        default="",
        help="Batch frontmatter filter, e.g. --where publish=true,status=ready",
    )
    cli_parser.add_argument(
        "--tag",
        action="append",
        default=[],
        help="Batch tag filter (repeatable, AND'd). Matches against the note's `tags` frontmatter list.",
    )
    cli_parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Verbose output (DEBUG level).",
    )
    cli_parser.add_argument(
        "-q", "--quiet",
        action="store_true",
        help="Quiet output (WARNING level and above only).",
    )
    cli_parser.add_argument(
        "--cache-path",
        default=str(DEFAULT_CACHE_PATH),
        help="Path to the idempotency cache JSON file. Defaults to "
             "<project root>/.publish_cache.json. Override when running "
             "the script against multiple WP sites from the same vault, "
             "or when the project lives on a read-only mount.",
    )

    args = cli_parser.parse_args()
    setup_logging(verbosity=1 if args.verbose else (-1 if args.quiet else 0))
    where = _parse_where(args.where)
    cache_path = Path(args.cache_path).expanduser()

    if args.file:
        if where or args.tag:
            print("Single-file mode does not use --where / --tag.", file=sys.stderr)
            sys.exit(2)
        run_single(args.file, args.status, args.force, args.dry_run, cache_path)
    else:
        if not where and not args.tag:
            print("Batch mode requires at least one of --where or --tag.", file=sys.stderr)
            sys.exit(2)
        run_batch(where, args.tag, args.status, args.force, args.dry_run, cache_path)
