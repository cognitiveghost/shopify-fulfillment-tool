"""One client's shops: where they are and what to count (ADR 0026).

A window of its own, not a modal dialog, so the sign-in window can be used
beside it. A client change closes it.
"""

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gui.components.error_banner import show_error
from gui.shop_counts import REASONS, admin_address
from gui.theme_manager import set_button_role
from shared.components.toast import toast
from shared.i18n import N_, _
from shopify_tool import client_sites, shops

logger = logging.getLogger(__name__)

# (the value shops.py saves, the words shown)
_FULFILLMENT = tuple(zip(shops.FULFILLMENT, (
    N_("Unfulfilled"), N_("Partly fulfilled"), N_("Nothing fulfilled yet")), strict=True))
_PAYMENT = tuple(zip(shops.PAYMENT, (
    N_("Any payment"), N_("Paid"), N_("Payment pending")), strict=True))
_AGE_DAYS = tuple(zip(shops.AGE_DAYS, (
    N_("Last 7 days"), N_("Last 30 days"), N_("Last 90 days"), N_("Any age")), strict=True))


def _button(text: str, parent, slot) -> QPushButton:
    button = QPushButton(text, parent)
    button.setAutoDefault(False)
    button.clicked.connect(lambda _checked=False: slot())
    return button


def _combo(parent, options, value, translate: bool = True) -> QComboBox:
    combo = QComboBox(parent)
    for data, label in options:
        combo.addItem(_(label) if translate else label, data)
    combo.setCurrentIndex(max(combo.findData(value), 0))
    return combo


class ShopsChanged(Exception):
    """Another PC saved the shops after this window read them."""


class CountRow(QWidget):
    """One count: its name, and the filters of the shop's type."""

    changed = Signal()  # what it asks a shop changed

    def __init__(self, parent, kind: str, count: dict, statuses: dict) -> None:
        super().__init__(parent)
        self.kind = kind
        filters = count.get("filters") or {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.name = QLineEdit(str(count.get("name") or ""), self)
        self.name.setPlaceholderText(_("Name, e.g. To ship"))
        layout.addWidget(self.name, 1, Qt.AlignmentFlag.AlignTop)
        if kind == "shopify":
            self.fulfillment = _combo(self, _FULFILLMENT, filters.get("fulfillment"))
            self.payment = _combo(self, _PAYMENT, filters.get("payment"))
            self.days = _combo(self, _AGE_DAYS, filters.get("days", 30))
            for combo in (self.fulfillment, self.payment, self.days):
                layout.addWidget(combo)
                combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        else:
            self.boxes: dict[str, QCheckBox] = {}
            self.boxes_layout = QVBoxLayout()
            self.show_statuses(statuses, set(filters.get("statuses") or []))
            layout.addLayout(self.boxes_layout, 2)
        self.remove_button = _button(_("Remove"), self, lambda: None)
        layout.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignTop)

    def ticked(self) -> set[str]:
        return {slug for slug, box in self.boxes.items() if box.isChecked()}

    def show_statuses(self, statuses: dict, ticked: set[str]) -> None:
        for box in self.boxes.values():
            box.hide()
            box.deleteLater()
        self.boxes = {}
        # A ticked status the shop isn't listing now stays ticked: it has no orders.
        for slug in [*statuses, *sorted(ticked - set(statuses))]:
            # A shop's own words: "&" must not become a shortcut.
            box = QCheckBox((statuses.get(slug) or slug).replace("&", "&&"), self)
            box.setChecked(slug in ticked)
            box.toggled.connect(lambda _on: self.changed.emit())
            self.boxes_layout.addWidget(box)
            self.boxes[slug] = box

    def count(self) -> dict:
        if self.kind == "shopify":
            filters = {
                "fulfillment": self.fulfillment.currentData(),
                "payment": self.payment.currentData(),
                "days": self.days.currentData(),
            }
        else:
            filters = {"statuses": sorted(self.ticked())}
        return {"name": self.name.text().strip(), "filters": filters}


