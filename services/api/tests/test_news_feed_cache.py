import unittest
from unittest.mock import MagicMock, patch

from services.api.app import runtime, service_news


class NewsFeedCacheTests(unittest.TestCase):
    def setUp(self):
        service_news.clear_feed_cache()
        self.repository = MagicMock()
        self.repository.list.return_value = []
        patcher = patch.object(runtime, 'repository', self.repository, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(service_news.clear_feed_cache)

    def feed(self, query='Футбол', *, include_hidden=False, page=1):
        return service_news.list_news(
            request=MagicMock(), query=query, ai_only=True, guide_only=False,
            include_hidden=include_hidden, limit=5, page=page,
        )

    def test_repeated_public_feed_is_served_from_cache(self):
        first = self.feed()
        self.assertIs(self.feed(), first)
        self.assertEqual(self.repository.list.call_count, 1)

    def test_different_parameters_are_cached_separately(self):
        self.feed('Футбол')
        self.feed('Хоккей')
        self.feed('Футбол', page=2)
        self.assertEqual(self.repository.list.call_count, 3)

    def test_expired_entry_is_reloaded(self):
        self.feed()
        with patch.object(service_news, 'monotonic', return_value=10**9):
            self.feed()
        self.assertEqual(self.repository.list.call_count, 2)

    @patch.object(service_news, '_require_admin_api_token')
    def test_hidden_feeds_bypass_cache(self, _auth):
        self.feed(include_hidden=True)
        self.feed(include_hidden=True)
        self.feed()
        self.assertEqual(self.repository.list.call_count, 3)

    @patch.object(service_news, '_require_admin_api_token')
    def test_hiding_news_clears_cache(self, _auth):
        self.feed()
        self.repository.set_news_visibility.return_value = None
        with self.assertRaises(service_news.HTTPException):
            service_news.hide_news_item('news-1', MagicMock())
        self.feed()
        self.assertEqual(self.repository.list.call_count, 2)

    def test_cache_is_bounded(self):
        with patch.object(service_news, 'FEED_CACHE_MAX_ENTRIES', 3):
            for query in ['a', 'b', 'c', 'd']:
                self.feed(query)
            self.assertEqual(len(service_news._feed_cache), 3)
            self.feed('a')
        self.assertEqual(self.repository.list.call_count, 5)


if __name__ == '__main__':
    unittest.main()
