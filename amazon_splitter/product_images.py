"""Validate and match product images without a connected Amazon session."""

from collections import defaultdict
from urllib.parse import urlsplit, urlunsplit


IMAGE_HOSTS = (
    "m.media-amazon.com",
    "images-na.ssl-images-amazon.com",
    "images-eu.ssl-images-amazon.com",
    "images-fe.ssl-images-amazon.com",
    "images.amazon.com",
    "ecx.images-amazon.com",
)


def safe_image_url(value):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    host = url.netloc.lower()
    if url.scheme != "https" or host not in IMAGE_HOSTS or not url.path.strip("/"):
        return None
    return urlunsplit(("https", host, url.path, "", ""))


def _image_product_key(item):
    asin = (item.get("asin") or "").strip().upper()
    if asin:
        return "asin", asin
    title = " ".join((item.get("title") or "").casefold().split())
    return ("title", title) if title else None


def item_image_urls(items, orders):
    """Index product images by order and skip conflicting links for a product."""
    by_order = {}
    for order_id, order in orders.items():
        images = {}
        for evidence in (order.get("latest_evidence"), order.get("evidence")):
            candidates = defaultdict(set)
            for line in (evidence or {}).get("items") or []:
                key = _image_product_key(line)
                url = safe_image_url(line.get("image_url"))
                if key and url:
                    candidates[key].add(url)
            for key, urls in candidates.items():
                images.setdefault(key, next(iter(urls)) if len(urls) == 1 else None)
        if images:
            by_order[order_id] = images

    matched = {}
    for item in items:
        key = _image_product_key(item)
        if key is None or (item.get("placeholder") and key == ("title", "item details needed")):
            continue
        images = by_order.get(item["order_id"], {})
        url = images[key] if key in images else safe_image_url(item.get("image_url"))
        if url:
            matched[item["id"]] = url
    return matched


def retain_item_image_urls(items, orders):
    """Save matched image URLs before an order's current evidence is replaced."""
    order_items = [item for item in items if item["order_id"] in orders]
    images = item_image_urls(order_items, orders)
    for item in order_items:
        if item["id"] in images:
            item["image_url"] = images[item["id"]]
