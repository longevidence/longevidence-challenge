"""One rebuild at a time, and nobody waits when there is an older copy."""
import threading
import unittest
from unittest.mock import patch

import pagecache


class PageCache(unittest.TestCase):
    def setUp(self):
        for name, value in (('TTL', 30), ('_entries', {}), ('_locks', {})):
            change = patch.object(pagecache, name, value)
            change.start()
            self.addCleanup(change.stop)

    def test_first_visitors_share_one_build(self):
        builds, gate, out = [], threading.Event(), []

        def build():
            builds.append(1)
            gate.wait(5)
            return 'page'
        threads = [threading.Thread(target=lambda: out.append(pagecache.get('k', build))) for _ in range(20)]
        for t in threads:
            t.start()
        gate.set()
        for t in threads:
            t.join(5)
        self.assertEqual((len(builds), out), (1, ['page'] * 20))

    def test_expired_copy_is_served_while_one_request_rebuilds(self):
        pagecache._entries['k'] = ('old', -1e9)
        nested = []

        def build():
            t = threading.Thread(target=lambda: nested.append(pagecache.get('k', self.fail)))
            t.start()
            t.join(5)
            return 'new'
        self.assertEqual(pagecache.get('k', build), 'new')
        self.assertEqual(nested, ['old'])

    def test_failed_build_is_not_kept_and_releases_the_lock(self):
        def broken():
            raise OSError
        with self.assertRaises(OSError):
            pagecache.get('k', broken)
        self.assertEqual(pagecache.get('k', lambda: 'page'), 'page')

    def test_off_until_the_service_starts(self):
        pagecache.TTL = 0
        self.assertEqual([pagecache.get('k', lambda n=n: n) for n in (1, 2)], [1, 2])


if __name__ == '__main__':
    unittest.main()
