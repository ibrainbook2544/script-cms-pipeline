# AI CMS Pipeline

Publish Obsidian Markdown notes to WordPress automatically.

The pipeline parses a note, uploads embedded images to PicGo, enriches the post with AI-generated SEO metadata (via Claude), rewrites Obsidian-flavoured syntax (wikilinks, `![[embeds]]`) to standard Markdown, and posts the result to the WordPress REST API. WordPress renders the Markdown server-side via Jetpack.

## Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.11+ | |
| [PicGo](https://github.com/Molunerfinn/PicGo) | Must be running locally with the HTTP server enabled (`http://127.0.0.1:36677/upload` by default) |
| [Claude Code CLI](https://claude.ai/code) | `claude` must be installed and already authenticated — no API key needed in `.env` |
| WordPress + Jetpack | Jetpack's Markdown module must be active on the target site |

## Installation

```powershell
pip install -r requirements.txt
```

## Configuration

Copy `.env.example` to `.env` and fill in your values:

```ini
VAULT_PATH=/path/to/your/obsidian/vault
PICGO_URL=http://127.0.0.1:36677/upload   # default

WP_SITE_URL=https://yourblog.com
WP_USERNAME=admin
WP_APP_PASSWORD=xxxx xxxx xxxx xxxx       # WP application password, not login password

WP_SEO_PLUGIN=none                        # none | yoast | rankmath | all
```

The five keys above (`VAULT_PATH`, `PICGO_URL`, `WP_SITE_URL`, `WP_USERNAME`, `WP_APP_PASSWORD`) are required. The pipeline exits immediately with a clear message if any are missing or still set to their placeholder values.

### SEO plugin setup (optional)

If you set `WP_SEO_PLUGIN` to anything other than `none`, drop `wp-mu-plugin/seo-meta-rest.php` into your site's `wp-content/mu-plugins/` directory **once**. Without it the WordPress REST API silently discards the meta writes.

## Usage

### Single-file mode

```powershell
# Publish as draft (default)
python main_pipeline.py "posts/my-note.md"

# Publish immediately
python main_pipeline.py "posts/my-note.md" --status publish

# Force republish even if the source hasn't changed
python main_pipeline.py "posts/my-note.md" --force

# Preview all stages (including AI) without touching WordPress
python main_pipeline.py "posts/my-note.md" --dry-run
```

The path is resolved relative to `VAULT_PATH`.

### Batch mode

Omit the file argument and supply at least one filter:

```powershell
# All notes with frontmatter  publish: true
python main_pipeline.py --where publish=true

# Combine filters (AND logic) and publish immediately
python main_pipeline.py --where publish=true,status=ready --status publish

# All notes tagged "blog"
python main_pipeline.py --tag blog

# Mix where + tag, force-republish everything
python main_pipeline.py --where publish=true --tag blog --force

# Dry run across the whole batch
python main_pipeline.py --where publish=true --dry-run
```

Batch mode skips notes whose source MD5 is unchanged since the last publish (unless `--force`). Per-file errors are logged and counted; the batch never aborts mid-run.

### Other flags

| Flag | Default | Description |
|---|---|---|
| `--status` | `draft` | WordPress post status (`draft` or `publish`) |
| `--force` | off | Ignore idempotency cache; update in place |
| `--dry-run` | off | Run all stages including AI, skip WP write and cache |
| `--cache-path` | `.publish_cache.json` | Override cache file location (useful for multi-site setups) |
| `-v` | off | Enable DEBUG logging |
| `-q` | off | Suppress everything below WARNING |

## Obsidian frontmatter keys

The parser reads these from the note's YAML frontmatter:

| Key | Effect |
|---|---|
| `title` | Post title (falls back to filename) |
| `slug` | URL slug (falls back to slugified title) |
| `author` | WordPress display name or username to attribute the post to |
| `tags` | List of tag names |
| `categories` | List of category names (defaults to `Uncategorized`) |
| `cover` / `featured_image` / `banner` | Featured image path — uploaded to WP media library |
| `publish`, `status`, … | Arbitrary keys, queryable with `--where` in batch mode |

## How it works

Five stages, each operating on a shared `ContentArtifact`:

1. **Parse** — extract frontmatter, collect image paths, slugify title
2. **Upload** — POST each embedded image to PicGo; populate `remote_url` on success
3. **Enrich** — send content to Claude via `claude-agent-sdk`; receive `summary`, `seo_title`, `seo_keywords`
4. **Transform** — rewrite Obsidian syntax: `![[img.png]]` → `![alt](cdn-url)`, `[[Note]]` → `[Note](permalink)` (or plain text if not yet published)
5. **Publish** — POST raw Markdown to `/wp-json/wp/v2/posts`; resolve tags/categories/author to WP IDs; upload cover image; write SEO meta

Idempotency is maintained via `.publish_cache.json`. A second run over the same notes skips anything whose source MD5 hasn't changed.

## Wikilinks

`[[Note]]` and `[[Note|Display text]]` links resolve through two lookups:

1. **VaultIndex** — maps note titles to source file paths (case-insensitive)
2. **PublishCache** — maps source paths to their WordPress permalink

If the target note hasn't been published yet, the wikilink degrades to plain text. Run the batch twice (second run is mostly skipped by the cache) to populate cross-references.

## Development

```powershell
pip install -r requirements-dev.txt
pytest              # run all tests
pytest tests/test_semantic_transformer.py -v   # single module
```

The test suite covers the deterministic stages: `ObsidianParser`, `SemanticTransformer`, `PublishCache`, `VaultIndex`, `find_publishable`, and `build_seo_meta`. Network stages are validated via end-to-end smoke runs against a staging WordPress site.
