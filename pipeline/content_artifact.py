from pydantic import BaseModel, Field, HttpUrl
from typing import List, Dict, Optional, Any
from datetime import datetime
import uuid

class ImageResource(BaseModel):
    """Image resource mapping: local file to remote URL"""
    local_path: str
    remote_url: Optional[HttpUrl] = None
    alt_text: Optional[str] = None
    caption: Optional[str] = None

class AISemantics(BaseModel):
    """AI-generated semantic metadata"""
    summary: str
    key_points: List[str] = Field(default_factory=list)
    seo_title: str
    seo_keywords: List[str] = Field(default_factory=list)
    reading_time_minutes: int = 0
    suggested_chunks: List[str] = Field(default_factory=list)

class ContentArtifact(BaseModel):
    """Unified Content Contract for the pipeline"""
    artifact_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    source_id: str
    title: str
    slug: str
    raw_content: str
    images: List[ImageResource] = Field(default_factory=list)
    # Optional cover/featured image path (relative to vault), sourced from
    # frontmatter `cover` / `featured_image` / `banner`. WordPressPublisher
    # uploads it to WP's media library (not PicGo) and sets it as
    # `featured_media` on the post.
    cover_image_path: Optional[str] = None
    # Optional author name from frontmatter (`author:` key). When set,
    # WordPressPublisher resolves it to a WP user ID via /users?search=…
    # and assigns the post to that user. When None, WP attributes the post
    # to whichever user the application password belongs to.
    author: Optional[str] = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)
    status: str = "draft"
    categories: List[str] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)
    semantics: Optional[AISemantics] = None
    platform_meta: Dict[str, Any] = Field(default_factory=dict)