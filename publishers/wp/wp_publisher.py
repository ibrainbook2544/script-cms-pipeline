import base64
import logging
import mimetypes
from pathlib import Path
from typing import Dict, Optional, Tuple

import requests

from publishers.base_publisher import BasePublisher, PublishResult, PublishStatus
from pipeline.content_artifact import ContentArtifact
from publishers.wp.seo_meta import build_seo_meta
from utils.http import build_session

logger = logging.getLogger(__name__)


class WordPressPublisher(BasePublisher):
    """WordPress REST adapter.

    Sends raw Markdown as `content` and relies on the Jetpack Markdown module
    (Settings -> Writing -> "Use Markdown for posts and pages") to render it
    server-side. Also passes `wpcom_is_markdown=true` in `meta` so individual
    posts are flagged as Markdown even if the site-wide toggle is off.

    Performance:
      - Reuses a single requests.Session (connection pooling + automatic
        backoff retry on 5xx) across all calls in a batch run.
      - Caches resolved term IDs by (taxonomy, name) so a batch of 100 notes
        sharing 5 tags hits the WP API 10 times instead of 1000.

    Featured image (artifact.cover_image_path):
      - Uploaded to WP's own media library (POST /wp-json/wp/v2/media), since
        WP's `featured_media` field requires an integer attachment ID — an
        external PicGo URL won't work.
      - Resolved against vault_path (constructor arg) using the same dual-path
        fallback as AssetProcessor (vault root → markdown sibling dir)."""

    def __init__(
        self,
        site_url: str,
        username: str,
        app_password: str,
        timeout: int = 30,
        seo_plugin: str = "none",
        vault_path: Optional[str] = None,
    ):
        self.base_url = site_url.rstrip("/") + "/wp-json/wp/v2"
        self.timeout = timeout
        self.seo_plugin = seo_plugin
        self.vault_path = Path(vault_path) if vault_path else None
        auth_str = f"{username}:{app_password}"
        self._auth_header = f"Basic {base64.b64encode(auth_str.encode()).decode()}"
        self.headers = {
            "Authorization": self._auth_header,
            "Content-Type": "application/json",
        }
        self.session = build_session()
        # Term ID cache shared across all publishes by this instance.
        self._term_cache: Dict[Tuple[str, str], int] = {}
        # Author display-name -> WP user ID. None caches negative results
        # so we don't re-query for an author that doesn't exist on the site.
        self._author_cache: Dict[str, Optional[int]] = {}

    def publish(
        self,
        artifact: ContentArtifact,
        existing_id: Optional[str] = None,
    ) -> PublishResult:
        verb = "Updating" if existing_id else "Publishing"
        logger.info("%s on WordPress: %s", verb, artifact.title)

        category_ids = self._resolve_terms("categories", artifact.categories)
        tag_ids = self._resolve_terms("tags", artifact.tags)
        featured_media_id = self._maybe_upload_cover(artifact)
        author_id = self._resolve_author(artifact.author) if artifact.author else None

        meta = {"wpcom_is_markdown": True}
        meta.update(build_seo_meta(artifact, self.seo_plugin))

        data = {
            "title": artifact.title,
            "slug": artifact.slug,
            "content": artifact.raw_content,
            "status": artifact.status,
            "excerpt": artifact.semantics.summary if artifact.semantics else "",
            "categories": category_ids,
            "tags": tag_ids,
            "meta": meta,
        }
        if featured_media_id is not None:
            data["featured_media"] = featured_media_id
        if author_id is not None:
            data["author"] = author_id

        url = f"{self.base_url}/posts"
        if existing_id:
            url = f"{url}/{existing_id}"

        try:
            res = self.session.post(
                url, json=data, headers=self.headers, timeout=self.timeout
            )
            if res.status_code in (200, 201):
                body = res.json()
                return PublishResult(
                    status=PublishStatus.UPDATED if existing_id else PublishStatus.CREATED,
                    remote_id=str(body.get("id")) if body.get("id") is not None else None,
                    url=body.get("link"),
                )
            if existing_id and res.status_code == 404:
                logger.warning("Cached post %s not found on WP (404), will recreate", existing_id)
                return PublishResult(status=PublishStatus.NOT_FOUND)
            return PublishResult(
                status=PublishStatus.FAILED,
                error=f"HTTP {res.status_code}: {res.text}",
            )
        except requests.RequestException as e:
            return PublishResult(status=PublishStatus.FAILED, error=f"Network error: {e}")

    def _maybe_upload_cover(self, artifact: ContentArtifact) -> Optional[int]:
        """Upload cover_image_path to WP media library and return its ID.
        Returns None when no cover is set, vault_path is unknown, the file
        is missing, or the upload fails — the publish proceeds without a
        featured image rather than aborting.

        On any failure path the cover path is appended to
        artifact.platform_meta["failed_uploads"], matching AssetProcessor's
        contract so batch summaries / post-run inspection see cover problems
        the same way they see body-image problems."""
        cover = artifact.cover_image_path
        if not cover:
            return None

        failed = artifact.platform_meta.setdefault("failed_uploads", [])

        if self.vault_path is None:
            logger.warning(
                "Cover image %r set but vault_path not configured on publisher; skipping",
                cover,
            )
            failed.append(cover)
            return None

        candidates = [
            self.vault_path / cover,
            (self.vault_path / artifact.source_id).parent / cover,
        ]
        local = next((p for p in candidates if p.exists()), None)
        if local is None:
            logger.warning("Cover image not found on disk: %s", cover)
            failed.append(cover)
            return None

        mime, _ = mimetypes.guess_type(local.name)
        mime = mime or "application/octet-stream"
        try:
            with open(local, "rb") as f:
                # Multipart upload — let requests build the body; we strip the
                # JSON Content-Type from headers so it sets multipart correctly.
                upload_headers = {"Authorization": self._auth_header}
                res = self.session.post(
                    f"{self.base_url}/media",
                    headers=upload_headers,
                    files={"file": (local.name, f, mime)},
                    timeout=self.timeout,
                )
            if res.status_code in (200, 201):
                media_id = res.json().get("id")
                if isinstance(media_id, int):
                    logger.info("Uploaded cover %s as media #%d", local.name, media_id)
                    return media_id
            logger.error("Cover upload failed: HTTP %s %s", res.status_code, res.text[:200])
        except requests.RequestException as e:
            logger.error("Cover upload network error: %s", e)
        failed.append(cover)
        return None

    def _resolve_author(self, name: str) -> Optional[int]:
        """Look up a WP user ID by display name or username slug. Cached
        per publisher instance so a batch of N notes by the same author hits
        /users once. Negative lookups are cached too — we don't want to
        retry a missing author on every file.

        WP's `/users` endpoint requires the authenticated user to have at
        least `list_users` (typical for editor+ roles) — application-password
        users created from a low-privilege account will get 401 here.
        That's logged once per missing author and the post falls back to
        WP's default authorship.

        WP's `/users?search=` is fuzzy: it matches against name, slug, email,
        and nickname, so multiple users can come back. We collect every exact
        match (by display name OR slug, case-insensitive on slug) and pick
        the first; if there's more than one, we emit a warning naming the
        winner so the operator can spot mis-attributions."""
        if name in self._author_cache:
            return self._author_cache[name]

        url = f"{self.base_url}/users"
        try:
            res = self.session.get(
                url,
                headers=self.headers,
                params={"search": name, "per_page": 100},
                timeout=self.timeout,
            )
            if res.status_code == 200:
                lower = name.lower()
                matches = [
                    user for user in res.json()
                    if user.get("name") == name
                    or (user.get("slug") or "").lower() == lower
                ]
                if matches:
                    if len(matches) > 1:
                        ids = [(u.get("id"), u.get("slug")) for u in matches]
                        logger.warning(
                            "Author '%s' matched %d WP users %s; using id=%s (slug=%s). "
                            "Set frontmatter to the unique slug to disambiguate.",
                            name, len(matches), ids,
                            matches[0].get("id"), matches[0].get("slug"),
                        )
                    uid = matches[0]["id"]
                    self._author_cache[name] = uid
                    return uid
            else:
                logger.warning(
                    "Author lookup HTTP %s for '%s': %s",
                    res.status_code, name, res.text[:200],
                )
        except requests.RequestException as e:
            logger.error("Author resolution error for '%s': %s", name, e)

        logger.warning("Author '%s' not found on WP; using default authorship", name)
        self._author_cache[name] = None
        return None

    def _resolve_terms(self, taxonomy: str, names: list[str]) -> list[int]:
        ids = []
        for name in names:
            term_id = self._resolve_term(taxonomy, name)
            if term_id is not None:
                ids.append(term_id)
        return ids

    def _resolve_term(self, taxonomy: str, name: str) -> Optional[int]:
        # WP REST taxonomy fields require integer IDs, not names. Cache the
        # lookup so a batch of 100 notes sharing the same tag hits WP once,
        # not 100 times.
        cache_key = (taxonomy, name)
        if cache_key in self._term_cache:
            return self._term_cache[cache_key]

        url = f"{self.base_url}/{taxonomy}"
        try:
            res = self.session.get(
                url,
                headers=self.headers,
                params={"search": name, "per_page": 100},
                timeout=self.timeout,
            )
            if res.status_code == 200:
                for term in res.json():
                    if term.get("name") == name:
                        self._term_cache[cache_key] = term["id"]
                        return term["id"]

            create = self.session.post(
                url,
                headers=self.headers,
                json={"name": name},
                timeout=self.timeout,
            )
            if create.status_code in (200, 201):
                term_id = create.json().get("id")
                if term_id is not None:
                    self._term_cache[cache_key] = term_id
                    return term_id
            logger.error(
                "Failed to create %s '%s': %s %s",
                taxonomy[:-1], name, create.status_code, create.text[:200],
            )
        except requests.RequestException as e:
            logger.error("Term resolution error for '%s': %s", name, e)
        return None
