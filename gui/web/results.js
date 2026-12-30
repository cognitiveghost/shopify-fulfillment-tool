// The results document (Bundle 12): status switch, filter bar and a windowed
// order table over the bridge's `orders` and `summary`. The page owns sort,
// search, filter chips and the selection gesture (ADR 0005). A click moves the
// cursor; checkboxes, Ctrl and Shift build the checked set Python hears (phase 2
// spec section 5.5). Python hears only the
// selection and two commands. Numbers and copy:
// docs/superpowers/specs/2026-09-11-phase9-bundle12-results-doc-design.md
"use strict";

const HEADER_PX = 36;
const ROW_EXTRA_PX = 4; // a results row is the density's row plus this
const OVERSCAN = 4;
const TABLE_MIN_PX = 728;
const CELL_PAD_PX = 16; // a cell's left and right padding together
const TAG_PAD_PX = 14; // a .tag chip's padding and border
const PART_MARK_PX = 26; // the "!" badge of a partly shipped order, with its gap
const TAG_GAP_PX = 4; // its right margin
const TICK_PX = 18; // the checked tick and its margin, after an order number
const PANE_PX = 340;
const DASH = "—";
const FULFILLABLE = "Fulfillable"; // the stored value; the screen says "Ready"
const NO_COURIER = "No courier";
const NUMBER = new Intl.NumberFormat("en-US");

// Lucide chevron-down, chevron-up and check. Paths, not a transform: the
// web tier may not rotate anything (ADR 0001).
const CHEVRON_DOWN = "m6 9 6 6 6-6";
const CHEVRON_UP = "m18 15-6-6-6 6";
const CHECK = "M20 6 9 17l-5-5";
// Lucide x, columns-3 and download, each as one path.
const X_MARK = "M18 6 6 18M6 6l12 12";
const COLUMNS = "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM9 3v18M15 3v18";
const DOWNLOAD = "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3";

// Widths are the canvas's (W3); a column grows to its widest real value but
// never reflows after that. Only Customer stretches (9.15). The registry
// (columns.js) replaces the fixed list.
// A column's CSS class. Never the bare key: `select` is a kit class, and an
// additional column's key carries the profile's own field name.
function colClass(key) { return "col-" + String(key).replace(/[^A-Za-z0-9_-]/g, "-"); }

const SELECT_COLUMN = { key: "select", title: "", width: 36 };
const SLOT_NARROW_PX = TABLE_MIN_PX + PANE_PX; // below this the pane folds to its rail

const els = {};
const state = {
  bridge: null,
  records: [], // {o, index, key, hay, fields} in frame order
  view: [], // records that pass the filters, in display order
  query: "",
  prefix: false, // "Starts with": a field must start with the query, not contain it
  chips: [], // {kind, value}
  sort: null, // {key, dir: 1 | -1}
  selected: new Set(), // order numbers
  anchorKey: null, // the fixed end of a Shift range
  focusSeq: 0, // the last bridge.focusOrder that was applied
  cursorKey: null, // the row the arrow keys move from
  rowH: 32,
  visible: 0,
  columnSettings: { order: null, visible: null, auto_hide_empty: false, extras: [] },
  emptyKeys: new Set(),
  tableCols: [SELECT_COLUMN],
  tagsRoom: 0, // the Tags column's width for chips
  filler: false,
  narrow: false,
  paneHidden: false,
  paneForced: false,
  tab: "orders", // or "skus", the Short SKUs tab (skus.js)
  stockHidden: false, // a test session's stock panel, closed to see an order
  sku: null, // the SKU the pane shows there
  offList: new Set(), // the Ready orders on no ticked list, for the export panel's Show
  columnsOpen: false,
};

// --- formatting -------------------------------------------------------------