class ShopForm(QWidget):
    """One shop's tab."""

    nameChanged = Signal(str)
    signInRequested = Signal(str)  # the address

    def __init__(self, parent, shop: dict, reader, profile_key: str) -> None:
        super().__init__(parent)
        self.reader = reader
        self.profile_key = profile_key
        self.statuses = dict(shop.get("statuses") or {})
        self.rows: list[CountRow] = []
        self._test = 0

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(shop.get("name", ""), self)
        self.name.textChanged.connect(self.nameChanged)
        self.kind = _combo(self, shops.TYPES, shop.get("type"), translate=False)
        self.address = QLineEdit(shop.get("address", ""), self)
        form.addRow(_("Name"), self.name)
        form.addRow(_("Type"), self.kind)
        form.addRow(_("Address"), self.address)
        layout.addLayout(form)

        layout.addWidget(QLabel(_("Counts on Today"), self))
        holder = QWidget(self)
        self.rows_layout = QVBoxLayout(holder)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.addStretch(1)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(holder)
        layout.addWidget(scroll, 1)

        actions = QHBoxLayout()
        actions.addWidget(_button(_("Add count"), self, self.add_count))
        self.test_button = _button(_("Test read"), self, self.test_read)
        actions.addWidget(self.test_button)
        self.sign_in_button = _button(_("Open and sign in"), self, self._sign_in)
        self.sign_in_button.hide()
        actions.addWidget(self.sign_in_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.result = QLabel(self)
        self.result.setWordWrap(True)
        # A shop's own status names end up here: never read them as rich text.
        self.result.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.result)

        for count in shop.get("counts") or []:
            self.add_count(count)
        if not self.rows:
            self.add_count()
        self.kind.currentIndexChanged.connect(self._on_kind)
        self.address.textChanged.connect(lambda _t: self.forget_test())
        self._on_kind(None)

    def add_count(self, count: dict | None = None) -> None:
        row = CountRow(
            self, self.kind.currentData(), count or {}, self.statuses or dict(shops.WOO_STATUSES)
        )
        row.remove_button.clicked.connect(lambda _c=False, r=row: self.remove_count(r))
        self.rows.append(row)
        row.changed.connect(self.forget_test)
        self.forget_test()
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)

    def remove_count(self, row: CountRow) -> None:
        self.rows.remove(row)
        row.hide()
        row.deleteLater()
        self.forget_test()

    def forget_test(self) -> None:
        """What was tested is no longer what is typed: drop the answer."""
        self._test += 1
        if hasattr(self, "result"):
            self.result.clear()
            self.sign_in_button.hide()
            self.test_button.setEnabled(True)

    def _on_kind(self, _index) -> None:
        kind = self.kind.currentData()
        self.address.setPlaceholderText(
            "admin.shopify.com/store/…" if kind == "shopify" else "https://…"
        )
        self.forget_test()
        # The other type's filters mean nothing here: keep the names only.
        if any(row.kind != kind for row in self.rows):
            names = [row.name.text() for row in self.rows]
            for row in list(self.rows):
                self.remove_count(row)
            for name in names:
                self.add_count({"name": name})

    def shop(self) -> dict:
        kind = self.kind.currentData()
        typed = self.address.text().strip()
        out = {
            "name": self.name.text().strip(),
            "type": kind,
            "address": shops.shop_address(kind, typed) or typed,
            "counts": [row.count() for row in self.rows],
        }
        if kind == "woocommerce" and self.statuses:
            out["statuses"] = self.statuses
        return out

    def problem(self) -> str:
        """Why this shop can't be saved, or ""."""
        shop = self.shop()
        if not shop["name"]:
            return _("Give the shop a name.")
        if not shops.shop_address(shop["type"], shop["address"]):
            return (
                _("A Shopify address looks like admin.shopify.com/store/name.")
                if shop["type"] == "shopify"
                else _("Type the shop's web address, starting with https://.")
            )
        names = [c["name"].casefold() for c in shop["counts"]]
        if not all(names):
            return _("Give every count a name.")
        if len(set(names)) != len(names):
            return _("Two counts have the same name.")
        if shop["type"] == "woocommerce" and not all(c["filters"]["statuses"] for c in shop["counts"]):
            return _("Tick at least one status in every count.")
        return ""

    def _sign_in(self) -> None:
        shop = self.shop()
        if shops.shop_address(shop["type"], shop["address"]):
            self.signInRequested.emit(admin_address(shop))

    def test_read(self) -> None:
        shop = self.shop()
        if not shops.shop_address(shop["type"], shop["address"]):
            self.result.setText(self.problem() or _("Type the shop's address first."))
            return
        counts = shop["counts"]
        if shop["type"] == "shopify" and not counts:
            self.result.setText(_("Add a count first."))
            return
        self._test += 1
        self.test_button.setEnabled(False)
        self.sign_in_button.hide()
        self.result.setText(_("Reading…"))
        got: dict = {}
        # WooCommerce shows every status on one page, ticked or not.
        asked = [c["filters"] for c in counts] if shop["type"] == "shopify" else [None]
        for i, filters in enumerate(asked):
            self.reader.read(
                self.profile_key,
                shop,
                filters,
                lambda outcome, run=self._test, i=i: self._on_tested(
                    run, shop, got, len(asked), i, outcome
                ),
                first=True,
            )

    def _on_tested(self, run: int, shop: dict, got: dict, wanted: int, i: int, outcome) -> None:
        if run != self._test:
            return
        if outcome.error == shops.CANCELLED:
            self.forget_test()
            return
        got[i] = outcome
        if len(got) < wanted:
            return
        self.test_button.setEnabled(True)
        failed = next((o for o in got.values() if o.error), None)
        if failed:
            self.sign_in_button.setVisible(failed.error == shops.SIGN_IN)
            self.result.setText(_("Couldn't read. {reason}", reason=_(REASONS[failed.error])))
            return
        if shop["type"] == "shopify":
            values = [(c["name"], got[n].count) for n, c in enumerate(shop["counts"])]
        else:
            found = outcome.statuses
            # A status with no orders isn't listed; it stays a choice.
            self.statuses = {
                **dict(shops.WOO_STATUSES),
                **self.statuses,
                **{slug: label for slug, (label, _n) in found.items()},
            }
            for row in self.rows:
                row.show_statuses(self.statuses, row.ticked())
            values = [
                (c["name"] or _("(no name)"), shops.woo_total(outcome, c["filters"]))
                for c in shop["counts"]
                if c["filters"]["statuses"]
            ]
            values = [(name, "?" if n is None else n) for name, n in values]
            if not values:
                values = [(label, n) for label, n in found.values()]
        self.result.setText(
            _("Read: {counts}", counts=", ".join(f"{name} {value}" for name, value in values))
        )


