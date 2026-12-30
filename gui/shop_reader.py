"""Reads one shop page at a time, unseen, with the client's own sign-ins (ADR 0026).

It only loads pages and reads their text. Nothing is clicked, typed or sent,
no page gets a web channel, and a page's dialogs are answered No.
"""

import json
import logging
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime

import shiboken6
from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtWebEngineCore import (
    QWebEngineLoadingInfo,
    QWebEnginePage,
    QWebEngineScript,
)

from gui import site_browser
from shopify_tool import order_compare, shops

logger = logging.getLogger(__name__)

TIMEOUT_MS = 30_000
# A page that loaded but isn't the order list yet gets this long to move on.
SETTLE_MS = 3_000

_SCRAPE = """
JSON.stringify({
  login: !!document.querySelector("#loginform"),
  views: Array.from(document.querySelectorAll(".subsubsub li")).map((li) => {
    const link = li.querySelector("a");
    const count = li.querySelector(".count");
    let label = link ? link.textContent : "";
    if (count) label = label.replace(count.textContent, "");
    return { cls: li.className, label: label.trim(), count: count ? count.textContent : "" };
  }),
})
"""
# A sign-in page may ask for a passkey by itself, and Windows would draw its box
# for a page nobody can see. The request is refused before it reaches Windows.
_NO_PASSKEYS = """
if (navigator.credentials) {
  for (const name of ["get", "create"]) {
    const real = navigator.credentials[name].bind(navigator.credentials);
    navigator.credentials[name] = (options) => options && options.publicKey
      ? Promise.reject(new DOMException("No passkeys here", "NotAllowedError"))
      : real(options);
  }
}
"""
_TEXT = "document.body ? document.body.innerText : ''"


@dataclass(eq=False)
class _Job:
    profile_key: str
    shop: dict
    filters: dict | None  # Shopify: the one count asked
    done: object  # called with a shops.Outcome
    urls: list = None
    checks: list = None  # Shopify: URLs still to read to bear out a 0
    confirmed: list = None  # what they answered
    asked_at: datetime = None
    loaded: bool = False
    status: int = 0  # the HTTP error the server answered with
    order: tuple | None = None  # (id, number): one order is read, not a count