function num(v) {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}
function str(v) {
  return v === null || v === undefined ? "" : String(v);
}
function fmtInt(v) {
  const n = num(v);
  return n === null ? DASH : NUMBER.format(n);
}
function fmtMoney(v) {
  const n = num(v);
  return n === null ? DASH : n.toFixed(2);
}
function fmtCompact(v) {
  const n = num(v);
  if (n === null) return DASH;
  const abs = Math.abs(n);
  // Each threshold sits where rounding would reach the next unit: 999.6 is
  // "1.0k", not "1000".
  if (abs >= 999950) return (n / 1e6).toFixed(1) + "M";
  if (abs >= 999.5) return (n / 1e3).toFixed(1) + "k";
  return String(Math.round(n));
}
function ageMs(iso) {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : Math.max(0, Date.now() - t);
}
function fmtAge(iso) {
  const ms = ageMs(iso);
  if (ms === null) return DASH;
  const minutes = Math.floor(ms / 60000);
  if (minutes < 60) return t("{n} min", { n: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return t("{n} h", { n: hours });
  return t("{n} d", { n: Math.floor(hours / 24) });
}
// A count as one sentence in the PC's language: "1 order", "3 orders". Each
// plural is written as a literal tn() call so the catalogue scanner sees it.
function orderCount(n) {
  return tn("{n} order", "{n} orders", n, { n: NUMBER.format(n) });
}
function unitCount(n) {
  return tn("{n} unit", "{n} units", n, { n: NUMBER.format(n) });
}
function lineCount(n) {
  return tn("{n} line", "{n} lines", n, { n: NUMBER.format(n) });
}
function isFulfillable(o) {
  return o.Order_Fulfillment_Status === FULFILLABLE;
}
// One source for the Status cell's words: the chip renders it and the column
// registry measures and empties on it.
function statusText(o) {
  return isFulfillable(o) ? t("Ready") : t("Blocked");
}
function courierOf(o) {
  return str(o.Shipping_Provider).trim() || NO_COURIER;
}
function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function svg(path, cls) {
  return '<svg class="' + cls + '" viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
}

// --- columns, filters, sort -----------------------------------------------

// Labels are thunks: t() reads the catalogue when the word is drawn.
const FLAGS = [
  { value: "repeat", label: () => t("Repeat"), test: (o) => o._repeat === true },
  { value: "unknown_sku", label: () => t("Unknown SKU"), test: (o) => o.Unknown_SKU === true },
  { value: "low_stock", label: () => t("Low stock"), test: (o) => o.Low_Stock === true },
  { value: "part_shipped", label: () => t("Partly shipped"), test: (o) => o.Part_Shipped === true },
  { value: "already_shipped", label: () => t("Already shipped"), test: (o) => o.Already_Shipped === true },
  { value: "lines3", label: () => t("3 or more lines"), test: (o) => (num(o.Items) || 0) >= 3 },
  { value: "unchecked", label: () => t("Not checked"), test: (o) => o._checked !== true },
];

// The words of the "!" beside an order's status, "" for no mark.
function shippedMark(o) {
  if (o.Already_Shipped === true) return t("Already shipped");
  return o.Part_Shipped === true ? t("Partly shipped") : "";
}

// The two status choices, as chips.
const STATUS_CHIPS = [
  { kind: "status", value: "fulfillable", label: () => t("Ready") },
  { kind: "status", value: "blocked", label: () => t("Blocked") },
];

function chipId(chip) {
  return chip.kind + ":" + chip.value;
}

// The nouns a chip starts with, as thunks (see FLAGS).
const CHIP_KEYS = {
  status: () => t("Status"),
  flag: () => t("Flag"),
  courier: () => t("Courier"),
  tag: () => t("Tag"),
  short: () => t("Short SKU"), // set by "Show in orders", not in the menu
  offlist: () => t("Packing lists"), // set by the export panel's "Show"
};

// What a chip or menu item says. Courier and tag values are names from the data,
// shown as they are; the one word the page itself adds is "No courier".
function chipValue(chip) {
  if (chip.kind === "courier") return courierName(chip.value);
  if (chip.kind === "tag" || chip.kind === "short") return chip.value;
  if (chip.kind === "offlist") return t("not on a ticked list");
  // A status or flag shows the word its own table gives its value.
  const table = chip.kind === "status" ? STATUS_CHIPS : FLAGS;
  return table.find((c) => c.value === chip.value).label();
}

// A courier's name as drawn: the data's own, or the word for an order with none.
function courierName(name) {
  return name === NO_COURIER ? t("No courier") : name;
}

// A chip as one sentence: "Status is Fulfillable".
function chipSentence(chip) {
  return t("{key} is {value}", { key: CHIP_KEYS[chip.kind](), value: chipValue(chip) });
}

// The filters as one sentence, for the no-match state. Flags all have to
// hold; within Status, Courier and Tag the chips are alternatives.
function filterSentence() {
  const parts = [];
  for (const kind of Object.keys(CHIP_KEYS)) {
    const chips = state.chips.filter((c) => c.kind === kind);
    if (!chips.length) continue;
    const joiner = kind === "flag" ? t("and") : t("or");
    const value = chips.map(chipValue).join(" " + joiner + " ");
    parts.push(t("{key} is {value}", { key: CHIP_KEYS[kind](), value }));
  }
  const query = els.search.value.trim();
  if (query) {
    parts.push(state.prefix ? t("search starts with “{query}”", { query }) : t("search is “{query}”", { query }));
  }
  return parts.join(" " + t("and") + " ") + ".";
}

// One filter menu's choices with how many orders of the session have each.
// Keys and values stay English: they are what a chip filters on.
function filterItems(kind) {
  if (kind === "flag") {
    return FLAGS.map((f) => ({ kind, value: f.value, count: state.records.filter((r) => f.test(r.o)).length }));
  }
  const counts = new Map();
  for (const r of state.records) {
    const values = kind === "courier" ? [courierOf(r.o)] : new Set((r.o.Tag_List || []).map(String));
    for (const value of values) counts.set(value, (counts.get(value) || 0) + 1);
  }
  return [...counts.keys()].sort((a, b) => a.localeCompare(b))
    .map((value) => ({ kind, value, count: counts.get(value) }));
}

function hasChip(chip) {
  return state.chips.some((c) => chipId(c) === chipId(chip));
}

function toggleChip(chip) {
  if (hasChip(chip)) {
    state.chips = state.chips.filter((c) => chipId(c) !== chipId(chip));
    return;
  }
  state.chips.push(chip);
}

// Status is one question with one answer: "" is every order.
function statusFilter() {
  const chip = state.chips.find((c) => c.kind === "status");
  return chip ? chip.value : "";
}

function setStatusFilter(value) {
  state.chips = state.chips.filter((c) => c.kind !== "status");
  if (value) state.chips.push({ kind: "status", value });
}

// Search AND every group; within Courier and within Tags, OR.
function matches(record) {
  const o = record.o;
  if (state.query) {
    const hit = state.prefix
      ? record.fields.some((f) => f.startsWith(state.query))
      : record.hay.includes(state.query);
    if (!hit) return false;
  }
  const of = (kind) => state.chips.filter((c) => c.kind === kind);
  for (const c of of("status")) {
    if (c.value === "changed") {
      if (!comparedText(o)) return false;
    } else if ((c.value === "fulfillable") !== isFulfillable(o)) return false;
  }
  for (const c of of("flag")) {
    if (!FLAGS.find((f) => f.value === c.value).test(o)) return false;
  }
  const couriers = of("courier");
  if (couriers.length && !couriers.some((c) => c.value === courierOf(o))) return false;
  const tags = of("tag");
  const own = (o.Tag_List || []).map(String);
  for (const c of of("short")) {
    const row = skuRow(c.value);
    if (!row || !row.orders.some((b) => str(b.number) === record.key)) return false;
  }
  if (of("offlist").length && !state.offList.has(record.key)) return false;
  if (tags.length && !tags.some((c) => own.includes(c.value))) return false;
  return true;
}

// A lot stays findable by its batch and by both expiry forms, the raw
// stock-file string and the parsed date (#285). A Lot_Details cell read back
// from disk as text is searched whole, as the Qt filter did.
function searchParts(o) {
  const parts = [o.Order_Number, o.Customer, o.Shipping_Provider].concat(o.Tag_List || []);
  for (const line of o.lines || []) {
    parts.push(line.SKU, line.Product_Name);
    const lots = line.Lot_Details;
    for (const lot of Array.isArray(lots) ? lots : [lots]) {
      if (lot && typeof lot === "object") parts.push(lot.batch, lot.expiry, lot.expiry_dt);
      else parts.push(lot);
    }
  }
  return parts.map(str);
}
function searchText(o) {
  return searchParts(o).join(" ").toLowerCase();
}
// "Starts with" tests each field on its own, so a prefix never runs across two.
// The order number is in the list twice: as-is and without its leading "#".
function searchFields(o) {
  const fields = searchParts(o).map((p) => p.toLowerCase()).filter(Boolean);
  const number = str(o.Order_Number);
  if (number.startsWith("#")) fields.push(number.slice(1).toLowerCase());
  return fields;
}

// Empty values sort last in both directions; ties keep frame order.
function compare(col, dir) {
  return function (a, b) {
    const x = col.sortValue(a.o);
    const y = col.sortValue(b.o);
    const xEmpty = x === null || x === "";
    const yEmpty = y === null || y === "";
    if (xEmpty || yEmpty) return xEmpty === yEmpty ? a.index - b.index : xEmpty ? 1 : -1;
    const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return c === 0 ? a.index - b.index : c * dir;
  };
}

function recompute() {
  let view = state.records.filter(matches);
  if (state.sort) {
    const col = allColumns().find((c) => c.key === state.sort.key);
    view = view.slice().sort(compare(col, state.sort.dir));
  }
  state.view = view;
  // A filter that hides a selected order deselects it, so a bulk action can
  // never reach a row the operator cannot see (ADR 0005).
  const shown = new Set(view.map((r) => r.key));
  state.selected = new Set([...state.selected].filter((k) => shown.has(k)));
  if (state.anchorKey !== null && !shown.has(state.anchorKey)) state.anchorKey = null;
  if (state.cursorKey !== null && !shown.has(state.cursorKey)) state.cursorKey = null;
}

// --- rendering ----------------------------------------------------------------

// A filter, search or mode change starts the list at the top. Sort and row
// clicks must not jump, so they call render() directly.
function filterChanged() {
  els.scroller.scrollTop = 0;
  render();
}

function render() {
  recompute();
  if (onSkus() && !skuRows()) state.tab = "orders";
  renderStatus();
  renderFiltersButton();
  renderChips();
  renderCount();
  renderExport();
  renderTab();
  renderStates();
  renderSlot();
  renderHeader();
  renderSelectionBar();
  layout();
  renderRows();
  reportSelection();
}

function reportSelection() {
  if (!state.bridge) return;
  // The bridge drops a list equal to the last one, so this is safe on every render.
  state.bridge.setSelection(state.view.filter((r) => state.selected.has(r.key)).map((r) => r.key));
}

// The run's self-check. A clean one is a small mark in the filter bar; a failed
// one or a data warning is a banner over it, opening its list. Python words all of it.
function renderChecks() {
  const checks = state.bridge && state.bridge.summary && state.bridge.summary.checks;
  const notes = (checks && checks.notes) || [];
  const clean = Boolean(checks) && checks.tone !== "danger" && !checks.failed.length && !checks.warnings.length && !notes.length;
  els.checksMark.hidden = !clean || inTest(); // a test needs the room for its Export note
  els.checksMark.replaceChildren();
  if (clean) {
    els.checksMark.insertAdjacentHTML("beforeend", svg(CHECK, "glyph"));
    els.checksMark.append(checks.title);
  }
  els.checks.hidden = !checks || clean;
  els.checks.textContent = "";
  if (!checks || clean) return;
  els.checks.classList.toggle("danger", checks.tone === "danger");
  els.checks.classList.toggle("warning", checks.tone !== "danger" && notes.length > 0);
  els.checks.classList.toggle("success", checks.tone !== "danger" && !notes.length);
  const head = document.createElement("summary");
  head.textContent = checks.title;
  els.checks.appendChild(head);
  const items = checks.failed.concat(checks.warnings, notes);
  if (!items.length) return;
  const list = document.createElement("ul");
  for (const text of items) {
    const li = document.createElement("li");
    li.textContent = text;
    list.appendChild(li);
  }
  els.checks.appendChild(list);
}

function renderStatus() {
  const total = state.records.length;
  const ready = state.records.filter((r) => isFulfillable(r.o)).length;
  const current = statusFilter();
  // Above a list these read as plurals, which some languages spell differently
  // from the badge on one order. English says the same word either way.
  const plural = (found, key, word) => (found === key ? word : found);
  const options = [["", t("All"), total],
    ["fulfillable", plural(t("Ready (all)"), "Ready (all)", t("Ready")), ready],
    ["blocked", plural(t("Blocked (all)"), "Blocked (all)", t("Blocked")), total - ready]];
  if (comparing()) options.push(["changed", t("Changed"), changedCount()]);
  const skus = skuRows();
  if (skus) options.push(["skus", t("Short SKUs"), skus.length]);
  els.statusSeg.replaceChildren(...options.map(([value, label, count]) => {
    const b = el("button", "segment", label);
    b.type = "button";
    b.dataset.status = value;
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(value === (onSkus() ? "skus" : current)));
    b.disabled = total === 0 && value !== "skus";
    b.append(" ", el("span", "segment-count", NUMBER.format(count)));
    b.addEventListener("click", () => {
      if (value === "skus") {
        openSkuTab();
      } else {
        state.tab = "orders";
        setStatusFilter(value);
        filterChanged();
      }
      const again = els.statusSeg.querySelector('[data-status="' + value + '"]');
      if (again) again.focus();
    });
    return b;
  }));
}

// How many filters are on, "Starts with" included: it is inside the menu, so
// the button is the only thing that shows it.
function activeFilterCount() {
  return state.chips.filter((c) => c.kind !== "status" && c.kind !== "short" && c.kind !== "offlist").length + (state.prefix ? 1 : 0);
}

function renderFiltersButton() {
  const button = els.filtersButton;
  const on = activeFilterCount();
  button.disabled = state.records.length === 0;
  button.classList.toggle("active", on > 0);
  button.textContent = t("Filters");
  if (on) button.append(" ", el("span", "segment-count", NUMBER.format(on)));
  button.insertAdjacentHTML("beforeend", svg(CHEVRON_DOWN, "glyph"));
}

// One chip per kind: "Courier: DPD, Speedy". The status switch shows itself.
function renderChips() {
  els.chips.textContent = "";
  for (const kind of ["courier", "tag", "flag", "short", "offlist"]) {
    const chips = state.chips.filter((c) => c.kind === kind);
    if (!chips.length) continue;
    const box = el("span", "chip-filter");
    box.dataset.chip = kind;
    const key = el("span", "chip-key", t("{key}:", { key: CHIP_KEYS[kind]() }));
    const value = el("span", "chip-value", chips.map(chipValue).join(", "));
    const remove = el("button", "chip-remove");
    remove.type = "button";
    remove.title = t("Remove filter");
    remove.setAttribute("aria-label", t("Remove filter: {filter}", { filter: CHIP_KEYS[kind]() + " " + value.textContent }));
    remove.innerHTML = svg(X_MARK, "glyph");
    remove.addEventListener("click", () => {
      state.chips = state.chips.filter((c) => c.kind !== kind);
      filterChanged();
    });
    // The text node is the space a reader hears; flex ignores it for layout.
    box.append(key, " ", value, remove);
    els.chips.appendChild(box);
  }
  els.chipRow.hidden = onSkus() || !(state.chips.length || state.query);
  // A saved view doesn't keep a short SKU, so it isn't offered over one.
  els.saveView.hidden = !state.chips.length || state.chips.some((c) => c.kind === "short" || c.kind === "offlist");
}

function renderCount() {
  const total = state.records.length;
  const shown = state.view.length;
  els.count.textContent = shown === total
    ? orderCount(total)
    : t("{shown} of {total}", { shown: NUMBER.format(shown), total: orderCount(total) });
}

function renderExport() {
  const s = (state.bridge && state.bridge.summary) || {};
  const n = s.fulfillable || 0;
  els.exportBtn.replaceChildren();
  if (inTest()) {
    els.exportBtn.append(t("Export is off in a test"));
    els.exportBtn.title = "";
    els.exportBtn.disabled = true;
    return;
  }
  els.exportBtn.insertAdjacentHTML("beforeend", svg(DOWNLOAD, "glyph"));
  els.exportBtn.append(s.fulfillable === undefined ? t("Export") : t("Export {n}", { n: NUMBER.format(n) }));
  els.exportBtn.title = s.fulfillable === undefined ? "" : t("Export {orders}", { orders: orderCount(n) });
  els.exportBtn.disabled = !(state.bridge && state.bridge.exportEnabled && n > 0);
}

// What the filter bar and the table area hold on each tab.
function renderTab() {
  const skus = onSkus();
  for (const id of ["filters-anchor", "views-anchor", "columns-anchor"]) document.getElementById(id).hidden = skus;
  els.copySkus.hidden = !skus;
  els.stockShow.hidden = !inTest() || !state.stockHidden;
  els.copySkus.disabled = !clientList().length;
  els.skuNote.hidden = !skus || !state.chips.some((c) => c.kind !== "status");
}

function renderStates() {
  if (onSkus()) {
    renderSkuStates();
    return;
  }
  els.skuTable.hidden = true;
  els.noMatchTitle.textContent = t("No orders match");
  const none = state.records.length === 0;
  const noMatch = !none && state.view.length === 0;
  // A run that has been emptied by removals is not one that never ran.
  const emptied = none && Boolean(state.bridge && state.bridge.analysed);
  els.emptyTitle.textContent = emptied ? t("No orders left") : t("Nothing analysed yet");
  els.emptyText.textContent = emptied
    ? t("Every order was removed from this run. Undo brings back the last removal.")
    : t("Load the orders and stock files in Setup, then run the analysis. Every order it finds lands here.");
  els.empty.hidden = !none;
  els.noMatch.hidden = !noMatch;
  if (noMatch) els.noMatchText.textContent = filterSentence();
  els.table.hidden = none || noMatch;
  els.search.disabled = none;
  els.viewsButton.disabled = none;
}

function renderSkuStates() {
  const none = skuRows().length === 0;
  const noMatch = !none && shownSkus().length === 0;
  els.table.hidden = true;
  els.empty.hidden = !none;
  els.emptyTitle.textContent = t("No SKU is blocking an order");
  els.emptyText.textContent = unlistedNote();
  els.noMatch.hidden = !noMatch;
  els.noMatchTitle.textContent = t("No SKUs match");
  if (noMatch) {
    const query = els.search.value.trim();
    els.noMatchText.textContent = (state.prefix ? t("search starts with “{query}”", { query }) : t("search is “{query}”", { query })) + ".";
  }
  els.skuTable.hidden = none || noMatch;
  els.search.disabled = false;
  if (!els.skuTable.hidden) renderSkuTable();
}

// --- the Filters menu: tick as many as you like, the menu stays up ----------

const FILTER_SECTIONS = [
  { kind: "courier", title: () => t("Courier") },
  { kind: "tag", title: () => t("Tags") },
  { kind: "flag", title: () => t("Flags") },
];

function menuToggle(kind, value, label, checked, hint, act) {
  const button = el("button", "menu-item");
  button.type = "button";
  button.dataset.kind = kind;
  button.dataset.value = value;
  button.setAttribute("role", "menuitemcheckbox");
  button.setAttribute("aria-checked", String(checked));
  button.innerHTML = svg(CHECK, "check");
  button.append(document.createTextNode(label));
  if (hint !== "") button.append(el("span", "menu-hint", hint));
  button.addEventListener("click", () => {
    const top = els.menu.scrollTop;
    act();
    filterChanged();
    renderMenu();
    els.menu.scrollTop = top;
    const again = [...els.menu.querySelectorAll(".menu-item")].find(
      (b) => b.dataset.kind === kind && b.dataset.value === value);
    if (again) again.focus();
  });
  return button;
}

function renderMenu() {
  els.menu.textContent = "";
  for (const section of FILTER_SECTIONS) {
    els.menu.append(el("div", "menu-group", section.title()));
    const items = filterItems(section.kind);
    if (!items.length && section.kind === "tag") els.menu.append(el("div", "menu-note", t("No tags on these orders")));
    for (const item of items) {
      els.menu.append(menuToggle(item.kind, item.value, chipValue(item), hasChip(item),
        NUMBER.format(item.count), () => toggleChip({ kind: item.kind, value: item.value })));
    }
  }
  els.menu.append(el("div", "menu-separator"), menuToggle("prefix", "prefix", t("Starts with"), state.prefix, "",
    () => { state.prefix = !state.prefix; }));
}

function openMenu() {
  closeViewMenus();
  renderMenu();
  els.menu.hidden = false;
  els.menu.scrollTop = 0;
  els.filtersButton.setAttribute("aria-expanded", "true");
  const first = els.menu.querySelector(".menu-item");
  if (first) first.focus({ preventScroll: true });
}

function closeMenu() {
  els.menu.hidden = true;
  els.filtersButton.setAttribute("aria-expanded", "false");
}

// --- saved views: a name for the filters in force, kept per client -----------

// Status "" and empty lists are "not filtered on".
function currentView(name) {
  const of = (kind) => state.chips.filter((c) => c.kind === kind).map((c) => c.value);
  return { name, status: statusFilter(), courier: of("courier"), tag: of("tag"), flag: of("flag") };
}

function applyView(view) {
  state.chips = [];
  state.query = "";
  els.search.value = "";
  setStatusFilter(view.status);
  for (const kind of ["courier", "tag", "flag"]) {
    for (const value of view[kind] || []) {
      // A flag this build doesn't know is dropped rather than breaking the list.
      if (kind === "flag" && !FLAGS.some((f) => f.value === value)) continue;
      state.chips.push({ kind, value });
    }
  }
  filterChanged();
}

function renderViewsMenu() {
  const menu = els.viewsMenu;
  menu.textContent = "";
  const views = (state.bridge && state.bridge.views) || [];
  if (!views.length) {
    menu.append(el("div", "menu-note", t("No saved views yet. Filter the orders, then press Save as view.")));
    return;
  }
  for (const view of views) {
    const row = el("div", "view-row");
    const open = el("button", "menu-item view-apply", view.name);
    open.type = "button";
    open.setAttribute("role", "menuitem");
    open.addEventListener("click", () => {
      closeViewMenus();
      applyView(view);
    });
    const drop = el("button", "chip-remove view-delete");
    drop.type = "button";
    drop.title = t("Delete view {name}", { name: view.name });
    drop.setAttribute("aria-label", drop.title);
    drop.innerHTML = svg(X_MARK, "glyph");
    drop.addEventListener("click", () => state.bridge.deleteView(view.name));
    row.append(open, drop);
    menu.append(row);
  }
}

function openViewsMenu() {
  closeMenu();
  closeViewMenus();
  renderViewsMenu();
  els.viewsMenu.hidden = false;
  els.viewsButton.setAttribute("aria-expanded", "true");
  const first = els.viewsMenu.querySelector(".menu-item");
  if (first) first.focus();
}

function openSaveView() {
  closeMenu();
  closeViewMenus();
  const box = el("form", "popover save-popover");
  box.id = "save-popover";
  const input = el("input", "field");
  input.id = "view-name";
  input.maxLength = 40;
  input.placeholder = t("View name");
  input.setAttribute("aria-label", t("View name"));
  const save = el("button", "btn primary compact", t("Save"));
  save.type = "submit";
  box.append(input, save);
  box.addEventListener("submit", (e) => {
    e.preventDefault();
    const name = input.value.trim();
    if (!name || !state.bridge) return;
    state.bridge.saveView(currentView(name));
    closeViewMenus();
    els.saveView.focus();
  });
  els.saveView.parentElement.appendChild(box);
  els.saveView.setAttribute("aria-expanded", "true");
  input.focus();
}

function closeViewMenus() {
  els.viewsMenu.hidden = true;
  els.viewsButton.setAttribute("aria-expanded", "false");
  const box = document.getElementById("save-popover");
  if (box) box.remove();
  els.saveView.setAttribute("aria-expanded", "false");
}

function renderHeader() {
  els.header.textContent = "";
  const picked = state.view.filter((r) => state.selected.has(r.key)).length;
  const all = picked > 0 && picked === state.view.length;
  for (const col of state.tableCols) {
    const cell = document.createElement("div");
    cell.className = "cell head " + colClass(col.key) + (col.numeric ? " num" : "");
    cell.setAttribute("role", "columnheader");
    if (col.key === "select") {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.tabIndex = -1;
      // With anything checked the box clears; with nothing, it checks all shown.
      box.title = picked > 0 ? t("Clear selection") : t("Select every order shown");
      box.setAttribute("aria-label", box.title);
      box.checked = all;
      box.indeterminate = picked > 0 && !all;
      box.addEventListener("click", () => selectAll(picked === 0));
      cell.appendChild(box);
    } else {
      const sorted = Boolean(state.sort && state.sort.key === col.key);
      cell.dataset.sort = col.key;
      cell.classList.toggle("sorted", sorted);
      cell.setAttribute("aria-sort", sorted ? (state.sort.dir === 1 ? "ascending" : "descending") : "none");
      const s = (state.bridge && state.bridge.summary) || {};
      if (col.key === "value" && s.orders !== undefined && s.value_total === null) cell.classList.add("unmapped");
      const label = document.createElement("span");
      label.textContent = colTitle(col);
      cell.appendChild(label);
      cell.insertAdjacentHTML("beforeend", svg(sorted && state.sort.dir === 1 ? CHEVRON_UP : CHEVRON_DOWN, "caret"));
      cell.addEventListener("click", () => cycleSort(col.key));
    }
    els.header.appendChild(cell);
  }
  if (state.filler) els.header.insertAdjacentHTML("beforeend", '<div class="cell filler" role="presentation">');
}

// A tag chip's text is set in the caption size; ctx keeps the font for the next call.
function chipWidth(ctx, text) {
  ctx.font = cssVar("--type-caption-size") + " " + getComputedStyle(document.body).fontFamily;
  return Math.ceil(ctx.measureText(text).width) + TAG_PAD_PX;
}

function tagsWidth(ctx, tags) {
  return tags.reduce((sum, tag) => sum + chipWidth(ctx, String(tag)) + TAG_GAP_PX, 0);
}

// The chips that fit the column, then "+N"; the cell's tooltip lists them all.
function fillTags(cell, tags) {
  const ctx = measureColumns.ctx;
  cell.title = tags.join(", ");
  let used = 0;
  let shown = 0;
  while (shown < tags.length) {
    const rest = tags.length - shown - 1;
    const more = rest ? chipWidth(ctx, "+" + rest) : 0;
    const next = chipWidth(ctx, tags[shown]) + TAG_GAP_PX;
    if (used + next + more > state.tagsRoom) break;
    used += next;
    shown += 1;
  }
  for (const tag of tags.slice(0, shown)) cell.append(el("span", "tag", tag));
  if (!shown) {
    // Even one is too wide: cut that one, keep the count readable.
    const first = el("span", "tag clip", tags[0]);
    const more = tags.length > 1 ? chipWidth(ctx, "+" + (tags.length - 1)) : 0;
    first.style.maxWidth = Math.max(0, state.tagsRoom - more - TAG_GAP_PX) + "px";
    cell.append(first);
    shown = 1;
  }
  if (shown < tags.length) cell.append(el("span", "tag-more", "+" + NUMBER.format(tags.length - shown)));
}

function measureColumns() {
  measureColumns.ctx = measureColumns.ctx || document.createElement("canvas").getContext("2d");
  const ctx = measureColumns.ctx;
  const cols = [SELECT_COLUMN].concat(visibleColumns());
  const body = getComputedStyle(document.body);
  const sans = body.fontSize + " " + body.fontFamily;
  const mono = body.fontSize + " " + cssVar("--font-family-mono");
  const caption = cssVar("--type-caption-size") + " " + body.fontFamily;
  const widths = cols.map((col) => {
    if (col.key === "select" || col.stretch) return col.width || 0;
    ctx.font = "700 " + caption;
    let widest = ctx.measureText(colTitle(col)).width + 14; // + the sort caret
    if (col.key === "status") {
      widest = Math.max(widest, ctx.measureText(t("Ready")).width + 18); // badge padding + edge
    } else if (col.key === "internal_tags") {
      for (const r of state.records) widest = Math.max(widest, tagsWidth(ctx, r.o.Tag_List || []));
    } else {
      ctx.font = (col.key === "order" || col.key === "compared" ? "700 " : "") + (col.mono ? mono : sans);
      for (const r of state.records) {
        const tick = col.key === "order" && r.o._checked ? TICK_PX : 0;
        widest = Math.max(widest, ctx.measureText(col.text(r.o) || DASH).width + tick);
      }
    }
    let width = Math.max(col.width, Math.ceil(widest + CELL_PAD_PX));
    // The partly shipped mark sits beside the status badge.
    if (col.key === "status" && state.records.some((rec) => shippedMark(rec.o))) width += PART_MARK_PX;
    return col.maxWidth ? Math.min(col.maxWidth, width) : width;
  });
  const tagsAt = cols.findIndex((c) => c.key === "internal_tags");
  state.tagsRoom = tagsAt < 0 ? 0 : widths[tagsAt] - CELL_PAD_PX;
  const fixed = widths.reduce((a, b) => a + b, 0);
  const stretch = cols.some((c) => c.stretch);
  const customerMin = stretch ? Math.max(140, TABLE_MIN_PX - fixed) : 0;
  const template = cols.map((col, i) => (col.stretch ? "minmax(" + customerMin + "px, 1fr)" : widths[i] + "px"));
  // Customer hidden: an empty track takes the growth, so no column stretches.
  if (!stretch) template.push("minmax(0, 1fr)");
  state.tableCols = cols;
  state.filler = !stretch;
  els.table.style.setProperty("--cols", template.join(" "));
  els.table.style.setProperty("--table-min", fixed + customerMin + "px");
}

// Whole rows only: the table is as tall as the rows that fit, and whatever is
// left over stays page surface below it (9.15).
// ponytail: a horizontal scrollbar (page < 812px) eats into the last row; that
// state is unreachable at 1366, so it is not compensated for.
function layout() {
  const narrow = els.tableArea.clientWidth < SLOT_NARROW_PX;
  if (narrow !== state.narrow) {
    state.narrow = narrow;
    if (!narrow) state.paneForced = false;
    renderSlot();
  }
  state.rowH = (parseFloat(cssVar("--row-height")) || 28) + ROW_EXTRA_PX;
  els.table.style.setProperty("--results-row-height", state.rowH + "px");
  const rows = Math.max(0, Math.floor((els.tableArea.clientHeight - HEADER_PX) / state.rowH));
  state.visible = rows;
  els.scroller.style.height = HEADER_PX + rows * state.rowH + "px";
  els.rows.style.height = state.view.length * state.rowH + "px";
  els.table.dataset.visibleRows = String(Math.min(rows, state.view.length));
}

function refreshColumns() {
  const empty = (col) => state.records.every((r) => {
    const t = col.text(r.o);
    return t === "" || t === DASH;
  });
  state.emptyKeys = new Set(allColumns().filter(empty).map((c) => c.key));
  if (state.sort && !visibleColumns().some((c) => c.key === state.sort.key)) state.sort = null;
  measureColumns();
  render();
}

function slotMode() {
  if (exportOpen()) return "export";
  if (inTest() && !state.stockHidden && !onSkus()) return "test";
  if (onSkus() ? !currentSku() : !state.records.length) return "none";
  return state.paneHidden || (state.narrow && !state.paneForced) ? "rail" : "pane";
}

function renderSlot() {
  const mode = slotMode();
  els.tableArea.dataset.slot = mode;
  els.pane.hidden = mode !== "pane";
  els.exportPanel.hidden = mode !== "export";
  els.testPanel.hidden = mode !== "test";
  els.paneStrip.hidden = mode !== "rail";
  // The column manager is a popover of its own; it only needs a session.
  if (mode === "none" || onSkus()) state.columnsOpen = false;
  els.columnsPanel.hidden = !state.columnsOpen;
  els.columnsButton.disabled = mode === "none";
  els.columnsButton.setAttribute("aria-expanded", String(state.columnsOpen));
  const count = document.createElement("span");
  count.className = "columns-count mono";
  count.textContent = visibleColumns().length + "/" + allColumns().length;
  els.columnsButton.replaceChildren();
  els.columnsButton.insertAdjacentHTML("beforeend", svg(COLUMNS, "glyph"));
  const label = document.createElement("span");
  label.className = "columns-label";
  label.textContent = t("Columns") + " ";
  els.columnsButton.title = t("Columns");
  els.columnsButton.append(label, count);
  if (mode === "export") renderExportPanel();
  if (mode === "test") renderTestPanel();
  if (mode === "pane") {
    if (onSkus()) renderSkuPane();
    else renderPane();
  }
  if (state.columnsOpen) renderColumnsPanel();
}

// The bridge hands `columns` over as a QVariantMap, which reaches JS with its keys
// sorted; the local literal keeps insertion order. Compare the values positionally
// so the page's own write does not read back as a change and re-render twice.
function columnsKey(c) {
  return JSON.stringify([c.order || null, c.visible || null, Boolean(c.auto_hide_empty), c.extras || []]);
}

function onColumns() {
  const next = state.bridge.columns || {};
  if (columnsKey(next) === columnsKey(state.columnSettings)) return;
  state.columnSettings = Object.assign({ order: null, visible: null, auto_hide_empty: false, extras: [] }, next);
  refreshColumns();
}

function renderRows() {
  const start = Math.floor(els.scroller.scrollTop / state.rowH);
  const first = Math.max(0, start - OVERSCAN);
  const last = Math.min(state.view.length, start + state.visible + OVERSCAN);
  const frag = document.createDocumentFragment();
  for (let i = first; i < last; i++) frag.appendChild(rowElement(state.view[i], i));
  els.rows.replaceChildren(frag);
}

function rowElement(record, index) {
  const row = document.createElement("div");
  const selected = state.selected.has(record.key);
  const cursor = state.cursorKey === record.key;
  row.className = "row" + (selected ? " selected" : "") + (cursor ? " cursor" : "");
  row.setAttribute("role", "row");
  row.setAttribute("aria-selected", String(selected));
  if (cursor) row.setAttribute("aria-current", "true");
  row.dataset.order = record.key;
  row.dataset.index = String(index);
  row.style.top = index * state.rowH + "px";
  for (const col of state.tableCols) row.appendChild(cellElement(col, record, selected));
  if (state.filler) row.insertAdjacentHTML("beforeend", '<div class="cell filler" role="presentation">');
  return row;
}

function statusBadge(o) {
  const badge = document.createElement("span");
  badge.className = "badge " + (isFulfillable(o) ? "success" : "danger");
  badge.textContent = statusText(o);
  return badge;
}

function cellElement(col, record, selected) {
  const cell = document.createElement("div");
  cell.className = "cell " + colClass(col.key) + (col.numeric ? " num" : "") + (col.mono ? " mono" : "");
  cell.setAttribute("role", "gridcell");
  if (col.key === "select") {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.tabIndex = -1;
    box.checked = selected;
    box.setAttribute("aria-label", t("Select order {number}", { number: record.key }));
    cell.appendChild(box);
  } else if (col.key === "status") {
    cell.appendChild(statusBadge(record.o));
    const why = shippedMark(record.o);
    if (why) {
      const mark = el("span", "badge warning part-shipped", "!");
      mark.title = why;
      mark.setAttribute("aria-label", why);
      cell.appendChild(mark);
    }
  } else if (col.key === "compared") {
    const was = (trialData().was || {})[record.key];
    if (was) cell.classList.add("was-" + was);
    cell.textContent = comparedText(record.o);
  } else if (col.key === "internal_tags" && (record.o.Tag_List || []).length) {
    fillTags(cell, record.o.Tag_List.map(String));
  } else if (col.key === "repeat" && record.o._repeat === true) {
    const badge = document.createElement("span");
    badge.className = "badge info";
    badge.textContent = t("Repeat");
    cell.appendChild(badge);
  } else {
    const text = col.text(record.o);
    const missing = text === "" || text === DASH;
    cell.textContent = missing ? DASH : text;
    cell.classList.toggle("missing", missing);
    if (col.key === "order" && record.o._checked) {
      const tick = el("span", "order-tick");
      tick.title = t("Checked");
      tick.setAttribute("aria-label", t("Checked"));
      tick.innerHTML = svg(CHECK, "glyph");
      cell.appendChild(tick);
    }
  }
  return cell;
}

// --- interaction ----------------------------------------------------------------

function cycleSort(key) {
  if (!state.sort || state.sort.key !== key) state.sort = { key: key, dir: 1 };
  else if (state.sort.dir === 1) state.sort = { key: key, dir: -1 };
  else state.sort = null;
  render();
}

function selectAll(on) {
  state.selected = on ? new Set(state.view.map((r) => r.key)) : new Set();
  render();
}

function selectRange(fromKey, toKey, additive) {
  const keys = state.view.map((r) => r.key);
  const a = keys.indexOf(fromKey);
  const b = keys.indexOf(toKey);
  if (a < 0 || b < 0) return;
  if (!additive) state.selected = new Set();
  for (let i = Math.min(a, b); i <= Math.max(a, b); i++) state.selected.add(keys[i]);
}

// Find an order asks for one row. Applied after the current update is through,
// so the new session's orders and its view reset are already in.
function queueFocusOrder() {
  setTimeout(applyFocusOrder, 0);
}

function applyFocusOrder() {
  const wanted = (state.bridge && state.bridge.focusOrder) || {};
  if (!wanted.seq || wanted.seq === state.focusSeq) return;
  if (!state.records.some((r) => r.key === wanted.number)) return; // its orders are still coming
  state.focusSeq = wanted.seq;
  // Another tab, a filter or a search must not hide the order that was asked for.
  state.tab = "orders";
  clearFilters();
  moveCursor(wanted.number);
  render();
  scrollIntoView(state.view.findIndex((r) => r.key === wanted.number));
  renderRows();
  els.table.focus({ preventScroll: true });
}

// The cursor is the one order the pane shows. Asking for an order brings a
// pane the operator hid back; a pane folded because the page is narrow stays.
function moveCursor(key) {
  state.cursorKey = key;
  state.anchorKey = key;
  state.paneHidden = false;
}

function onRowClick(event) {
  const row = event.target.closest(".row");
  if (!row || !row.dataset.order) return;
  const key = row.dataset.order;
  const ctrl = event.ctrlKey || event.metaKey;
  if (event.shiftKey && state.anchorKey !== null) {
    selectRange(state.anchorKey, key, ctrl);
    state.cursorKey = key; // the range's moving end, so Shift+arrow carries on from it
    state.paneHidden = false;
  } else if (ctrl || event.target.closest(".cell.col-select")) {
    // The whole select cell, not just its 16px box: a near miss must not move the cursor.
    if (state.selected.has(key)) state.selected.delete(key);
    else state.selected.add(key);
    state.anchorKey = key;
  } else {
    moveCursor(key);
  }
  els.table.focus({ preventScroll: true });
  render();
  // The selection bar under the table may have taken the last row's place.
  if (row.dataset.index !== undefined) {
    scrollIntoView(Number(row.dataset.index));
    renderRows();
  }
}

// The list as it stands, which the panel beside the shop walks.
function walkList() {
  return state.view.map((r) => r.key);
}

function openInShop(order) {
  if (state.bridge) state.bridge.openInShop(order, walkList());
}

function onRowMenu(event) {
  const row = event.target.closest(".row");
  if (!row || !row.dataset.order) return;
  event.preventDefault();
  const record = state.view[Number(row.dataset.index)];
  if (!record || !record.o._open) return;
  moveCursor(record.key);
  render();
  closeRowMenu();
  const menu = el("div", "menu row-menu");
  menu.id = "row-menu";
  menu.setAttribute("role", "menu");
  const item = el("button", "menu-item", t("Open in shop"));
  item.type = "button";
  item.setAttribute("role", "menuitem");
  item.addEventListener("click", () => {
    closeRowMenu();
    openInShop(record.key);
  });
  menu.append(item);
  menu.style.left = Math.min(event.clientX, window.innerWidth - MENU_WIDTH) + "px";
  menu.style.top = Math.min(event.clientY, window.innerHeight - 48) + "px";
  menu.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    closeRowMenu();
    els.table.focus();
  });
  document.body.append(menu);
  item.focus();
}

