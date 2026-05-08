"""Shared HTTP-session factory.

Both AssetProcessor (PicGo uploads) and WordPressPublisher (WP REST API)
hold a `requests.Session` for connection pooling and bounded retry. They
share the exact same retry policy, so the factory lives here instead of
being duplicated in each module."""

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


def build_session(retries: int = 3) -> requests.Session:
    """Session with connection pooling and bounded retry.

    `allowed_methods` deliberately omits `POST`. That parameter governs
    retries triggered by 5xx status codes in `status_forcelist` — and the
    POST endpoints we call (PicGo `POST /upload`, WP `POST /posts`,
    `POST /media`) are non-idempotent: a 5xx-after-write retry would
    duplicate the post / media attachment / uploaded image.

    Connection-level retries (DNS / TCP / pre-send failures) still apply
    to POST via `total`/`connect`/`read` because the request never reached
    the server, so retrying is safe in those cases."""
    session = requests.Session()
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=0.5,
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=("GET", "HEAD", "OPTIONS", "PUT", "DELETE"),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session