class ShopReader(QObject):
    """A queue of reads. `done` is called once per read, unless it is cancelled."""

    def __init__(self, parent=None, timeout_ms: int = TIMEOUT_MS, settle_ms: int = SETTLE_MS):
        super().__init__(parent)
        self._queue: deque[_Job] = deque()
        self._job: _Job | None = None
        self._page: QWebEnginePage | None = None
        self._settle_ms = settle_ms
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(timeout_ms)
        self._timeout.timeout.connect(self._on_timeout)
        site_browser.before_profile_goes(self.cancel)

    def busy(self) -> bool:
        return self._job is not None or bool(self._queue)

    def read(self, profile_key: str, shop: dict, filters: dict | None, done, first=False) -> None:
        job = _Job(profile_key, shop, filters, done)
        if first:
            self._queue.appendleft(job)
        else:
            self._queue.append(job)
        QTimer.singleShot(0, self, self._next)

    def read_order(self, profile_key: str, shop: dict, order_id: str, number: str, done) -> None:
        """One Shopify order's lines, from its admin JSON."""
        job = _Job(profile_key, shop, None, done, order=(order_id, number))
        self._queue.append(job)
        QTimer.singleShot(0, self, self._next)

    def cancel(self, profile_key: str | None = None) -> None:
        """Drop the reads of one profile, or all, and destroy their pages now:
        a page must never outlive its profile. Each dropped read's `done` hears
        CANCELLED.

        Raises:
            RuntimeError: this reader is already destroyed, pages and all.
        """
        if not shiboken6.isValid(self):
            raise RuntimeError("reader is gone")
        dropped = [j for j in self._queue if profile_key in (None, j.profile_key)]
        self._queue = deque(j for j in self._queue if j not in dropped)
        running = self._job is not None and profile_key in (None, self._job.profile_key)
        keep = None if running else self._page
        if running:
            dropped.insert(0, self._job)
            self._timeout.stop()
            self._job = self._page = None
        # Also the finished ones still waiting for deleteLater. findChildren
        # returns only pages that still exist.
        for page in self.findChildren(QWebEnginePage):
            if page is not keep:
                shiboken6.delete(page)
        if running:
            QTimer.singleShot(0, self, self._next)
        for job in dropped:
            try:
                job.done(shops.Outcome(error=shops.CANCELLED))
            except RuntimeError:  # the window that asked is gone
                logger.debug("Shop read: nobody left to tell", exc_info=True)

    def _next(self) -> None:
        if self._job is not None or not self._queue:
            return
        job = self._job = self._queue.popleft()
        try:
            profile = site_browser.profile_for(job.profile_key)
        except site_browser.ProfileInUseError:
            self._finish(job, shops.Outcome(error=shops.BUSY))
            return
        except Exception:
            logger.exception("Shop read: no browser profile")
            self._finish(job, shops.Outcome(error=shops.NO_PAGE))
            return
        if job.order:
            job.urls = [order_compare.order_json_url(job.shop, job.order[0])]
        elif job.shop["type"] == "shopify":
            job.asked_at = datetime.now().astimezone()
            job.urls = [shops.count_url(job.shop, job.filters, job.asked_at)]
        else:
            job.urls = list(shops.orders_urls(job.shop))
        self._open(job, profile)

    def _open(self, job: _Job, profile) -> None:
        """A fresh page for job.urls[0]: nothing of the page before can answer."""
        job.loaded, job.status = False, 0
        self._page = site_browser.SitePage(profile, self, lambda _text: None)
        script = QWebEngineScript()
        script.setSourceCode(_NO_PASSKEYS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        self._page.scripts().insert(script)
        page = self._page
        self._page.loadFinished.connect(
            lambda ok, j=job, p=page: p is self._page and self._on_loaded(j, ok)
        )
        self._page.loadingChanged.connect(lambda info, j=job: self._on_loading(j, info))
        self._timeout.start()
        self._load(job)

    def _load(self, job: _Job) -> None:
        self._page.load(QUrl(job.urls[0]))

    def _on_loading(self, job: _Job, info: QWebEngineLoadingInfo) -> None:
        if job is self._job and info.errorDomain() == QWebEngineLoadingInfo.ErrorDomain.HttpStatusCodeDomain:
            job.status = info.errorCode()
            # This can come after loadFinished(False): don't wait out the time.
            if job.order and job.status == 404:
                self._finish(job, shops.Outcome(error=order_compare.NOT_FOUND))

    def _on_loaded(self, job: _Job, ok: bool) -> None:
        if job is not self._job:
            return
        if not ok:
            # WooCommerce's older screen: the new one is refused with a 403,
            # which arrives as a failed load. A redirect's abort does too.
            if len(job.urls) > 1:
                QTimer.singleShot(self._settle_ms, self, lambda j=job: self._fall_back(j))
            return
        job.loaded = True
        script = _TEXT if job.shop["type"] == "shopify" else _SCRAPE
        self._page.runJavaScript(script, 0, lambda result, j=job: self._on_text(j, result))

    def _on_text(self, job: _Job, result) -> None:
        if job is not self._job or self._page is None:
            return
        url = self._page.url().toString()
        if job.order:
            outcome = order_compare.read_order(job.urls[0], url, str(result or ""), *job.order)
            if outcome is not None:
                self._finish(job, outcome)
            return
        if job.shop["type"] == "shopify":
            outcome = shops.read_shopify(job.urls[0], url, str(result or ""))
        else:
            try:
                page = json.loads(result)
            except (TypeError, ValueError):
                page = {}
            outcome = shops.read_woocommerce(job.shop, url, page)
        if outcome is not None:
            if job.shop["type"] == "shopify" and not outcome.error:
                logger.info("Shop read: %s answered %s", job.urls[0], outcome.count)
                self._on_count(job, outcome)
            else:
                self._finish(job, outcome)
        elif len(job.urls) > 1:
            # A shop on WooCommerce's older order screen refuses the new one.
            QTimer.singleShot(self._settle_ms, self, lambda j=job: self._fall_back(j))

    def _on_count(self, job: _Job, outcome: shops.Outcome) -> None:
        if job.checks is None:
            checks = [] if outcome.count else shops.zero_checks(job.filters)
            if not checks:
                self._finish(job, outcome)
                return
            now = datetime.now().astimezone()
            job.checks = [shops.count_url(job.shop, f, now) for f in checks]
            job.confirmed = []
        else:
            job.confirmed.append(outcome.count)
        if job.checks:
            job.urls = [job.checks.pop(0)]
            old = self._page
            old.deleteLater()  # this runs inside the old page's own callback
            self._timeout.start()
            self._open(job, old.profile())
        elif job.confirmed[0] == job.confirmed[1]:
            self._finish(job, shops.Outcome(count=0))
        else:
            self._finish(job, shops.Outcome(error=shops.UNSURE))

    def _fall_back(self, job: _Job) -> None:
        if job is self._job and len(job.urls) > 1:
            job.urls.pop(0)
            self._load(job)

    def _on_timeout(self) -> None:
        job = self._job
        if job is not None:
            self._finish(job, shops.Outcome(error=self._why(job)))

    def _why(self, job: _Job) -> str:
        """Why the time ran out. A sign-in left half done often never finishes
        loading, so the address counts even when the page didn't."""
        urls = (self._page.url(), self._page.requestedUrl()) if self._page is not None else ()
        if any(shops.is_sign_in_url(u.toString()) for u in urls):
            return shops.SIGN_IN
        if job.shop["type"] == "shopify" and job.status in (401, 403):
            return shops.SIGN_IN
        # The server answered, if only with an error: the page did arrive.
        return shops.NO_COUNT if job.loaded or job.status else shops.NO_PAGE

    def _finish(self, job: _Job, outcome: shops.Outcome) -> None:
        self._timeout.stop()
        self._job = None
        page, self._page = self._page, None
        if page is not None:
            # Often called from the page's own signal: it goes on the next turn.
            page.deleteLater()
        if outcome.error:
            logger.info("Shop read: %s gave no number (%s)", job.shop["address"], outcome.error)
        try:
            job.done(replace(outcome, asked=job.asked_at))
        finally:
            QTimer.singleShot(0, self, self._next)
