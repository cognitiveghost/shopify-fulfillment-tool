// The "Short SKUs" tab: the SKUs that keep orders blocked, what to ask the
// client for, and the orders behind each one. Read only. The rows are Python's
// (shopify_tool/short_skus.py, bridge.skus); the tab follows the search field
// and not the order filters.
"use strict";

// Every row Python sent, or null when the session has no stock numbers.
function skuRows() {
  const skus = state.bridge && state.bridge.skus;
  return (skus && skus.rows) || null;
}

function skuRow(sku) {
  return (skuRows() || []).find((r) => r.sku === sku) || null;
}

// The orders held over SKUs the stock file doesn't list, as one sentence, or "".
function unlistedNote() {
  const u = state.bridge && state.bridge.skus && state.bridge.skus.unlisted;
  if (!u) return "";
  return tn("{n} order is blocked by SKUs that aren't in the stock file: {skus}. They aren't in this list.",
    "{n} orders are blocked by SKUs that aren't in the stock file: {skus}. They aren't in this list.",
    u.orders, { n: NUMBER.format(u.orders), skus: u.skus.join(", ") });
}

function onSkus() {
  return state.tab === "skus";
}

function shownSkus() {
  const rows = skuRows() || [];
  if (!state.query) return rows;
  return rows.filter((r) => {
    const parts = [r.sku, r.product];
    for (const o of r.orders) {
      const number = str(o.number);
      parts.push(number, number.replace(/^#/, ""), o.customer);
    }
    return parts.some((p) => {
      const text = str(p).toLowerCase();
      return state.prefix ? text.startsWith(state.query) : text.includes(state.query);
    });
  });
}

// The row the pane shows: the clicked one while it is listed, else the first.
function currentSku() {
  const rows = shownSkus();
  return rows.find((r) => r.sku === state.sku) || rows[0] || null;
}

function openSkuTab() {
  state.tab = "skus";
  // Nothing checked may stay out of sight: a bulk action would still reach it.
  state.selected = new Set();
  closeMenu();
  closeViewMenus();
  closePaneMenus(false);
  state.add = null;
  closeColumnsPanel(false);
  render();
}

// The orders one SKU blocks, on their own.
function showInOrders(sku) {
  state.tab = "orders";
  state.query = "";
  els.search.value = "";
  state.chips = [{ kind: "short", value: sku }];
  state.cursorKey = null;
  state.anchorKey = null;
  filterChanged();
  els.table.focus({ preventScroll: true });
}

// What goes to the client: every SKU that is short, whatever the search shows,
// as SKU, product and quantity with tabs, so it pastes into a sheet.
function clientList() {
  const clean = (v) => str(v).replace(/\s+/g, " ").trim();
  return (skuRows() || []).filter((r) => r.short > 0)
    .map((r) => [clean(r.sku), clean(r.product), r.short].join("\t"));
}

function copyClientList() {
  const lines = clientList();
  if (!lines.length || !state.bridge) return;
  state.bridge.copyText(lines.join("\n"));
  raiseToast(tn("Copied {n} SKU", "Copied {n} SKUs", lines.length, { n: NUMBER.format(lines.length) }), false);
}

const SKU_COLUMNS = [
  { key: "sku", title: () => t("SKU"), cls: "mono sku-code" },
  { key: "product", title: () => t("Product"), cls: "" },
  { key: "ordered", title: () => t("Ordered"), cls: "num" },
  { key: "stock", title: () => t("In stock"), cls: "num" },
  { key: "short", title: () => t("Short"), cls: "num sku-short" },
  { key: "blocked", title: () => t("Orders blocked"), cls: "num" },
  { key: "only", title: () => t("Only this missing"), cls: "num sku-only" },
];

function skuCells(row, values) {
  for (const col of SKU_COLUMNS) {
    const cell = el("div", ("cell " + col.cls).trim(), values(col));
    cell.setAttribute("role", "gridcell");
    cell.title = cell.textContent;
    row.append(cell);
  }
  return row;
}

function renderSkuTable() {
  const head = skuCells(el("div", "sku-row sku-head"), (col) => col.title());
  head.setAttribute("role", "row");
  const current = currentSku();
  const rows = shownSkus().map((r) => {
    const selected = current !== null && r.sku === current.sku;
    const row = skuCells(el("div", "sku-row" + (selected ? " cursor" : "")),
      (col) => (typeof r[col.key] === "number" ? NUMBER.format(r[col.key]) : r[col.key] || DASH));
    row.setAttribute("role", "row");
    row.setAttribute("aria-selected", String(selected));
    row.dataset.sku = r.sku;
    row.addEventListener("click", () => {
      pickSku(r.sku);
      els.skuTable.focus({ preventScroll: true });
    });
    return row;
  });
  const top = els.skuTable.scrollTop;
  const note = unlistedNote();
  const top_ = note ? [el("p", "sku-unlisted", note), head] : [head];
  els.skuTable.replaceChildren(...top_, ...rows);
  els.skuTable.scrollTop = top;
}

function pickSku(sku) {
  state.sku = sku;
  state.paneHidden = false;
  render();
}

function onSkuKey(event) {
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
  event.preventDefault();
  const rows = shownSkus();
  if (!rows.length) return;
  const at = rows.findIndex((r) => r.sku === currentSku().sku);
  const next = Math.min(rows.length - 1, Math.max(0, at + (event.key === "ArrowDown" ? 1 : -1)));
  pickSku(rows[next].sku);
  const row = els.skuTable.querySelectorAll(".sku-row:not(.sku-head)")[next];
  row.scrollIntoView({ block: "nearest" });
}

function skuSentence(r) {
  const parts = [];
  const others = r.blocked - r.only;
  if (!r.only) {
    parts.push(t("Every order it blocks has another problem too."));
  } else {
    parts.push(tn("Only this is missing in {n} order.", "Only this is missing in {n} orders.",
      r.only, { n: NUMBER.format(r.only) }));
    if (others) {
      parts.push(tn("{n} more order has another problem too.", "{n} more orders have another problem too.",
        others, { n: NUMBER.format(others) }));
    }
  }
  if (!r.short) parts.push(t("The stock file has as many as were ordered, but not enough was left for these orders."));
  return parts.join(" ");
}

function renderSkuPane() {
  const pane = els.pane;
  const r = currentSku();
  pane.textContent = "";
  const head = el("div", "pane-head");
  const title = el("span", "pane-title");
  title.append(el("span", "pane-order", r ? r.sku : ""));
  head.append(title);
  if (r && r.short) head.append(el("span", "badge danger", t("Short {n}", { n: NUMBER.format(r.short) })));
  const hide = paneButton("ghost icon compact", undefined, t("Hide detail"));
  hide.id = "pane-hide";
  hide.innerHTML = svg(CHEVRON_RIGHT, "glyph");
  hide.addEventListener("click", hidePane);
  head.append(hide);
  pane.append(head);
  if (!r) return;

  const body = el("div", "pane-body");
  if (r.product) body.append(el("p", "sku-product", r.product));
  body.append(el("p", "sku-sentence", skuSentence(r)));
  body.append(el("div", "pane-numbers",
    tn("{n} blocked order", "{n} blocked orders", r.blocked, { n: NUMBER.format(r.blocked) })));
  const list = el("ul", "sku-orders");
  for (const o of r.orders) {
    const item = el("li");
    item.append(el("span", "sku-order", str(o.number)), el("span", "sku-customer", o.customer),
      el("span", "sku-quantity", "×" + NUMBER.format(o.quantity)));
    list.append(item);
  }
  body.append(list);
  pane.append(body);

  const foot = el("div", "pane-actions");
  const show = paneButton("secondary compact", t("Show in orders"));
  show.id = "show-in-orders";
  show.addEventListener("click", () => showInOrders(r.sku));
  foot.append(show);
  pane.append(foot);
}

function bindSkus() {
  els.copySkus.addEventListener("click", copyClientList);
  els.skuTable.addEventListener("keydown", onSkuKey);
}
