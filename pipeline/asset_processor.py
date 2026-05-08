import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import requests

from pipeline.content_artifact import ContentArtifact, ImageResource
from utils.http import build_session

logger = logging.getLogger(__name__)


class AssetProcessor:
    """Uploads local images to image hosting service via PicGo Server.

    Reuses a single HTTP Session across uploads (connection pooling +
    automatic retries) and uploads images in parallel via a small thread
    pool — for notes with many embeds this is the difference between
    seconds and a minute.

    Cover image (artifact.cover_image_path) is intentionally NOT uploaded
    here: WP requires the featured image to live in its own media library,
    so WordPressPublisher handles cover uploads separately."""

    def __init__(
        self,
        picgo_url: str,
        vault_path: str,
        timeout: int = 30,
        max_workers: int = 4,
        session: Optional[requests.Session] = None,
    ):
        self.picgo_url = picgo_url
        self.vault_path = Path(vault_path)
        self.timeout = timeout
        self.max_workers = max_workers
        self.session = session or build_session()

    def process(self, artifact: ContentArtifact) -> ContentArtifact:
        failed = artifact.platform_meta.setdefault("failed_uploads", [])

        if not artifact.images:
            return artifact

        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            results = list(
                pool.map(lambda img: self._upload_one(img, artifact.source_id),
                         artifact.images)
            )

        for img, ok in zip(artifact.images, results):
            if not ok:
                failed.append(img.local_path)

        return artifact

    def _resolve_path(self, local_path: str, source_id: str) -> Optional[Path]:
        # First try vault root, then fall back to the markdown file's sibling
        # directory (Obsidian's default attachment location).
        abs_path = self.vault_path / local_path
        if abs_path.exists():
            return abs_path
        md_dir = (self.vault_path / source_id).parent
        sibling = md_dir / local_path
        if sibling.exists():
            return sibling
        return None

    def _upload_one(self, img: ImageResource, source_id: str) -> bool:
        abs_path = self._resolve_path(img.local_path, source_id)
        if abs_path is None:
            logger.warning("Asset not found, skipping: %s", img.local_path)
            return False

        logger.info("Uploading asset: %s", img.local_path)
        payload = {"list": [str(abs_path)]}
        try:
            res = self.session.post(
                self.picgo_url, json=payload, timeout=self.timeout
            ).json()
            if res.get("success") and res.get("result"):
                img.remote_url = res["result"][0]
                return True
            logger.error("PicGo upload failed for %s: %s", img.local_path, res)
            return False
        except Exception as e:
            logger.error("PicGo error for %s: %s", img.local_path, e)
            return False