class ShopsWindow(QWidget):
    saved = Signal()
    signInRequested = Signal(str, str)  # client id, address

    def __init__(self, parent, profile_manager, client_id: str, reader) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.profile_manager = profile_manager
        self.client_id = client_id
        self.reader = reader
        config = profile_manager.load_client_config(client_id)
        if config is None:
            raise RuntimeError(f"No client config for CLIENT_{client_id}")
        self.profile_key = client_sites.profile_key(client_id, config)
        self._read_as = config.get(shops.CONFIG_KEY)  # to notice another PC's save
        self.setWindowTitle(_("Shops: {client}", client=config.get("client_name") or client_id))
        self.resize(760, 560)

        layout = QVBoxLayout(self)
        hint = QLabel(
            _("Every PC sees this setup. Each PC signs in to the shops once, in Client sites."),
            self,
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs, 1)
        self.error_label = QLabel(self)
        self.error_label.setWordWrap(True)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addWidget(_button(_("Add shop"), self, self.add_shop))
        self.remove_button = _button(_("Remove shop"), self, self.remove_shop)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        buttons.addWidget(_button(_("Close"), self, self.close))
        self.save_button = _button(_("Save"), self, self.save)
        set_button_role(self.save_button, "primary")
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

        for shop in shops.saved_shops(config):
            self.add_shop(shop)
        if not self.forms():
            self.add_shop()
        self.tabs.setCurrentIndex(0)

    def forms(self) -> list[ShopForm]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def add_shop(self, shop: dict | None = None) -> None:
        shop = shop or {"type": "shopify"}
        form = ShopForm(self.tabs, shop, self.reader, self.profile_key)
        index = self.tabs.addTab(form, shop.get("name") or _("New shop"))
        form.nameChanged.connect(
            lambda text, f=form: self.tabs.setTabText(self.tabs.indexOf(f), text or _("New shop"))
        )
        form.signInRequested.connect(lambda url: self.signInRequested.emit(self.client_id, url))
        self.tabs.setCurrentIndex(index)
        self.remove_button.setEnabled(True)

    def remove_shop(self) -> None:
        """Takes effect on Save."""
        form = self.tabs.currentWidget()
        if form is None:
            return
        form.forget_test()
        self.tabs.removeTab(self.tabs.currentIndex())
        form.deleteLater()
        self.remove_button.setEnabled(self.tabs.count() > 0)

    def _fail(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.show()

    def save(self) -> None:
        forms = self.forms()
        # A tab nobody typed into is not a shop.
        forms = [f for f in forms if f.name.text().strip() or f.address.text().strip()]
        for form in forms:
            problem = form.problem()
            if problem:
                self.tabs.setCurrentWidget(form)
                self._fail(problem)
                return
        entries = [form.shop() for form in forms]
        names = [e["name"].casefold() for e in entries]
        if len(set(names)) != len(names):
            self._fail(_("Two shops have the same name."))
            return
        def apply(config):
            if config.get(shops.CONFIG_KEY) != self._read_as:
                raise ShopsChanged
            return shops.with_shops(config, entries)

        try:
            saved = self.profile_manager.modify_client_config(self.client_id, apply)
        except ShopsChanged:
            self._fail(_("Another PC changed these shops. Close this window and open it again."))
            return
        except Exception:
            logger.exception("Saving shops for CLIENT_%s", self.client_id)
            show_error(
                self,
                _("The shops weren't saved"),
                _("Check the server connection and try again."),
            )
            return
        self._read_as = saved.get(shops.CONFIG_KEY)
        self.error_label.hide()
        toast(self, _("Shops saved."), role="success")
        self.saved.emit()

    def release(self) -> None:
        """A closed window wants no more answers."""
        for form in self.forms():
            form._test += 1
