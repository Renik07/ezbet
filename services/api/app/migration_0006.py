"""Index for the public feed order, so paged lists do not sort the whole table."""
STATEMENTS = (
    'CREATE INDEX IF NOT EXISTS news_items_published_idx ON news_items (published_at DESC, id DESC)',
)
