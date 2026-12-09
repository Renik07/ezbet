from __future__ import annotations

import threading
from collections import OrderedDict
from time import monotonic
from typing import Optional
from fastapi import (
    HTTPException,
    Query,
    Request,
)
from .auth import require_admin_api_token as _require_admin_api_token
from .models import (
    ArticleResponse,
    NewsListResponse,
    NewsItemResponse,
)
from . import runtime

# Public feeds are read far more often than they change: every article page asks
# for the same few "related news" lists, and crawlers repeat tag searches. Each
# miss costs a full pass over news_items, so public answers are kept briefly.
# New publications show up within the TTL; hide/unhide clears it at once.
FEED_CACHE_TTL_SECONDS = 600.0
FEED_CACHE_MAX_ENTRIES = 1000
_feed_cache: OrderedDict[tuple, tuple[float, NewsListResponse]] = OrderedDict()
_feed_cache_lock = threading.Lock()


def _cached_feed(key: tuple) -> NewsListResponse | None:
    with _feed_cache_lock:
        entry = _feed_cache.get(key)
        if entry is None:
            return None
        if entry[0] <= monotonic():
            del _feed_cache[key]
            return None
        _feed_cache.move_to_end(key)
        return entry[1]


def _store_feed(key: tuple, response: NewsListResponse) -> None:
    with _feed_cache_lock:
        _feed_cache[key] = (monotonic() + FEED_CACHE_TTL_SECONDS, response)
        _feed_cache.move_to_end(key)
        while len(_feed_cache) > FEED_CACHE_MAX_ENTRIES:
            _feed_cache.popitem(last=False)


def clear_feed_cache() -> None:
    with _feed_cache_lock:
        _feed_cache.clear()


def list_news(
    request: Request,
    query: Optional[str] = Query(default=None),
    ai_only: bool = Query(default=False, alias="aiOnly"),
    guide_only: bool = Query(default=False, alias="guideOnly"),
    include_hidden: bool = Query(default=False, alias="includeHidden"),
    limit: Optional[int] = Query(default=None, ge=1, le=100),
    page: Optional[int] = Query(default=None, ge=1),
) -> NewsListResponse:
    if include_hidden:
        _require_admin_api_token(request)

    key = (query, ai_only, guide_only, limit, page)
    if not include_hidden:
        cached = _cached_feed(key)
        if cached is not None:
            return cached

    page_meta: dict = {}
    items = runtime.repository.list(
        query, ai_only=ai_only, guide_only=guide_only,
        include_hidden=include_hidden, limit=limit, page=page, page_meta=page_meta,
    )
    response = NewsListResponse(items=items, **page_meta)
    if not include_hidden:
        _store_feed(key, response)
    return response


def get_article(slug: str) -> ArticleResponse:
    article = runtime.repository.get_article_by_slug(slug)
    if article is None:
        raise HTTPException(status_code=404, detail="Article not found")
    return ArticleResponse(item=article)


def reflow_article_publication_times(
    request: Request,
    limit: int = Query(default=500, ge=1, le=5000),
) -> dict[str, int]:
    _require_admin_api_token(request)
    return {"updated": runtime.repository.reflow_public_published_at_for_articles(limit=limit)}


def hide_news_item(news_item_id: str, request: Request) -> NewsItemResponse:
    _require_admin_api_token(request)
    item = runtime.repository.set_news_visibility(news_item_id, "hidden")
    clear_feed_cache()
    if item is None:
        raise HTTPException(status_code=404, detail="News item not found")
    return NewsItemResponse(item=item)


def unhide_news_item(news_item_id: str, request: Request) -> NewsItemResponse:
    _require_admin_api_token(request)
    item = runtime.repository.set_news_visibility(news_item_id, "public")
    clear_feed_cache()
    if item is None:
        raise HTTPException(status_code=404, detail="News item not found")
    return NewsItemResponse(item=item)