function closeRowMenu() {
  const menu = document.getElementById("row-menu");
  if (menu) menu.remove();
}

function scrollIntoView(index) {
  const top = index * state.rowH;
  const s = els.scroller;
  if (top < s.scrollTop) s.scrollTop = top;
  else if (top + state.rowH > s.scrollTop + state.visible * state.rowH) {
    s.scrollTop = top + state.rowH - state.visible * state.rowH;
  }
}

function onTableKey(event) {
  const ctrl = event.ctrlKey || event.metaKey;
  if (ctrl && event.key.toLowerCase() === "a") {
    event.preventDefault();
    selectAll(true);
    return;
  }
  if (event.key === "Escape") {
    // Innermost first: the checked orders, then the cursor.
    if (state.selected.size) {
      state.selected = new Set();
    } else {
      state.cursorKey = null;
      state.anchorKey = null;
    }
    render();
    return;
  }
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
  event.preventDefault();
  if (!state.view.length) return;
  const keys = state.view.map((r) => r.key);
  const from = state.cursorKey !== null ? state.cursorKey : state.anchorKey;
  const at = from === null ? -1 : keys.indexOf(from);
  const next = Math.min(keys.length - 1, Math.max(0, at + (event.key === "ArrowDown" ? 1 : -1)));
  if (event.shiftKey) {
    // The anchor stays and the range re-spans to the cursor, so reversing shrinks.
    const anchor = state.anchorKey !== null ? state.anchorKey : keys[Math.max(0, at)];
    selectRange(anchor, keys[next], false);
    state.anchorKey = anchor;
    state.cursorKey = keys[next];
    state.paneHidden = false;
  } else {
    moveCursor(keys[next]);
  }
  scrollIntoView(next);
  render();
}

