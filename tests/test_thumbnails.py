"""Verify thumbnail metadata without downloading images or signing in."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from amazon_splitter.__main__ import SplitterHandler
from amazon_splitter.amazon import _discovered_order, _order_items
from amazon_splitter.app import Splitter
from amazon_splitter.discovery import Discovery


ORDER = "111-1234567-1234567"
ASIN = "B000000001"
THUMBNAIL = "https://m.media-amazon.com/images/I/sample.jpg"
ALTERNATE = "https://images-na.ssl-images-amazon.com/images/I/alternate.jpg"
UNSAFE = "https://m.media-amazon.com.example.org/images/I/sample.jpg"


class ThumbnailTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.bridge = Mock()
        self.bridge.status.return_value = {"available": True, "connected": True, "account_key": "sample"}
        self.app = Splitter(self.directory, self.bridge)

    def upload(self, *rows):
        content = "order id,order date,description,quantity,price,asin\n" + "".join(
            f"{ORDER},2026-01-04,{title},1,10.00,{asin}\n" for title, asin in rows
        )
        return self.app.upload({"name": "Orders.csv", "csv": content})["batch"]["items"]

    def discover(self, *items):
        day = date(2026, 1, 4)
        order = _discovered_order(
            SimpleNamespace(order_number=ORDER, order_placed_date=day, items=items),
            day, day, "sample",
        )

        def checkpoint_history(_start, _end, _cursor, checkpoint):
            checkpoint({"orders": [order], "cursor": None, "complete": True})

        self.bridge.start_discovery.side_effect = checkpoint_history
        discovery = Discovery(self.app)
        discovery.start({"start_date": day.isoformat(), "end_date": day.isoformat()})
        return discovery.commit({})["batch"]["items"]

    def fetch(self, rows, *, total=1000, refresh=False):
        self.app.fetch(refresh=refresh)
        order_ids, checkpoint = self.bridge.start_fetch.call_args.args
        self.assertEqual(order_ids, [ORDER])
        checkpoint(ORDER, {
            "status": "ok", "total_cents": total, "fetched_at": "2026-01-08T00:00:00+00:00",
            "items": rows,
        })

    def test_connector_emits_only_clean_https_thumbnail_urls(self):
        source_urls = [
            f"{THUMBNAIL}?source=sample#image", UNSAFE,
            THUMBNAIL.replace("https:", "http:"), "data:image/png;base64,sample", None,
        ]
        source = SimpleNamespace(items=[SimpleNamespace(image_link=url, quantity=1) for url in source_urls])
        self.assertEqual([item.get("image_url") for item in _order_items(source)], [THUMBNAIL] + [None] * 4)

    def test_saved_thumbnails_match_products_and_omit_ambiguous_or_unsafe_links(self):
        imported = self.upload(
            ("Notebook", ASIN), ("Notebook duplicate", ASIN), ("Sample cards", ""),
            ("Conflicting product", "B000000002"), ("Unsafe product", "B000000003"),
            ("Same title", "B000000004"),
        )
        self.assertTrue(all(not item.get("image_url") for item in imported))
        self.fetch([
            {"title": "Renamed notebook", "asin": ASIN.lower(), "image_url": THUMBNAIL},
            {"title": "Sample cards", "image_url": ALTERNATE},
            {"title": "Conflicting product", "asin": "B000000002", "image_url": THUMBNAIL},
            {"title": "Conflicting product", "asin": "B000000002", "image_url": ALTERNATE},
            {"title": "Unsafe product", "asin": "B000000003", "image_url": UNSAFE},
            {"title": "Same title", "asin": "B000000005", "image_url": THUMBNAIL},
        ], total=6000)

        reopened = Splitter(self.directory, self.bridge)
        self.assertEqual(
            [item.get("image_url") for item in reopened.state()["batch"]["items"]],
            [THUMBNAIL, THUMBNAIL, ALTERNATE, None, None, None],
        )
        self.assertEqual(self.bridge.start_fetch.call_count, 1)
        self.assertNotIn(THUMBNAIL.encode(), reopened.export("items", {}))

    def test_direct_import_shows_thumbnails_for_identified_items_without_quantity(self):
        items = self.discover(
            SimpleNamespace(title="Notebook", asin=ASIN, image_link=THUMBNAIL),
            SimpleNamespace(title="Sample cards", image_link=ALTERNATE),
            SimpleNamespace(title="Item details needed", image_link=THUMBNAIL),
        )
        self.assertTrue(all(item["placeholder"] for item in items))
        expected = [THUMBNAIL, ALTERNATE, None]
        self.assertEqual([item.get("image_url") for item in items], expected)
        reopened = Splitter(self.directory, self.bridge)
        self.assertEqual([item.get("image_url") for item in reopened.state()["batch"]["items"]], expected)
        self.bridge.start_fetch.assert_not_called()

    def test_direct_history_thumbnail_survives_detail_checkpoints_without_an_image(self):
        self.discover(SimpleNamespace(title="Notebook", asin=ASIN, image_link=THUMBNAIL))
        self.app.fetch()
        order_ids, checkpoint = self.bridge.start_fetch.call_args.args
        self.assertEqual(order_ids, [ORDER])
        evidence = {
            "fetched_at": "2026-01-08T00:00:00+00:00",
            "total_cents": 1000,
            "items": [{"title": "Renamed notebook", "asin": ASIN, "quantity": 1,
                       "price_basis": "line", "price_cents": 1000}],
        }

        for status in ("partial", "ok"):
            with self.subTest(status=status):
                checkpoint(ORDER, {**evidence, "status": status})
                reopened = Splitter(self.directory, self.bridge)
                state = reopened.state()
                item, = state["batch"]["items"]
                self.assertFalse(item["placeholder"])
                self.assertEqual(item.get("image_url"), THUMBNAIL)
                self.assertEqual(state["batch"]["orders"][ORDER]["evidence"]["status"], status)
                self.assertEqual(state["calculation"]["orders"][ORDER]["gross_cents"], 1000)

    def test_finalized_batch_can_show_refreshed_image_with_original_total(self):
        item, = self.upload(("Notebook", ASIN))
        entry = {"title": "Notebook", "asin": ASIN, "quantity": 1, "price_basis": "line"}
        self.fetch([{**entry, "price_cents": 1000}])
        roster = self.app.action({"action": "set_people", "people": [{"name": "Alex"}]})["batch"]["people"]
        self.app.action({"action": "assign", "item_id": item["id"], "assignments": [{"person_id": roster[0]["id"]}]})
        self.app.action({"action": "finalize"})

        self.fetch([{**entry, "price_cents": 1200, "image_url": THUMBNAIL}], total=1200, refresh=True)
        state = self.app.state()
        self.assertTrue(state["batch"]["finalized"])
        self.assertEqual(state["batch"]["items"][0].get("image_url"), THUMBNAIL)
        self.assertEqual(state["calculation"]["orders"][ORDER]["gross_cents"], 1000)

    def test_content_security_policy_limits_image_hosts(self):
        handler = SplitterHandler.__new__(SplitterHandler)
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = Mock()
        handler.send_body(200, b"", "text/html")
        headers = dict(call.args for call in handler.send_header.call_args_list)
        directives = {directive.strip().split()[0]: directive.strip().split()[1:]
                      for directive in headers["Content-Security-Policy"].split(";") if directive.strip()}
        self.assertEqual(set(directives["img-src"]), {
            "'self'", "https://m.media-amazon.com", "https://images-na.ssl-images-amazon.com",
            "https://images.amazon.com", "https://ecx.images-amazon.com",
            "https://images-eu.ssl-images-amazon.com", "https://images-fe.ssl-images-amazon.com",
        })


if __name__ == "__main__":
    unittest.main()
