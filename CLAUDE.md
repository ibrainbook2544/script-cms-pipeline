# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project purpose

Pipeline that converts an Obsidian Markdown note into a published WordPress post: parses the note, uploads embedded images to a PicGo image-hosting server, enriches the artifact with AI-generated SEO metadata (Claude via `claude-agent-sdk`), rewrites Obsidian-flavored Markdown to standard Markdown, and posts the result to the WordPress REST API as raw Markdown (Jetpack renders server-side).

## Run

```powershell
pip install -r requirements.txt
# copy .env.example to .env and fill in real values

# Single-file mode
python main_pipeline.py <relative-md-path> [--status draft|publish] [--force] [--dry-run] [-v|-q]
# example: python main_pipeline.py "test/demo.md"

# Batch mode (knowledge-base driven; omit the file argument)
python main_pipeline.py --where publish=true                         # all notes with frontmatter publish: true
python main_pipeline.py --where publish=true,status=ready --status publish
python main_pipeline.py --tag blog                                    # all notes whose `tags` list contains blog
python main_pipeline.py --tag blog --where publish=true --force      # combine; force republish
python main_pipeline.py --where publish=true --dry-run               # preview selection + AI without touching WP
```

`<relative-md-path>` is resolved against `VAULT_PATH` from the environment. `--status` defaults to `draft`; pass `publish` to publish immediately. `--force` ignores the idempotency cache and republishes even when the source MD5 is unchanged. `--dry-run` runs every stage including AI enrichment but skips the actual WP `POST /posts` call **and does not write to the cache** — useful for previewing what would change. `-v` enables DEBUG logging, `-q` silences anything below WARNING. `--cache-path <file>` overrides the default `.publish_cache.json` location — use it when running the pipeline against multiple WP sites from one vault (one cache file per target site keeps their idempotency state separate). **Batch mode** activates when the positional `file` argument is omitted and at least one of `--where` (comma-separated `key=value` AND filters against frontmatter scalars, case-insensitive) or `--tag` (repeatable, AND'd, matches the `tags` frontmatter list) is provided. Single-file errors `sys.exit(1)`; batch-mode errors are counted and reported in a summary that uses `print()` directly (so it survives `--quiet`), the run never aborts mid-batch.

`.env` is loaded from the project root regardless of the current working directory ([main_pipeline.py](main_pipeline.py) anchors `load_dotenv()` to `Path(__file__).parent`). `load_config()` validates that `VAULT_PATH` resolves to an actual directory and `sys.exit(2)`s if not, so a typo'd path fails fast rather than silently producing an empty batch selection.

## Tests

```powershell
pip install -r requirements-dev.txt
pytest
```

`tests/` covers the deterministic stages — `ObsidianParser` (frontmatter, slug, cover dedup), `SemanticTransformer` (code-block protection, image rewrite, wikilink resolution), `PublishCache` (v1→v2 migration, atomic write), `find_publishable` (filters + hidden-dir skip), `VaultIndex` (case-insensitive resolve), and `build_seo_meta` (plugin selection). Network stages (`AssetProcessor`, `AIEnrichmentProcessor`, `WordPressPublisher.publish`) are not covered — they're best validated with end-to-end smoke runs against a staging WP. Pytest config lives in [pyproject.toml](pyproject.toml).

## Configuration via `.env`

[main_pipeline.py](main_pipeline.py) calls `load_dotenv()` and reads five **required** keys (`VAULT_PATH`, `PICGO_URL`, `WP_SITE_URL`, `WP_USERNAME`, `WP_APP_PASSWORD`) plus one **optional** key (`WP_SEO_PLUGIN`). See [.env.example](.env.example) for the template. `load_config()` rejects empty or known-placeholder values for the five required keys with `sys.exit(2)` before any stage runs, so misconfiguration fails fast and never hits the network. `WP_SEO_PLUGIN` is read separately with default `"none"` and validated lazily in [publishers/wp/seo_meta.py](publishers/wp/seo_meta.py).

External services / prerequisites:

- **PicGo Server** — local HTTP server at `PICGO_URL` (default `http://127.0.0.1:36677/upload`).
- **Claude Code CLI** — must be installed and already authenticated. `AIEnrichmentProcessor` uses `claude-agent-sdk`, which spawns the local `claude` binary as a subprocess and reuses its login. **No `ANTHROPIC_API_KEY` or other AI key is read from `.env`.**
- **WordPress REST API** — `{WP_SITE_URL}/wp-json/wp/v2/...`. Auth uses a WP **application password**, not the login password.

## Architecture: pipeline of stages over a shared artifact

The codebase is organized around a single Pydantic data contract — `ContentArtifact` in [pipeline/content_artifact.py](pipeline/content_artifact.py) — that is mutated in place as it flows through five independent stages. The first four stages are concrete classes with one entry method each (`parse_file()` / `process()` / `transform()`); the fifth (publish) is fronted by an ABC, [publishers/base_publisher.py](publishers/base_publisher.py)'s `BasePublisher`, so multiple distribution adapters (currently only WP) can plug in without touching the runner. Adding a stage means writing another class with the same shape and inserting a call in `_run_one()`. Adding a publisher means subclassing `BasePublisher` and switching the construction call.

## Directory layout

```
AI CMS Pipeline/
├── pipeline/          # Core processing stages + shared data contract
│   ├── content_artifact.py   # Pydantic ContentArtifact / AISemantics / ImageResource
│   ├── obsidian_parser.py    # Stage 1: parse .md → artifact
│   ├── asset_processor.py    # Stage 2: upload images to PicGo
│   ├── ai_processor.py       # Stage 3: Claude AI enrichment (SEO metadata)
│   └── semantic_transformer.py  # Stage 4: rewrite Obsidian syntax + wikilinks
├── publishers/        # Distribution adapters (BasePublisher ABC + WP implementation)
│   ├── base_publisher.py     # PublishStatus enum, PublishResult dataclass, BasePublisher ABC
│   └── wp/
│       ├── wp_publisher.py   # Stage 5: WordPress REST API adapter
│       └── seo_meta.py       # SEO meta key mapping (Yoast / Rank Math)
├── vault/             # Obsidian vault operations
│   ├── vault_index.py        # Wikilink → source_id index (rglob scan)
│   └── vault_query.py        # Batch filter scan (find_publishable)
├── cache/             # Idempotency cache
│   └── publish_cache.py      # PublishCache + file_md5
├── utils/             # Cross-cutting helpers
│   └── http.py               # build_session() — shared retry/pool policy
├── wp-mu-plugin/      # WordPress server-side PHP (one-time drop-in)
│   └── seo-meta-rest.php
├── tests/             # pytest suite (deterministic stages only)
├── main_pipeline.py   # CLI entrypoint (run_single / run_batch)
├── pyproject.toml     # pytest config
├── requirements.txt
├── requirements-dev.txt
└── test/demo.md       # sample input fixture (not a pytest target)
```

The runner [main_pipeline.py](main_pipeline.py) has two execution modes:

- **Single-file**: positional `file` arg → calls `_run_one()` once; failure exits 1.
- **Batch / knowledge-base driven**: no `file` arg, `--where` and/or `--tag` filters → [vault/vault_query.py](vault/vault_query.py) `find_publishable()` walks the vault, parses frontmatter via the module-level `extract_frontmatter()` in [pipeline/obsidian_parser.py](pipeline/obsidian_parser.py), AND-filters by frontmatter scalar equality (case-insensitive, `True == "true"`) and tag membership, then loops `_run_one()` per file. Per-file failures don't abort the loop — they're aggregated into a `created/updated/skipped/failed` summary at the end. Combined with idempotency, batch mode + `--force=False` is the cheap re-publish-everything button: only files whose MD5 changed actually hit the network or AI.

Stage order as wired in [main_pipeline.py](main_pipeline.py):

1. **`ObsidianParser.parse_file(rel_path)`** in [pipeline/obsidian_parser.py](pipeline/obsidian_parser.py) — constructs the artifact from a `.md` file. Reads YAML frontmatter (`title`, `slug`, `author`, `tags`, `categories`, plus a cover image under `cover` / `featured_image` / `banner`), strips it, and collects images via two module-level compiled regexes. The recognized image extensions live in `IMAGE_EXTENSIONS` / `IMAGE_EXT_PATTERN` at module level and are **shared with `SemanticTransformer`** so what the parser collects is exactly what the rewriter recognizes; both sides use `re.IGNORECASE` so phone-camera filenames like `IMG_1234.HEIC` match. MD-image paths starting with `http://`, `https://`, or `data:` (case-insensitive) are skipped. Falls back to filename-as-title; slug fallback uses `python-slugify` (with an MD5-suffixed `post-…` fallback for all-non-ASCII titles like pure CJK, since `slugify("我的笔记")` returns `""` and would yield an empty slug). Defaults `categories` to `["Uncategorized"]`. `author` is left as `None` when frontmatter doesn't set it — that signal tells `WordPressPublisher` to skip the user lookup and let WP attribute the post to the application-password user (the previous "Admin" default produced a doomed lookup on most sites). Cover image syntax tolerates `![[img.png]]` / `[[img.png]]` wrappers. Raises `FileNotFoundError` if the path doesn't resolve.
2. **`AssetProcessor.process(artifact)`** in [pipeline/asset_processor.py](pipeline/asset_processor.py) — for each `ImageResource`, resolves the local path (first against `vault_path`, then against the markdown file's sibling directory) and POSTs `{"list": [abs_path]}` to PicGo. On success, mutates `img.remote_url` in place. **On any failure** (file not found, PicGo error, network timeout) it appends the path to `artifact.platform_meta["failed_uploads"]` so downstream stages can detect partial success. Uploads are **parallelized** through a `ThreadPoolExecutor(max_workers=4)` and share a single `requests.Session` with `urllib3.Retry` (3 retries, exponential backoff on 5xx). The cover image is **not** uploaded here — `WordPressPublisher` handles it separately because WP's `featured_media` requires the file to live in the WP media library, not on PicGo.
3. **`AIEnrichmentProcessor.process(artifact)`** in [pipeline/ai_processor.py](pipeline/ai_processor.py) — sends the first 30,000 chars of `raw_content` (and the title) to Claude via `claude-agent-sdk`, requesting JSON-schema-constrained output (`summary`, `seo_title`, `seo_keywords`). The async `query()` is wrapped in `asyncio.run()`. The async iterator is **drained fully** before returning — early `return` leaves the SDK's generator dangling and triggers an `aclose()` race at shutdown. Populates `artifact.semantics` (`AISemantics`); on any error falls back to an empty `AISemantics` rather than raising, so downstream stages can always assume `artifact.semantics` is non-None.
4. **`SemanticTransformer.transform(artifact)`** in [pipeline/semantic_transformer.py](pipeline/semantic_transformer.py) — must run **after** `AssetProcessor` because it relies on `img.remote_url` being populated. Constructor takes `vault_index`, `cache`, `wp_site_url` for wikilink resolution.
   - **One unified regex** (`PROTECTED_OR_REWRITE`, `re.IGNORECASE`) matches one of five named groups in a single pass: `fenced` / `inline` (preserved verbatim), `wiki_img` / `md_path` (rewritten via the `local_path → remote_url` lookup built from `artifact.images`), or `wl_target` / `wl_alias` (wikilink). The dispatch callback decides per-match what to do. This means example markdown like `![[demo.png]]` or `[[Some Note]]` inside a code fence stays untouched — both image embeds and wikilinks share the code-block protection.
   - **Image rewriting**: for images with a `remote_url`, rewrites `![[img.png]]` → `![alt](remote_url)` and `![alt](path.png)` → `![alt](remote_url)`. For images **without** a `remote_url` (failed upload), the original syntax is preserved verbatim so the failure shows up in the rendered post. Image extension matching is case-insensitive (handles `.PNG`, `.JPG`, etc.).
   - **Wikilink resolution** ([[Note]] / [[Note|Display]]): the `(?<!\!)` lookbehind on the wikilink branch keeps failed `![[img]]` embeds from being eaten. Resolution path: [vault/vault_index.py](vault/vault_index.py) `resolve(target)` → `source_id` → `PublishCache.get(source_id)` → if entry has `link` use it; else fall back to `f"{wp_site_url}/{slug}/"`. If the target isn't in the vault, or the matching note has never been published, the wikilink **degrades to plain text** (display name only, no link). Anchors (`#Heading`, `#^block`) are stripped in v1. Folder-prefixed targets (`[[folder/Note]]`) are resolved by last path segment, mirroring Obsidian's behavior. Lookup is case-insensitive; duplicate filenames in different folders log a warning and the first one scanned wins.
5. **`WordPressPublisher.publish(artifact, existing_id=None)`** in [publishers/wp/wp_publisher.py](publishers/wp/wp_publisher.py) — implements `BasePublisher`. Sends `raw_content` as **raw Markdown** to `/wp-json/wp/v2/posts` (create) or `/wp-json/wp/v2/posts/{id}` (update) and lets the Jetpack Markdown module render it server-side. Sets `meta.wpcom_is_markdown = true` so per-post rendering is flagged even if the site-wide toggle is off. Like `AssetProcessor`, uses a single `requests.Session` with retry adapter for the entire batch run.
   - **Tags and categories**: `wp/v2/posts` requires integer term IDs, so the publisher calls `_resolve_term()` for each name. Resolved IDs are **cached on the publisher instance** by `(taxonomy, name)`, so a batch of 100 notes sharing 5 tags hits WP 10 times instead of 1000.
   - **Author**: when `artifact.author` is set (frontmatter `author:` field), `_resolve_author()` looks the user up via `GET /users?search=…`, matching against display name OR username slug (case-insensitive). The user ID is cached per publisher (and so is the negative result, so a missing author is logged once per batch, not per file). Requires the application-password user to have `list_users` capability — typical for editor+ roles. When `author` is None, the post is attributed to the authenticated user by default.
   - **Featured image**: when `artifact.cover_image_path` is set and the publisher was constructed with `vault_path`, the file is resolved (vault root → markdown sibling dir, same dual-path as `AssetProcessor`), uploaded as multipart to `POST /wp-json/wp/v2/media`, and the returned media `id` is set as the post's `featured_media`. Failures are logged and the publish proceeds without a featured image rather than aborting.
   - **SEO meta**: when constructed with `seo_plugin` ∈ `{yoast, rankmath, all}`, [publishers/wp/seo_meta.py](publishers/wp/seo_meta.py) maps `AISemantics` to plugin-specific meta keys (`_yoast_wpseo_title/_metadesc/_focuskw` and/or `rank_math_title/_description/_focus_keyword`) and merges them into the meta payload. Skipped when AI fallback produced empty semantics.
   - **Returns a `PublishResult`** carrying `status` (`CREATED` / `UPDATED` / `NOT_FOUND` / `FAILED`), `remote_id` (str), `url` (the WP `link` from the response), and `error` (set only on FAILED). The runner branches on `result.status`: `NOT_FOUND` → drop cache and retry with `existing_id=None`; `FAILED` → log and return; otherwise upsert the cache.

**Stage reuse across files** — [main_pipeline.py](main_pipeline.py) builds every stage exactly once via `_build_stages()` and passes the `PipelineStages` bundle into each `_run_one()` call. This is what makes the `Session` connection pool, the `_term_cache`, and the `_author_cache` actually pay off in batch mode: rebuilding the publisher per file (the original implementation) would reset all three on every file. Stateless stages (`ObsidianParser`, `AIEnrichmentProcessor`, `SemanticTransformer`) are reused too for symmetry — there's no perf benefit, but it keeps `_run_one()` straightforward. `PipelineStages` is a context manager: `run_single` / `run_batch` use `with _build_stages(...) as stages:` and `__exit__` closes the underlying `requests.Session` adapter pools cleanly.

## Adding a second publisher

The publish stage is the one explicitly behind an ABC (`BasePublisher`) precisely so a Ghost / Hashnode / static-site adapter can drop in without touching the pipeline. The path:

1. **Implement the adapter** under `publishers/<name>/<name>_publisher.py`. Subclass `BasePublisher` and implement `publish(self, artifact, existing_id=None) -> PublishResult`. Use `from utils.http import build_session` for retry semantics so the new publisher gets the same connection pooling and POST-not-status-retried policy for free.
2. **Return a `PublishResult`**. The runner branches strictly on `result.status`: `CREATED` / `UPDATED` write the cache; `NOT_FOUND` drops the cache entry and retries `existing_id=None`; `FAILED` reports `result.error` and moves on. `remote_id` must be a `str` regardless of the platform's native ID type — the cache schema (v2) stores it as a string for cross-publisher portability, and `SemanticTransformer` reads `result.url` (stored under `link`) for wikilink resolution.
3. **Construct it in `_build_stages`**. Right now this is hard-coded to `WordPressPublisher`. Splitting on a `--publisher wp|ghost|…` CLI flag (or an env var) is the obvious extension point and would live entirely inside [main_pipeline.py](main_pipeline.py); no other module needs to know which adapter is active.
4. **What to watch for**: `SemanticTransformer.wp_site_url` is named after the only current consumer but is publisher-agnostic in spirit (it's the fallback prefix for slug-based URL construction when the cache has no `link` yet). For a non-WP target, the constructor arg should be renamed or generalized — minor refactor, not a blocker. The cache's `link` field is platform-agnostic since v2 (which the runner writes from `result.url`).

Note that AI enrichment runs before the syntactic rewrite, so Claude sees the original Obsidian-flavored Markdown (wikilinks intact, `![[…]]` embeds intact). Reordering 3 and 4 would change what the LLM sees — only do it deliberately.

## Conventions worth knowing

- **Errors in network-touching stages are swallowed.** `AssetProcessor`, `AIEnrichmentProcessor`, and `WordPressPublisher` each catch their own exceptions and log them at `WARNING`/`ERROR`; they never raise. The pipeline is best-effort. The only stage that *can* break the pipeline is `ObsidianParser.parse_file` (raises `FileNotFoundError` for a missing source), which is then caught by `_run_one`'s outer `try/except` and surfaced through the `(PipelineOutcome.FAILED, error)` tuple.
- **Logging, not `print`.** Every module uses `logging.getLogger(__name__)`; `setup_logging()` in [main_pipeline.py](main_pipeline.py) installs a single root handler whose level is governed by `-v` / `-q`. The only places that still call `print()` are the pre-logging config-error path, the final batch summary (which must survive `--quiet`), and CLI usage errors.
- **Failed image uploads are tracked**, not silently ignored. Check `artifact.platform_meta["failed_uploads"]` after `AssetProcessor` runs; in the published HTML those embeds will appear as literal Obsidian syntax (`![[foo.png]]`) since `SemanticTransformer` leaves them alone. Cover image upload failures (vault-path missing, file not found, HTTP error) **append to the same list** so a batch caller has one place to look for "what failed to upload."
- **Retry policy**: both `AssetProcessor` and `WordPressPublisher` use a `urllib3.Retry` configured with `allowed_methods=("GET", "HEAD", "OPTIONS", "PUT", "DELETE")` — note **POST is intentionally absent**. POST is retried only on connection-level failures (DNS, TCP, request never sent), not on 5xx status codes, because PicGo's `POST /upload`, WP's `POST /posts`, and `POST /media` are non-idempotent: a 5xx-after-write retry would create a duplicate post / duplicate media attachment.
- **Idempotency via [cache/publish_cache.py](cache/publish_cache.py)**: `_run_one()` MD5s the source file *before* parsing, looks up `.publish_cache.json` (gitignored, project-root, JSON, atomic-write), and branches three ways: (a) cache hit + same MD5 + same status → skip the entire pipeline (AI is **not** called); (b) cache hit + different MD5 or status → update the existing post; (c) cache miss → create. On 404 from the update path the publisher returns `PublishResult(status=NOT_FOUND)`; the runner drops the cache entry and retries as create. `--force` ignores MD5/status equality but **keeps** `existing_id` so we update in place rather than creating an orphan duplicate. Cache entries store the publisher's `link`, which `SemanticTransformer` reads for wikilink resolution. Cache key is `source_id` (the relative MD path); the value uses a generic `remote_id: str` field (cache schema **v2**) so non-WP publishers can share the same store. **v1 caches with `wp_post_id: int` are auto-migrated** on first load by `PublishCache._migrate_v1_to_v2()` and the migration is **flushed to disk immediately** in `__init__`, so a run that's all-SKIPPED still leaves the cache in v2 form rather than re-migrating every time. Cache write happens **after** successful publish — the (small) cost is that a write failure post-publish leaves a duplicate on the next run; the (larger) benefit is that we never advertise an unpublished post in the cache. Renaming a file leaves a cache orphan and produces a duplicate post — known gap, not yet patched.
- **Dry run** (`--dry-run`) runs every stage including AI but skips the publisher call **and the cache write**, so a dry run can never make the next real run think the post is up to date. The per-file "would create/update" line is emitted via `print()` (not `logger.info`) so it survives `--quiet` — silencing the dry-run output would defeat the whole point of the mode.
- Image path resolution in `AssetProcessor` (and the WP cover-image upload in `WordPressPublisher`) uses the same dual-path fallback: `vault_path / local_path`, then `(vault_path / artifact.source_id).parent / local_path`. Keep this behavior when modifying.
- **SEO meta requires server-side registration**: WP REST API silently rejects writes to meta keys that aren't registered with `show_in_rest=true`. Yoast and Rank Math don't register their keys for REST by default. `wp-mu-plugin/seo-meta-rest.php` is a one-time mu-plugin (drop into `wp-content/mu-plugins/`) that registers the six keys [publishers/wp/seo_meta.py](publishers/wp/seo_meta.py) writes. If `WP_SEO_PLUGIN` is set but the mu-plugin isn't installed, the pipeline runs without errors but the SEO fields don't actually appear on the WP post — there's no programmatic way to detect this from Python.
- **`WP_SEO_PLUGIN`** is read in [main_pipeline.py](main_pipeline.py) with default `"none"` and validated lazily in [publishers/wp/seo_meta.py](publishers/wp/seo_meta.py).
- **Batch-mode wikilink cold-start**: the first batch run publishes notes in some order; cross-references to notes not yet published in this run resolve to plain text (no link). After the run, all entries have cache `link` values, so the **second batch run** (which the cache will mostly skip — only republishing files whose source MD5 changed during the first run, which means ones with active cross-references too) populates the missing links. Adding `--force` on a second pass guarantees it. There's no special two-pass mode; it's an emergent property of the cache + wikilink resolver.