function clearFilters() {
  state.query = "";
  els.search.value = "";
  // The Short SKUs tab follows only the search: the order filters stay.
  if (!onSkus()) state.chips = [];
  filterChanged();
}

// A different session is opening (bridge.sessionEpoch): nothing of the last
// one's view may carry over. Column choices stay; they are saved settings.
function resetView() {
  state.query = "";
  els.search.value = "";
  state.chips = [];
  state.sort = null;
  state.selected = new Set();
  state.anchorKey = null;
  state.cursorKey = null;
  state.paneHidden = false;
  state.paneForced = false;
  state.tab = "orders";
  state.sku = null;
  state.stockHidden = false;
  closeMenu();
  closeViewMenus();
  closeBulkPopover();
  closePaneMenus(false);
  state.add = null;
  closeColumnsPanel(false);
  closeRowMenu();
  els.scroller.scrollTop = 0;
  render();
}

// --- bridge ---------------------------------------------------------------------

function onOrders() {
  const orders = state.bridge.orders || [];
  closeBulkPopover(); // what it said was true of the orders it was opened on
  state.records = orders.map((o, index) => ({
    o: o, index: index, key: str(o.Order_Number), hay: searchText(o), fields: searchFields(o),
  }));
  state.add = null; // what the box said about stock is out of date
  // A SKU that stopped blocking takes its "Show in orders" filter with it.
  state.chips = state.chips.filter((c) => c.kind !== "short" || skuRow(c.value));
  renderChecks(); // a session opened before the page connected
  refreshColumns();
  queueFocusOrder();
}

