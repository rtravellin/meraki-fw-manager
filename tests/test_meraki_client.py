import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import meraki_client


class MerakiHostTests(unittest.TestCase):
    def test_meraki_hosts_allowed(self):
        for h in ("meraki.com", "api.meraki.com", "n123.meraki.com",
                  "api.meraki.com:443", "user@api.meraki.com"):
            self.assertTrue(meraki_client._meraki_host(h), h)

    def test_foreign_hosts_rejected(self):
        for h in ("evil.com", "meraki.com.evil.com", "notmeraki.com",
                  "api.meraki.com.attacker.net", ""):
            self.assertFalse(meraki_client._meraki_host(h), h)


class FakeClient(meraki_client.MerakiClient):
    def __init__(self, pages):
        super().__init__(api_key="test")
        self._pages = list(pages)
        self.calls = []

    def get(self, path):
        self.calls.append(path)
        return self._pages.pop(0)


class PaginationTests(unittest.TestCase):
    def test_follows_pages_and_cursor(self):
        c = FakeClient([[{"id": "1"}, {"id": "2"}], [{"id": "3"}]])
        out = c.get_paginated("/x", per_page=2)
        self.assertEqual([i["id"] for i in out], ["1", "2", "3"])
        self.assertEqual(c.calls[0], "/x?perPage=2")
        self.assertIn("startingAfter=2", c.calls[1])

    def test_serial_cursor(self):
        c = FakeClient([[{"serial": "S1"}, {"serial": "S2"}], []])
        out = c.get_paginated("/devices", per_page=2)
        self.assertEqual(len(out), 2)
        self.assertIn("startingAfter=S2", c.calls[1])

    def test_non_list_returned_as_is(self):
        c = FakeClient([{"errors": ["nope"]}])
        self.assertEqual(c.get_paginated("/x"), {"errors": ["nope"]})

    def test_query_separator(self):
        c = FakeClient([[{"id": "a"}]])
        c.get_paginated("/x?timespan=1", per_page=3)
        self.assertEqual(c.calls[0], "/x?timespan=1&perPage=3")

    def test_stops_on_short_first_page(self):
        c = FakeClient([[{"id": "1"}]])
        out = c.get_paginated("/x", per_page=100)
        self.assertEqual(len(out), 1)
        self.assertEqual(len(c.calls), 1)


if __name__ == "__main__":
    unittest.main()
