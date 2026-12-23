"""Optional connection for a user who signs in on Amazon's own page."""

from __future__ import annotations

from collections import defaultdict
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email.utils import parsedate_to_datetime
from importlib.util import find_spec
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import threading
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from .batch import amazon_product_url
from .product_images import IMAGE_HOSTS, item_image_urls, safe_image_url


_UNAVAILABLE = (
    "Amazon connection is optional. See the README to install it, then restart "
    "the app from the Amazon environment. You can still import and review orders."
)
_ORDER_ID = re.compile(r"(?:[A-Z0-9]{3}-\d{7}-\d{7}|\d{4}-\d{7,}|\d{19})\Z")
_RETRY_DELAYS = (3, 9)
_ORDER_START_INTERVAL = 0.7



class SignInNeeded(Exception):
    """The next request needs the user to interact with Amazon."""


class RetryLater(Exception):
    """A temporary response stopped the current request."""

    def __init__(self, delay=None):
        super().__init__()
        self.delay = delay


def _now():
    return datetime.now(timezone.utc)


def _retry_delay(value):
    if value:
        try:
            return max(0, int(value))
        except ValueError:
            try:
                date = parsedate_to_datetime(value)
                return max(0, (date - _now()).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return None


def _check_response(response, **_kwargs):
    # The library's generic HTTP exception does not retain the response headers.
    # Check the response before its parser can discard Retry-After.
    if response.status_code == 429:
        delay = _retry_delay(response.headers.get("Retry-After"))
        raise RetryLater(30 if delay is None else delay)
    if response.status_code in {500, 502, 503, 504}:
        raise RetryLater(_retry_delay(response.headers.get("Retry-After")))
    if response.status_code in {401, 403}:
        raise SignInNeeded()
    if urlsplit(response.url).path.startswith(("/ap/signin", "/errors/validateCaptcha")):
        raise SignInNeeded()
    return response


def _session(directory, *, request_runner=None, persist_cookies=True):
    from amazonorders.conf import AmazonOrdersConfig
    from amazonorders.session import AmazonSession
    from amazonorders.transactions import TransactionsPage

    class ConfirmedTransactionsPage(TransactionsPage):
        def _parse_transaction_list(self, transaction_list):
            # In this layout the library assigns completed_date from the displayed
            # date, including pending records. Preserve them for pagination.
            transactions = []
            for row in transaction_list:
                status = str((row.get("statusInfo") or {}).get("status", "")).casefold()
                for transaction in super()._parse_transaction_list([row]):
                    transaction.pending = status in {
                        "pending", "processing", "initiated", "declined", "canceled", "cancelled",
                    }
                    transactions.append(transaction)
            return transactions

    class LocalConfig(AmazonOrdersConfig):
        @classmethod
        def read_environment(cls):
            return {}

        @property
        def transactions_page_cls(self):
            return ConfirmedTransactionsPage

    class LocalSession(AmazonSession):
        def _pass_checkpoint(self, *args, **kwargs):
            raise SignInNeeded()

        def request(self, method, url, *args, **kwargs):
            send = super().request
            if request_runner is None:
                return send(method, url, *args, **kwargs)
            return request_runner(lambda: send(method, url, *args, **kwargs))

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = LocalConfig(
        config_path=str(directory / "config.yml"),
        data={
            "cookie_jar_path": str(directory / "cookies.json"),
            "domain": "amazon.com",
            "request_timeout": 20,
            "auth_forms_classes": [],
            "username": None,
            "password": None,
            "otp_secret_key": None,
        },
    )
    session = LocalSession(config=config, persist_cookies=persist_cookies)
    session.session.hooks["response"].append(_check_response)
    return session


def _cents(value):
    if value is None:
        return None
    try:
        return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    except (InvalidOperation, OverflowError, ValueError):
        return None


def _card_label(payment_method, last_digits):
    last_digits = str(last_digits or "")
    if not re.fullmatch(r"\d{4}", last_digits):
        return None
    method = (payment_method or "").strip()
    method = re.sub(r"\s*(?:ending in\s+|[*•·#]+\s*)?\d{4}\s*$", "", method, flags=re.I)
    if "gift card" in method.casefold():
        return None
    method = re.sub(r"\d(?:[\s-]*\d){3,}", "", method).strip(" -*•·#")
    return f"{method or 'Card'} •••• {last_digits}"


def _date(value):
    return value.isoformat() if hasattr(value, "isoformat") else None


def _order_items(order):
    shipments = getattr(order, "shipments", None) or []
    entries = [
        (item, getattr(shipment, "shipment_id", None))
        for shipment in shipments
        for item in getattr(shipment, "items", []) or []
    ]
    if not entries:
        entries = [(item, None) for item in getattr(order, "items", []) or []]
    return [
        {
            "asin": getattr(item, "asin", None),
            "title": getattr(item, "title", None),
            "quantity": getattr(item, "quantity", None),
            "price_cents": _cents(getattr(item, "price", None)),
            "price_basis": "line" if getattr(item, "quantity", None) == 1 else "unknown",
            "shipment_id": shipment,
            "image_url": safe_image_url(getattr(item, "image_link", None)),
            "product_url": amazon_product_url(getattr(item, "link", None), getattr(item, "asin", None)),
        }
        for item, shipment in entries
    ]


def _order_values(order):
    pricing = {
        key: _cents(getattr(order, key, None))
        for key in (
            "subtotal", "shipping_total", "free_shipping", "gift_wrap", "estimated_tax",
            "promotion_applied", "coupon_savings", "subscription_discount",
            "multibuy_discount", "amazon_discount", "gift_card", "reward_points",
            "grand_total", "total_before_tax", "refund_total",
        )
    }
    discounts = sum(
        min(0, pricing[field] or 0)
        for field in (
            "promotion_applied", "coupon_savings", "subscription_discount",
            "multibuy_discount", "amazon_discount",
        )
    )
    shipping = sum(pricing[name] or 0 for name in ("shipping_total", "free_shipping"))
    tax = pricing["estimated_tax"]
    total = pricing["grand_total"]
    subtotal = pricing["subtotal"]
    adjustments = shipping + discounts + (tax or 0) + (pricing["gift_wrap"] or 0)
    gift = abs(pricing["gift_card"] or 0)
    points = abs(pricing["reward_points"] or 0)
    if total is not None and (gift or points):
        # The displayed total can be before or after these funding credits.
        # Confirm the interpretation from the stated subtotal and components.
        if subtotal is not None and subtotal + adjustments == total + gift + points:
            total += gift + points
        elif subtotal is None or subtotal + adjustments != total:
            total = None
    return {
        "total_cents": total,
        "reported_total_cents": pricing["grand_total"],
        "subtotal_cents": subtotal,
        "adjustments_cents": adjustments if any(
            pricing[name] is not None for name in (
                "shipping_total", "free_shipping", "gift_wrap", "estimated_tax",
                "promotion_applied", "coupon_savings", "subscription_discount",
                "multibuy_discount", "amazon_discount",
            )
        ) else None,
        "tax_cents": tax,
        "shipping_cents": shipping if pricing["shipping_total"] is not None else None,
        "discount_cents": discounts if discounts else None,
        "gift_card_cents": gift or None,
        "refund_total_cents": abs(pricing["refund_total"]) if pricing["refund_total"] is not None else None,
    }


def _payment_data(order_id, order, transactions):
    labels = set()
    uncertain = set()
    card_amounts = defaultdict(int)
    evidence = []
    for transaction in transactions:
        if getattr(transaction, "pending", False):
            continue
        amount = _cents(getattr(transaction, "grand_total", None))
        if amount is None:
            continue
        order_ids = getattr(transaction, "order_numbers", None) or [
            getattr(transaction, "order_number", None)
        ]
        order_ids = list(dict.fromkeys(one for one in order_ids if one))
        if order_id not in order_ids:
            continue
        method = getattr(transaction, "payment_method", None)
        label = _card_label(method, getattr(transaction, "payment_method_last_4", None))
        refund = bool(getattr(transaction, "is_refund", amount > 0))
        day = _date(getattr(transaction, "completed_date", None))
        evidence.append({
            "amount_cents": abs(amount),
            "is_refund": refund,
            "completed_date": day,
            "payment_label": label or ("Amazon gift balance" if "gift card" in (method or "").casefold() else None),
            "order_ids": order_ids,
        })
        if label and not refund:
            labels.add(label)
            if order_ids == [order_id] and day:
                card_amounts[label] += abs(amount)
            else:
                uncertain.add(label)
    order_card = _card_label(
        getattr(order, "payment_method", None), getattr(order, "payment_method_last_4", None)
    )
    if order_card and not any(label.endswith(order_card[-4:]) for label in labels):
        labels.add(order_card)
    return {
        "cards": [
            {"label": label, "charge_cents": None if label in uncertain else card_amounts.get(label)}
            for label in sorted(labels)
        ],
        "transactions": evidence,
    }


def _auth_problem(exc):
    return isinstance(exc, SignInNeeded) or any(
        key in type(exc).__name__.casefold() for key in ("redirect", "signin", "challenge")
    )


def _network_problem(exc):
    if isinstance(exc, RetryLater):
        return True
    cause = exc.__cause__
    return any(
        key in type(cause).__name__.casefold() for key in ("timeout", "connection", "network")
    )


def _calendar_date(value):
    if isinstance(value, datetime):
        return value.astimezone().date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError("Choose valid start and end dates.")
    return date.fromisoformat(value)


def _discovered_order(order, start, end, account_key):
    order_id = getattr(order, "order_number", None)
    placed = _calendar_date(getattr(order, "order_placed_date", None))
    if not start <= placed <= end:
        return None
    if not isinstance(order_id, str) or not _ORDER_ID.fullmatch(order_id):
        raise ValueError("The order reference is missing.")
    return {
        "order_id": order_id,
        "date": placed.isoformat(),
        "canceled": bool(getattr(order, "cancelled", False)),
        "evidence": {
            "account_key": account_key,
            "items": _order_items(order),
            "reported_total_cents": _cents(getattr(order, "grand_total", None)),
            "source_item_count": getattr(order, "item_count", None),
            "fetched_at": _now().isoformat(timespec="seconds"),
            "status": "partial",
        },
    }


class AmazonBridge:
    """One user-driven login or fetch at a time. The caller stores the checkpoints."""

    def __init__(self, data_directory: Path):
        self._directory = Path(data_directory) / "amazon"
        self._retry_file = self._directory / "retry-until"
        self._account_file = self._directory / "connection-id"
        self._lock = threading.RLock()
        self._stop = threading.Event()
        available = all(find_spec(name) is not None for name in ("amazonorders", "playwright"))
        has_session = (self._directory / "cookies.json").is_file()
        account_key = self._existing_account_key() if available and has_session else None
        self._state = {
            "phase": ("ready" if account_key else "disconnected") if available else "unavailable",
            "available": available,
            "connected": bool(account_key),
            "busy": False,
            "operation": None,
            "account_key": account_key,
            "message": (
                "Amazon session saved. Fetch will check it."
                if account_key else "Sign in on Amazon to fetch order and payment details."
            ) if available else _UNAVAILABLE,
            "total": 0,
            "completed": 0,
            "failed": 0,
            "pending": 0,
            "retry_at": None,
        }
        self._retry_until = None
        try:
            retry_until = datetime.fromisoformat(self._retry_file.read_text().strip())
            if retry_until > _now():
                self._retry_until = retry_until
                self._state["retry_at"] = retry_until.isoformat()
        except (OSError, ValueError, TypeError):
            pass

    def status(self):
        with self._lock:
            current = self._state.copy()
            if self._retry_until and self._retry_until <= _now():
                current["retry_at"] = None
            return current

    def _update(self, **values):
        with self._lock:
            self._state.update(values)

    def _require_available(self):
        if not self._state["available"]:
            raise RuntimeError(_UNAVAILABLE)
        if self._state["busy"]:
            raise RuntimeError("An Amazon action is already running.")
        if self._retry_until and _now() < self._retry_until:
            raise RuntimeError("Amazon asked this app to wait. Try again after the shown retry time.")

    def _save_retry(self, delay):
        self._retry_until = _now() + timedelta(seconds=delay)
        temporary = self._retry_file.with_suffix(".tmp")
        temporary.write_text(self._retry_until.isoformat())
        temporary.replace(self._retry_file)

    def _clear_retry(self):
        self._retry_until = None
        self._retry_file.unlink(missing_ok=True)
        self._update(retry_at=None)

    def _existing_account_key(self):
        try:
            try:
                value = self._account_file.read_text().strip()
            except (FileNotFoundError, UnicodeError):
                value = ""
            return value if re.fullmatch(r"[a-f0-9]{32}", value) else self._rotate_account_key()
        except OSError:
            return None

    def _rotate_account_key(self):
        # The connector does not expose a verified stable account identifier.
        # Separate different sign-ins, even if they could be the same person.
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        account_key = uuid4().hex
        with NamedTemporaryFile(mode="w", dir=self._directory, delete=False) as output:
            temporary = Path(output.name)
            output.write(account_key)
        try:
            temporary.replace(self._account_file)
        finally:
            temporary.unlink(missing_ok=True)
        return account_key

    def start_login(self):
        with self._lock:
            self._require_available()
            try:
                account_key = self._rotate_account_key()
            except OSError as exc:
                raise RuntimeError("Could not save the local Amazon connection settings.") from exc
            self._update(
                busy=True, phase="signing_in", operation="login", account_key=account_key, connected=False,
                message="Finish signing in on Amazon's browser page, then return here.",
            )
            threading.Thread(target=self._login, daemon=True).start()
            return self.status()

    def _login(self):
        session = None
        try:
            from amazonauth.contrib.browser.playwright import PlaywrightBrowserLogin

            session = _session(self._directory)
            PlaywrightBrowserLogin(session).login()
            self._update(phase="ready", connected=True, message="Signed in. You can fetch order details.")
        except RetryLater as exc:
            self._save_retry(exc.delay if exc.delay is not None else 30)
            self._update(
                phase="paused", retry_at=self._retry_until.isoformat(),
                message="Amazon asked this app to wait before signing in again.",
            )
        except Exception:
            self._update(
                phase="disconnected", connected=False,
                message="Amazon sign-in did not finish. Try again, or continue with manual review.",
            )
        finally:
            if session is not None:
                session.session.close()
            self._update(busy=False)

    def start_fetch(self, order_ids, callback):
        order_ids = list(dict.fromkeys(order_ids))
        if any(not isinstance(order_id, str) or not _ORDER_ID.fullmatch(order_id) for order_id in order_ids):
            raise ValueError("Fetch requires valid Amazon order numbers.")
        with self._lock:
            self._require_available()
            if not self._state["connected"]:
                raise RuntimeError("Sign in to Amazon before fetching order details.")
            if not order_ids:
                return self.status()
            self._stop.clear()
            self._update(
                busy=True, phase="fetching", operation="fetch", total=len(order_ids), completed=0, failed=0,
                pending=len(order_ids), message="Opening the saved Amazon session.",
            )
            threading.Thread(target=self._fetch, args=(order_ids, callback), daemon=True).start()
            return self.status()

    def start_discovery(self, start_date, end_date, cursor, checkpoint):
        start = _calendar_date(start_date)
        end = _calendar_date(end_date)
        if start > end:
            raise ValueError("The start date must be on or before the end date.")
        with self._lock:
            self._require_available()
            if not self._state["connected"]:
                raise RuntimeError("Sign in to Amazon before finding orders.")
            account_key = self._state["account_key"]
            year, page = end.year, None
            if cursor is not None:
                if not isinstance(cursor, dict) or cursor.get("account_key") != account_key:
                    raise ValueError("This preview belongs to an earlier Amazon sign-in. Start a fresh search.")
                year = cursor.get("year")
                page = cursor.get("page")
                if type(year) is not int or not start.year <= year <= end.year or (
                    page is not None and not isinstance(page, dict)
                ):
                    raise ValueError("This preview has an invalid history position. Start a fresh search.")
            self._stop.clear()
            self._update(
                busy=True, phase="discovering", operation="discovery",
                total=0, completed=0, failed=0, pending=0,
                message="Opening the saved Amazon session.",
            )
            threading.Thread(
                target=self._discover,
                args=(start, end, year, page, account_key, checkpoint), daemon=True,
            ).start()
            return self.status()

    def pause(self):
        with self._lock:
            if self._state["phase"] in {"fetching", "discovering"}:
                self._stop.set()
                self._update(message="Pausing after active Amazon requests finish.")
            return self.status()

    def _call(self, action):
        for attempt in range(len(_RETRY_DELAYS) + 1):
            if self._stop.is_set():
                raise InterruptedError()
            try:
                result = action()
                self._clear_retry()
                return result
            except Exception as exc:
                if not _network_problem(exc):
                    raise
                specified = exc.delay if isinstance(exc, RetryLater) else None
                if attempt == len(_RETRY_DELAYS):
                    self._save_retry(specified if specified is not None else 30)
                    raise RetryLater(specified) from exc
                delay = specified if specified is not None else _RETRY_DELAYS[attempt]
                self._save_retry(delay)
                if delay > 15:
                    raise RetryLater(delay) from exc
                self._update(retry_at=self._retry_until.isoformat(), message="Waiting before retrying Amazon.")
                if self._stop.wait(delay):
                    raise InterruptedError() from exc
                self._update(retry_at=None, message="Retrying Amazon.")

    def _discover(self, start, end, year, page, account_key, checkpoint):
        session = None
        try:
            from amazonorders.orders import AmazonOrders

            session = _session(self._directory)
            if not self._call(lambda: session.check_session(verify=True)):
                raise SignInNeeded()
            session.is_authenticated = True
            self._discover_pages(AmazonOrders(session), start, end, year, page, account_key, checkpoint)
            self._update(phase="complete", message="Order search finished. Review the preview before saving it.")
        except (InterruptedError, RetryLater):
            self._update(phase="paused", message="Order search paused. The preview is saved.")
        except Exception as exc:
            if _auth_problem(exc):
                self._update(
                    phase="disconnected", connected=False,
                    message="Amazon needs attention. Sign in again, then start a fresh search.",
                )
            else:
                self._update(phase="error", message="Order search stopped. The preview is saved.")
        finally:
            if session is not None:
                session.session.close()
            self._update(
                busy=False,
                retry_at=self._retry_until.isoformat() if self._retry_until else None,
            )

    def _discover_pages(self, orders, start, end, year, page, account_key, checkpoint):
        while year >= start.year:
            self._update(message=f"Checking Amazon order history for {year}.")
            options = {"cursor": page} if page else {"year": year}
            result = self._call(lambda: orders.get_orders_page(limit=1, **options))
            found, skipped = [], 0
            for order in result.items:
                try:
                    record = _discovered_order(order, start, end, account_key)
                except (TypeError, ValueError):
                    skipped += 1
                    continue
                if record is not None:
                    found.append(record)
            next_page = result.cursor
            if next_page is not None and next_page == page:
                raise RuntimeError("Amazon did not advance the history position.")
            if not next_page:
                year -= 1
            page = next_page
            complete = year < start.year
            checkpoint({
                "orders": found,
                "cursor": None if complete else {"year": year, "page": page, "account_key": account_key},
                "complete": complete,
                "skipped": skipped,
            })
            with self._lock:
                self._update(
                    completed=self._state["completed"] + len(found),
                    failed=self._state["failed"] + skipped,
                )
            if not complete and self._stop.wait(0.7):
                raise InterruptedError()

    def _fetch(self, order_ids, callback):
        try:
            from amazonorders.orders import AmazonOrders
            from amazonorders.transactions import AmazonTransactions

            verified = False

            def run_request(action):
                return self._fetch_request(action) if verified else action()

            with ExitStack() as resources:
                primary = _session(self._directory, request_runner=run_request)
                resources.callback(primary.session.close)
                if not self._call(lambda: primary.check_session(verify=True)):
                    raise SignInNeeded()
                primary.is_authenticated = True
                verified = True
                clients = [(AmazonOrders(primary), AmazonTransactions(primary))]
                if len(order_ids) > 1:
                    # An independent cookie jar avoids concurrent changes to the saved session.
                    secondary = _session(self._directory, request_runner=run_request, persist_cookies=False)
                    resources.callback(secondary.session.close)
                    secondary.session.cookies = primary.session.cookies.copy()
                    secondary.is_authenticated = True
                    clients.append((AmazonOrders(secondary), AmazonTransactions(secondary)))

                account_key = self.status()["account_key"]

                def save(order_key, observation):
                    callback(order_key, {**observation, "account_key": account_key})

                self._update(message="Fetching Amazon order and payment details.")
                self._fetch_orders(order_ids, save, clients)
            self._update(phase="complete", message="Fetch finished. Review any orders with missing details.")
        except InterruptedError:
            self._update(phase="paused", message="Fetch paused. Completed orders are saved.")
        except RetryLater:
            self._update(phase="paused", message="Amazon requests are paused. Completed orders are saved.")
        except Exception as exc:
            if _auth_problem(exc):
                self._update(
                    phase="disconnected", connected=False,
                    message="Amazon needs attention. Sign in again, then resume the fetch.",
                )
            else:
                self._update(phase="error", message="Fetch stopped. Completed orders are saved.")
        finally:
            self._update(
                busy=False,
                retry_at=self._retry_until.isoformat() if self._retry_until else None,
            )

    def _fetch_orders(self, order_ids, save, clients):
        remaining = iter(order_ids)
        start_lock = threading.Lock()
        next_start = 0
        errors = []

        def worker(orders, payments):
            nonlocal next_start
            try:
                while not self._stop.is_set():
                    with start_lock:
                        order_id = next(remaining, None)
                        if order_id is None or self._stop.wait(max(0, next_start - monotonic())):
                            return
                        next_start = monotonic() + _ORDER_START_INTERVAL
                    evidence = self._fetch_order(orders, payments, order_id, save)
                    save(order_id, evidence)
                    with self._lock:
                        count = "completed" if evidence["status"] == "ok" else "failed"
                        self._update(**{count: self._state[count] + 1}, pending=self._state["pending"] - 1)
            except InterruptedError:
                self._stop.set()
            except Exception as exc:
                self._stop.set()
                with self._lock:
                    errors.append(exc)

        workers = []
        try:
            for client in clients:
                thread = threading.Thread(target=worker, args=client, daemon=True)
                thread.start()
                workers.append(thread)
        except RuntimeError:
            self._stop.set()
            raise
        finally:
            for thread in workers:
                thread.join()
        if errors:
            raise next((error for error in errors if _auth_problem(error)), errors[0])
        if self._stop.is_set():
            raise InterruptedError()

    def _fetch_request(self, action):
        for attempt in range(len(_RETRY_DELAYS) + 1):
            if self._stop.is_set():
                raise InterruptedError()
            try:
                return action()
            except RetryLater as exc:
                self._pause_fetch(exc.delay if exc.delay is not None else 30)
                raise
            except Exception as exc:
                if _auth_problem(exc):
                    self._stop.set()
                    raise
                if not _network_problem(exc):
                    raise
                if attempt == len(_RETRY_DELAYS):
                    self._pause_fetch(30)
                    raise RetryLater() from exc
                if self._stop.wait(_RETRY_DELAYS[attempt]):
                    raise InterruptedError() from exc

    def _pause_fetch(self, delay):
        with self._lock:
            self._stop.set()
            if self._retry_until is None or self._retry_until < _now() + timedelta(seconds=delay):
                self._save_retry(delay)
            self._update(retry_at=self._retry_until.isoformat(), message="Amazon asked this app to wait.")

    def _fetch_order(self, orders, payments, order_id, callback):
        timestamp = _now().isoformat(timespec="seconds")
        try:
            order = orders.get_order(order_id)
        except Exception as exc:
            if isinstance(exc, (RetryLater, InterruptedError)) or _auth_problem(exc):
                raise
            return {
                "status": "error", "fetched_at": timestamp,
                "error": "Amazon did not provide order details. Open the order and review it manually.",
            }
        if getattr(order, "order_number", None) != order_id:
            return {
                "status": "error", "fetched_at": timestamp,
                "error": "Amazon returned an order that could not be matched. Review the order manually.",
            }
        evidence = {
            **_order_values(order), "items": _order_items(order),
            **_payment_data(order_id, order, []),
            "status": "partial", "fetched_at": timestamp,
            "error": "Order details saved. Payment details still need review.",
        }
        callback(order_id, {**evidence, "in_progress": True})
        try:
            transactions = payments.get_transactions(order_id=order_id)
        except Exception as exc:
            if isinstance(exc, (RetryLater, InterruptedError)) or _auth_problem(exc):
                raise
            return evidence
        try:
            evidence.update(_payment_data(order_id, order, transactions))
        except (AttributeError, TypeError, ValueError):
            return evidence
        evidence.update(status="ok", fetched_at=_now().isoformat(timespec="seconds"), error=None)
        return evidence