function onTheme() {
  els.themeVars.textContent = state.bridge.themeCss;
  // Density moves the type scale and the row height: re-measure, re-lay.
  measureColumns();
  render();
  // Two frames: the first callback runs before this frame is painted.
  requestAnimationFrame(() => requestAnimationFrame(() => state.bridge.themeApplied()));
}

function bind() {
  const ids = {
    results: "results", checks: "checks", statusSeg: "status-seg", checksMark: "checks-mark", filtersButton: "filters-button", search: "search", chips: "chips", menu: "filter-menu",
    chipRow: "chiprow", viewsButton: "views-button", viewsMenu: "views-menu", saveView: "save-view",
    clearAll: "clear-all", count: "count", screenMenu: "screen-menu", exportBtn: "export",
    tableArea: "table-area", table: "table", scroller: "scroller", header: "header", rows: "rows",
    empty: "results-empty", emptyTitle: "empty-title", emptyText: "empty-text", noMatch: "results-no-match", noMatchClear: "no-match-clear", noMatchText: "no-match-text",
    themeVars: "theme-vars",
    columnsButton: "columns-button", pane: "pane", paneStrip: "pane-strip",
    paneShow: "pane-show", columnsPanel: "columns-panel",
    selectionBar: "selection-bar", selectionCount: "selection-count",
    selectionMark: "selection-mark",
    selectionHold: "selection-hold", selectionTag: "selection-tag", selectionExport: "selection-export",
    selectionRemove: "selection-remove", selectionExclude: "selection-exclude", selectionClear: "selection-clear",
    selectionMenu: "selection-menu",
    exportPanel: "export-panel", testPanel: "test-panel", stockShow: "stock-show",
    skuTable: "sku-table", skuNote: "sku-note", copySkus: "copy-skus", noMatchTitle: "no-match-title",
    toast: "toast", toastText: "toast-text", toastBadge: "toast-badge",
    toastUndo: "toast-undo", toastDismiss: "toast-dismiss",
  };
  for (const name of Object.keys(ids)) els[name] = document.getElementById(ids[name]);

  els.search.addEventListener("input", () => {
    state.query = els.search.value.trim().toLowerCase();
    filterChanged();
  });
  els.filtersButton.addEventListener("click", () => (els.menu.hidden ? openMenu() : closeMenu()));
  // On the document: a click on a section heading leaves focus outside the menu.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || els.menu.hidden) return;
    e.stopPropagation();
    closeMenu();
    els.filtersButton.focus();
  }, true);
  els.viewsButton.addEventListener("click", () => (els.viewsMenu.hidden ? openViewsMenu() : closeViewMenus()));
  els.saveView.addEventListener("click", () =>
    document.getElementById("save-popover") ? closeViewMenus() : openSaveView());
  for (const [anchor, button] of [["views-anchor", els.viewsButton], ["save-anchor", els.saveView]]) {
    document.getElementById(anchor).addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      closeViewMenus();
      button.focus();
    });
  }
  document.addEventListener("mousedown", (e) => {
    // The menu redraws itself on a tick, so a target can be gone by now:
    // composedPath still names the anchor it was in.
    const anchor = document.getElementById("filters-anchor");
    if (!els.menu.hidden && !e.composedPath().includes(anchor)) closeMenu();
    if (!e.target.closest("#views-anchor, #save-anchor")) closeViewMenus();
    if (!e.target.closest("#row-menu")) closeRowMenu();
  });
  els.clearAll.addEventListener("click", clearFilters);
  els.noMatchClear.addEventListener("click", clearFilters);
  els.screenMenu.addEventListener("click", () => state.bridge && state.bridge.openScreenMenu());
  els.exportBtn.addEventListener("click", () => state.bridge && state.bridge.openExport());
  els.rows.addEventListener("click", onRowClick);
  els.rows.addEventListener("contextmenu", onRowMenu);
  els.table.addEventListener("keydown", onTableKey);
  els.scroller.addEventListener("scroll", renderRows);
  new ResizeObserver(() => {
    layout();
    renderRows();
  }).observe(els.tableArea);
  bindPane();
  bindSkus();
  bindExport();
  bindTest();
  bindColumns();
  bindSelectionBar();
  bindToast();
}

