from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from pipeline.content_artifact import ContentArtifact


class PublishStatus(Enum):
    CREATED = "created"      # New post created on the remote.
    UPDATED = "updated"      # Existing post updated in place.
    NOT_FOUND = "not_found"  # existing_id was passed but the remote returned 404.
    FAILED = "failed"        # Network error, auth error, non-2xx response, etc.


@dataclass
class PublishResult:
    status: PublishStatus
    remote_id: Optional[str] = None  # Platform's ID (WP int as str, Ghost UUID, file path...).
    url: Optional[str] = None        # Public permalink for wikilink resolution and humans.
    error: Optional[str] = None      # Set only when status == FAILED.


class BasePublisher(ABC):
    """Contract every distribution adapter implements.

    publish() must return a PublishResult, never None or a sentinel. The runner
    (main_pipeline) branches on result.status:
      - CREATED / UPDATED -> write PublishCache entry from result.remote_id + result.url
      - NOT_FOUND         -> drop cache entry and retry with existing_id=None
      - FAILED            -> log result.error and stop"""

    @abstractmethod
    def publish(
        self,
        artifact: ContentArtifact,
        existing_id: Optional[str] = None,
    ) -> PublishResult:
        ...
