"""Exercise product links using synthetic CSV rows and Amazon order evidence."""

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from amazon_splitter.amazon import _discovered_order
from amazon_splitter.app import Splitter
from amazon_splitter.discovery import history_batch


ORDER = "111-1234567-1234567"
ASIN = "B000000001"
PRODUCT_URL = f"https://www.amazon.com/dp/{ASIN}"
ORDER_URL = f"https://www.amazon.com/your-orders/order-details?orderID={ORDER}"
DAY = "2026-01-04"


class ProductLinkTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.bridge = Mock()
        self.bridge.status.return_value = {"connected": False}
        self.app = Splitter(self.directory, self.bridge)

    def upload(self, *rows):
        content = "order id,order date,description,quantity,price,item url,asin\n" + "".join(
            f"{ORDER},{DAY},{title},1,10.00,{link},{asin}\n" for title, link, asin in rows
        )
        return self.app.upload({"name": "orders.csv", "csv": content})["batch"]["items"]

    def test_csv_import_keeps_product_links_separate_from_order_links(self):
        imported = self.upload(
            ("Notebook", f"https://www.amazon.com/Notebook/dp/{ASIN}?ref=export#details", ""),
            ("Unsupported host", f"https://www.amazon.com.example.org/dp/{ASIN}", ""),
            ("Order page only", ORDER_URL, ""),
        )
        self.assertEqual([item.get("product_url") for item in imported], [PRODUCT_URL, None, None])
        self.assertEqual([item["order_url"] for item in imported], [ORDER_URL] * 3)

        reopened = Splitter(self.directory, self.bridge).state()["batch"]["items"]
        self.assertEqual(reopened[0].get("product_url"), PRODUCT_URL)

    def test_older_saved_item_gets_product_link_from_asin(self):
        self.upload(("Notebook", "", ASIN.lower()))

        def remove_link(batch):
            batch["items"][0].pop("product_url", None)

        self.app.store.change(remove_link)
        reopened = Splitter(self.directory, self.bridge).state()["batch"]["items"][0]
        self.assertEqual(reopened.get("product_url"), PRODUCT_URL)
        self.bridge.start_fetch.assert_not_called()

    def test_amazon_history_import_uses_product_link_from_connector(self):
        item = SimpleNamespace(title="Notebook", quantity=1, link=f"/gp/product/{ASIN}?ref=history")
        order = SimpleNamespace(order_number=ORDER, order_placed_date=DAY, items=[item])
        selected_day = date.fromisoformat(DAY)
        discovered = _discovered_order(order, selected_day, selected_day, "sample-account")
        batch = history_batch({
            "id": "sample-preview",
            "account_key": "sample-account",
            "start_date": DAY,
            "end_date": DAY,
            "complete": True,
            "orders": {ORDER: discovered},
        })
        saved = self.app.create_batch(batch, {})["batch"]["items"][0]
        self.assertEqual(saved.get("product_url"), PRODUCT_URL)
        self.assertEqual(saved["order_url"], ORDER_URL)


if __name__ == "__main__":
    unittest.main()