bind();
render();
// Columns are measured on a canvas, which needs the real face: measure again
// once Inter has loaded, or widths from the fallback font would stick.
document.fonts.ready.then(() => {
  measureColumns();
  render();
});

new QWebChannel(qt.webChannelTransport, function (channel) {
  const bridge = channel.objects.results;
  applyStrings(bridge);
  state.bridge = bridge;
  els.themeVars.textContent = bridge.themeCss;
  bridge.themeCssChanged.connect(onTheme);
  bridge.ordersChanged.connect(onOrders);
  bridge.viewsChanged.connect(() => {
    if (!els.viewsMenu.hidden) renderViewsMenu();
  });
  bridge.catalogChanged.connect(onCatalog);
  bridge.summaryChanged.connect(() => {
    renderChecks();
    renderExport();
    renderHeader();
  });
  bridge.exportEnabledChanged.connect(renderExport);
  bridge.focusSearchRequested.connect(() => {
    closeMenu();
    closeViewMenus();
    els.search.focus();
  });
  bridge.columnsChanged.connect(onColumns);
  bridge.exportPanelChanged.connect(onExportPanel);
  bridge.trialChanged.connect(onTrial);
  bridge.sessionEpochChanged.connect(resetView);
  bridge.focusOrderChanged.connect(queueFocusOrder);
  bridge.toastRaised.connect((text, undoable) => raiseToast(text, undoable));
  bridge.undoAvailableChanged.connect(updateToastUndo);
  state.columnSettings = Object.assign(state.columnSettings, bridge.columns || {});
  onOrders();
  onExportPanel(); // opened before the page connected
  onTrial();
  window.resultsBridge = bridge;
  reportPaints(bridge);
  document.documentElement.dataset.bridge = "ready";
});
