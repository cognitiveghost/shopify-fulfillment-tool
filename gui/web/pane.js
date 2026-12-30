// The order detail pane (phase 2 spec section 5.9): the cursor order's
// header, verdict, lines, Add product, tags, notes and footer. One order,
// never the checked set. No optimistic updates: it changes when `orders`
// comes back.
"use strict";

const CHEVRON_RIGHT = "m9 18 6-6-6-6";
const CHEVRON_LEFT = "m15 18-6-6 6-6";
// Lucide copy, as one path.
const COPY = "M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2zM4 16a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2";
const COPIED_MS = 1500;
const MENU_WIDTH = 220;
let paneMenuOpener = null;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function paneButton(cls, text, label) {
  const b = el("button", "btn " + cls, text);
  b.type = "button";
  if (label) {
    b.setAttribute("aria-label", label);
    b.title = label;
  }
  return b;
}

function problemSentence(p) {
  if (p.code === "short") {
    return t("There were {have} units of {sku} left for this order, and it wants {need}.",
      { have: NUMBER.format(p.have), sku: p.sku, need: NUMBER.format(p.need) });
  }
  if (p.code === "out_of_stock") return t("{sku} had none left.", { sku: p.sku });
  if (p.code === "invalid_quantity") return t("{sku} has no valid quantity in the orders file.", { sku: p.sku });
  if (p.code === "no_sku") {
    return tn("{n} line has no SKU, so no stock can be matched to it.",
      "{n} lines have no SKU, so no stock can be matched to them.", p.lines);
  }
  if (p.code === "rule_hold") return t("Rule “{rule}” held this order.", { rule: p.rule });
  const text = str(p.text).trim();
  return /[.!?]$/.test(text) ? text : text + ".";
}

// One template per reason code, with the run's numbers in it (§6.3). The copy
// is drawn in the PC's language; the reason codes themselves are not (paneCodes).
function verdictCopy(o) {
  const v = o.Verdict || { state: "ready", by_hand: false, problems: [] };
  const lines = o.lines || [];
  const n = lines.length;
  const sentences = (v.problems || []).map(problemSentence).join(" ");
  if (v.state === "ready") {
    const opening = n === 1
      ? t("Its one line is in stock and reserved for this order.")
      : t("All {n} lines are in stock and reserved for this order.", { n: NUMBER.format(n) });
    const units = unitCount(num(o.Units) || 0);
    const parcel = num(o.Total_Price) === null
      ? t("One parcel, {units}.", { units })
      : t("One parcel, {units}, {amount}.", { units, amount: fmtMoney(o.Total_Price) });
    return { role: "success", title: t("Ships complete"), source: "",
      text: [opening, parcel, t("Nothing is waiting on anyone.")].join(" ") };
  }
  // Stock is all that is wrong: one line a short SKU, and nothing to read besides.
  if (v.state === "short") {
    const missing = shortages(o);
    if (missing.length) {
      const title = missing.map((s) => t("Short {n} of {sku}", { n: NUMBER.format(s.n), sku: s.sku })).join("\n");
      return { role: "danger", source: "", text: "", title };
    }
    // Edited since the run: what it was short of is no longer asked for.
    return { role: "warning", title: t("On hold"), source: "",
      text: t("Nothing in this order is short now. It stays blocked until someone marks it ready.") };
  }
  if (!v.by_hand && (v.problems || []).some((p) => p.code === "rule_hold")) {
    return { role: "warning", title: t("Held by a rule"), source: "run",
      text: [sentences, t("Change the rule, or mark the order ready if it should ship.")].join(" ") };
  }
  if (!v.by_hand) return { role: "warning", title: t("Fix the data before this ships"), text: sentences, source: "run" };
  if (isFulfillable(o)) {
    return { role: "warning", title: t("Marked ready by hand"), source: "hand",
      text: t("The run could not ship it. {problems} Someone marked it ready anyway.", { problems: sentences }) };
  }
  // Items added after the run carry no run note, so ask the live counts too. A
  // held order draws nothing, so Final_Stock is what it has to fit into.
  const need = new Map();
  for (const line of o.lines || []) need.set(line.SKU, (need.get(line.SKU) || 0) + (num(line.Quantity) || 0));
  const out = [...need.keys()].filter((sku) => {
    const left = num((o.lines || []).find((l) => l.SKU === sku).Final_Stock);
    return left !== null && need.get(sku) > 0 && need.get(sku) > left;
  });
  return { role: "warning", title: t("On hold"), source: "hand",
    text: out.length
      ? t("There isn't enough stock for {skus}. It stays blocked until someone marks it ready.", { skus: out.join(", ") })
      : t("Nothing in this order is short now. It stays blocked until someone marks it ready.") };
}

function paneRecord() {
  if (state.cursorKey === null) return null;
  const index = state.view.findIndex((r) => r.key === state.cursorKey);
  return index < 0 ? null : { o: state.view[index].o, index: index };
}

function renderPane() {
  const pane = els.pane;
  pane.textContent = ""; // also drops any open pane menu
  const hit = paneRecord();

  const head = el("div", "pane-head");
  const title = el("span", "pane-title", hit ? t("Order") + " " : t("Order detail"));
  if (hit) title.append(el("span", "pane-order", str(hit.o.Order_Number)));
  head.append(title);
  if (hit) head.append(copyOrderButton(str(hit.o.Order_Number)));
  if (hit) head.append(statusBadge(hit.o));
  const hide = paneButton("ghost icon compact", undefined, t("Hide detail"));
  hide.id = "pane-hide";
  hide.innerHTML = svg(CHEVRON_RIGHT, "glyph");
  hide.addEventListener("click", hidePane);
  head.append(hide);
  pane.append(head);

  if (!hit) {
    const empty = el("div", "pane-empty");
    empty.id = "pane-empty";
    empty.append(
      el("p", "state-title", t("No order selected")),
      el("p", "state-text", t("Click a row to see whether it can ship and, if it cannot, why. ↑ ↓ moves through the {n} shown.",
        { n: NUMBER.format(state.view.length) })),
    );
    pane.append(empty);
    return;
  }
  const o = hit.o;
  const body = el("div", "pane-body");
  if (state.add && state.add.order !== str(o.Order_Number)) state.add = null;
  body.append(paneMeta(o, hit.index), ...paneShop(o), paneVerdict(o));
  const shipped = paneShipped(o);
  if (shipped) body.append(shipped);
  body.append(paneLines(o), paneAdd(o), paneTags(o), paneNotes(o));
  pane.append(body, paneFooter(o));
}

// The number exactly as shown, for a search box or a mail. The glyph turns
// into a check for a moment: a toast would replace a waiting Undo.
function copyOrderButton(order) {
  const b = paneButton("ghost icon compact", undefined, t("Copy order number"));
  b.id = "pane-copy-order";
  b.innerHTML = svg(COPY, "glyph");
  b.addEventListener("click", () => {
    if (!state.bridge) return;
    state.bridge.copyText(order);
    b.innerHTML = svg(CHECK, "glyph");
    b.title = t("Copied");
    setTimeout(() => {
      b.innerHTML = svg(COPY, "glyph");
      b.title = t("Copy order number");
    }, COPIED_MS);
  });
  return b;
}

function paneVerdict(o) {
  const v = o.Verdict || {};
  const copy = verdictCopy(o);
  const box = el("div", "verdict");
  box.dataset.state = v.state || "ready";
  box.dataset.role = copy.role;
  box.dataset.byHand = String(Boolean(v.by_hand));
  const title = el("div", "verdict-title");
  // The mark: hollow when the run detected it, solid when a person set it.
  if (copy.role !== "danger" || v.state !== "short") title.append(el("span", "mark" + (v.by_hand ? " solid" : "")));
  title.append(document.createTextNode(copy.title));
  box.append(title);
  if (copy.text) box.append(el("p", "verdict-text", copy.text));
  if (copy.source === "run") {
    box.append(el("p", "verdict-source", t("Detected by the run, not set by a person.")));
  } else if (copy.source === "hand") {
    box.append(el("p", "verdict-source", t("Set by a person, not detected by the run.")));
  }
  return box;
}

// What the export says already went: the lines left out of this order, and a
// line only some of whose units were sent.
function paneShipped(o) {
  if (o.Part_Shipped !== true && o.Already_Shipped !== true) return null;
  const box = el("div", "verdict");
  box.id = "pane-shipped";
  box.dataset.role = "warning";
  box.append(el("div", "verdict-title", shippedMark(o)));
  const lines = o.lines || [];
  const gone = lines.filter((l) => l.Already_Shipped === true).map((l) => str(l.SKU) || str(l.Product_Name));
  if (gone.length) {
    box.append(el("p", "verdict-text", t("Already shipped in Shopify, check it was not sent before packing: {items}", { items: gone.join(", ") })));
  }
  const left = lines.map((l) => str(l.Shipped_Before)).find(Boolean);
  if (left) box.append(el("p", "verdict-text", t("Already shipped, left out: {items}", { items: left })));
  const partial = lines.filter((l) => l.Part_Shipped === true).map((l) => str(l.SKU) || str(l.Product_Name));
  if (partial.length) {
    box.append(el("p", "verdict-text", t("Some units already sent: {items}. Check how many in the shop before packing.",
      { items: partial.join(", ") })));
  }
  return box;
}

// The way to the order's own page, and its parcels with the courier's page.
function paneShop(o) {
  const order = str(o.Order_Number);
  const parts = [];
  if (o._open) {
    const open = paneButton("secondary compact", t("Open in shop"));
    open.id = "pane-open-shop";
    open.addEventListener("click", () => openInShop(order));
    parts.push(open);
  }
  for (const parcel of o._tracking || []) {
    const row = el("div", "pane-track");
    row.append(el("span", "pane-courier", str(parcel.courier) || DASH));
    if (parcel.url) {
      const link = el("button", "track-link", str(parcel.tracking));
      link.type = "button";
      link.title = t("Open the courier's tracking page");
      link.addEventListener("click", () =>
        state.bridge && state.bridge.openTracking(order, str(parcel.tracking), walkList()));
      row.append(link);
    } else {
      row.append(el("span", "track-number", str(parcel.tracking)), el("span", "track-none", t("No link")));
    }
    const copy = paneButton("ghost icon compact track-copy", undefined, t("Copy tracking number"));
    copy.innerHTML = svg(COPY, "glyph");
    copy.addEventListener("click", () => state.bridge && state.bridge.copyText(str(parcel.tracking)));
    row.append(copy);
    parts.push(row);
  }
  return parts;
}

// Who the order is for, and where it sits in the list: "‹ 3 of 60 ›".
function paneMeta(o, index) {
  const parts = [o.Customer, o.Destination_Country, o.Shipping_Provider].map((v) => str(v).trim()).filter(Boolean);
  if (ageMs(o.Created_At) !== null) parts.push(t("{age} old", { age: fmtAge(o.Created_At) }));
  if (num(o.Total_Price) !== null) parts.push(fmtMoney(o.Total_Price));
  const row = el("div", "pane-meta");
  row.append(el("span", "pane-who", parts.length ? parts.join(" · ") : DASH));
  const nav = el("span", "pane-nav");
  const step = (by, path, label, id) => {
    const b = paneButton("ghost icon compact", undefined, label);
    b.id = id;
    b.innerHTML = svg(path, "glyph");
    b.disabled = !state.view[index + by];
    b.addEventListener("click", () => {
      moveCursor(state.view[index + by].key);
      scrollIntoView(index + by);
      render();
      const again = document.getElementById(id);
      if (again && !again.disabled) again.focus();
    });
    return b;
  };
  nav.append(
    step(-1, CHEVRON_LEFT, t("Previous order"), "pane-prev"),
    el("span", "pane-position", t("{shown} of {total}", {
      shown: NUMBER.format(index + 1), total: NUMBER.format(state.view.length) })),
    step(1, CHEVRON_RIGHT, t("Next order"), "pane-next"),
  );
  row.append(nav);
  return row;
}

// What the run saw for a short line; stock left for every other.
function stockSentence(o, line) {
  if (o.Verdict && o.Verdict.state === "short") {
    const sku = str(line.SKU);
    const s = shortages(o).find((x) => x.sku === sku);
    if (s) return { short: true, text: t("{n} in stock", { n: NUMBER.format(s.have) }) };
    // "covered" only when the stock left takes it: a line added or raised since
    // the run carries no reason of its own.
    const left = num(line.Final_Stock);
    if (left === null) return null;
    if (line.Short || skuUnits(o, sku) <= left) return { short: false, text: t("covered") };
    return { short: true, text: t("{n} left in stock", { n: NUMBER.format(left) }) };
  }
  if (line.Short) {
    const sku = str(line.SKU);
    // Only the short problem: the SKU may carry another one (a bad quantity) first.
    const p = ((o.Verdict && o.Verdict.problems) || []).find((x) => x.sku === sku && x.code === "short");
    if (p) {
      return { short: true, text: t("{have} of {need} in stock, short {short}", {
        have: NUMBER.format(p.have), need: NUMBER.format(p.need), short: NUMBER.format(p.need - p.have),
      }) };
    }
    return { short: true, text: t("None in stock") };
  }
  const left = num(line.Final_Stock);
  return left === null ? null : { short: false, text: t("{n} left in stock", { n: NUMBER.format(left) }) };
}

// The run writes "1" where the stock file has no lot; that is not a label.
function lotWord(value) {
  const text = str(value).trim();
  return text === "1" ? "" : text;
}

// One caption per lot. A cell read back from disk as text is shown as it is.
function lotTexts(line) {
  const lots = line.Lot_Details;
  if (!lots) return [];
  if (!Array.isArray(lots)) return [str(lots)];
  const real = lots.filter((lot) => lot && typeof lot === "object");
  return real.map((lot) => {
    const parts = [];
    if (lotWord(lot.batch)) parts.push(t("Lot {batch}", { batch: lotWord(lot.batch) }));
    if (lotWord(lot.expiry)) parts.push(t("exp {expiry}", { expiry: lotWord(lot.expiry) }));
    if (parts.length && real.length > 1 && num(lot.qty_allocated) !== null) {
      parts.push("×" + NUMBER.format(lot.qty_allocated));
    }
    return parts.join(" · ");
  }).filter(Boolean);
}

function paneLines(o) {
  const order = str(o.Order_Number);
  const lines = o.lines || [];
  const wrap = el("div", "pane-lines");
  wrap.append(el("div", "pane-numbers", lineCount(lines.length) + " · " + unitCount(num(o.Units) || 0)));
  const box = el("div", "lines");
  lines.forEach((line, index) => {
    const sku = str(line.SKU);
    const row = el("div", "line" + (line.Short ? " short" : ""));
    row.dataset.index = String(index);
    const main = el("div", "line-main");
    const top = el("div", "line-top");
    top.append(el("span", "line-sku", sku || DASH), el("span", "line-qty", "× " + fmtInt(line.Quantity)));
    const under = el("div", "line-under");
    const product = el("span", "line-product", str(line.Product_Name));
    product.title = str(line.Product_Name);
    under.append(product);
    const stock = stockSentence(o, line);
    if (stock) under.append(el("span", "line-stock" + (stock.short ? " short" : ""), stock.text));
    main.append(top, under);
    for (const text of lotTexts(line)) main.append(el("div", "line-lot", text));
    const more = paneButton("ghost icon compact line-menu-button", "⋯", t("Actions for this line"));
    more.addEventListener("click", () => openPaneMenu(more, "line-menu", [
      [t("Remove this line"), () => state.bridge.removeLine(order, index, sku),
        lines.length < 2 ? t("Last line: exclude the order instead") : ""],
      [t("Change quantity…"), () => openQtyMenu(more, order, index, sku, line.Quantity)],
      [t("Copy SKU"), () => state.bridge.copyText(sku)],
    ]));
    row.append(main, more);
    box.append(row);
  });
  wrap.append(box);
  return wrap;
}

function paneTags(o) {
  const order = str(o.Order_Number);
  const box = el("div", "pane-tags");
  for (const tag of (o.Tag_List || []).map(String)) {
    const chip = paneButton("", tag + "  ×", t("Remove tag {tag}", { tag }));
    chip.className = "chip-filter tag-chip";
    chip.dataset.tag = tag;
    chip.addEventListener("click", () => state.bridge && state.bridge.removeOrderTag(order, tag));
    box.append(chip);
  }
  const add = paneButton("ghost compact", t("+ Tag"));
  add.id = "pane-add-tag";
  add.addEventListener("click", () => openTagMenu(add, o));
  box.append(add);
  return box;
}

// --- Add product, inside the pane ------------------------------------------
// state.add is the open box: {order, query, sku, qty, confirmed}. It lives
// there, not in the DOM, because the pane is rebuilt on every render.

const ADD_HITS = 6;

function openAdd(o) {
  state.add = { order: str(o.Order_Number), query: "", sku: "", qty: 1, confirmed: false };
  state.bridge.requestCatalog();
  renderPane();
  document.getElementById("add-search").focus();
}

function closeAdd() {
  state.add = null;
  renderPane();
  const opener = document.getElementById("pane-add-product");
  if (opener) opener.focus();
}

function onCatalog() {
  if (!state.add || !document.getElementById("add-box")) return;
  renderAddHits();
  renderAddFoot();
}

function catalog() {
  return (state.bridge && state.bridge.catalog) || [];
}

function paneAdd(o) {
  if (!state.add) {
    const button = paneButton("secondary compact", t("+ Add product"));
    button.id = "pane-add-product";
    button.addEventListener("click", () => state.bridge && openAdd(o));
    return button;
  }
  const box = el("div", "add-box");
  box.id = "add-box";
  const head = el("div", "add-head");
  const cancel = paneButton("ghost compact", t("Cancel"));
  cancel.id = "add-cancel";
  cancel.addEventListener("click", closeAdd);
  head.append(el("strong", "", t("Add to {order}", { order: state.add.order })), el("span", "spacer"), cancel);
  const input = el("input", "field");
  input.id = "add-search";
  input.value = state.add.query;
  input.placeholder = t("SKU or product name");
  input.setAttribute("aria-label", t("SKU or product name"));
  input.autocomplete = "off";
  input.addEventListener("input", () => {
    Object.assign(state.add, { query: input.value, sku: "", confirmed: false });
    renderAddHits();
    renderAddFoot();
  });
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    // Focus moves to a button below: the same press must not click it too.
    e.preventDefault();
    if (e.repeat) return;
    if (state.add.sku) return submitAdd();
    const first = document.getElementById("add-hits").querySelector(".add-hit");
    if (first) first.click();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    closeAdd();
  });
  const hits = el("div", "add-hits");
  hits.id = "add-hits";
  const foot = el("div", "add-foot");
  foot.id = "add-foot";
  box.append(head, input, hits, foot);
  // The box is not in the document yet: fill its parts by hand.
  renderAddHits(hits);
  renderAddFoot(foot);
  return box;
}

function addHit(product) {
  const q = state.add.query.trim().toLowerCase();
  return product.sku.toLowerCase().includes(q) || str(product.name).toLowerCase().includes(q);
}

function renderAddHits(host = document.getElementById("add-hits")) {
  host.textContent = "";
  const query = state.add.query.trim();
  if (!query) return;
  const exact = catalog().find((p) => p.sku.toLowerCase() === query.toLowerCase());
  let found = catalog().filter(addHit);
  if (exact) found = [exact].concat(found.filter((p) => p !== exact));
  const row = (sku, label, side, out) => {
    const b = el("button", "add-hit" + (state.add.sku === sku ? " picked" : ""));
    b.type = "button";
    b.dataset.sku = sku;
    b.append(el("span", "line-sku", sku), el("span", "add-name", label),
      el("span", "add-left" + (out ? " short" : ""), side));
    b.addEventListener("click", () => {
      Object.assign(state.add, { sku, confirmed: false });
      renderAddHits();
      renderAddFoot();
      const go = document.getElementById("add-go");
      if (go) go.focus();
    });
    host.append(b);
  };
  for (const p of found.slice(0, ADD_HITS)) {
    row(p.sku, str(p.name), t("{n} left", { n: NUMBER.format(p.left) }), p.left <= 0);
  }
  // A SKU the stock file lacks can still be added, after a second press.
  if (!exact && catalog().length) row(query, t("Not in the stock file"), "", true);
}

function renderAddFoot(host = document.getElementById("add-foot")) {
  host.textContent = "";
  const add = state.add;
  const qty = el("div", "add-qty");
  const input = el("input", "field add-qty-input");
  input.id = "add-qty";
  input.inputMode = "numeric";
  input.value = String(add.qty);
  input.setAttribute("aria-label", t("Quantity"));
  const set = (n) => {
    add.qty = Math.min(9999, Math.max(1, Math.trunc(n) || 1));
    renderAddFoot();
  };
  input.addEventListener("change", () => set(Number(input.value)));
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    if (e.repeat) return;
    add.qty = Math.min(9999, Math.max(1, Math.trunc(Number(input.value)) || 1));
    submitAdd();
  });
  const less = paneButton("secondary icon compact", "−", t("Less"));
  less.id = "add-less";
  less.addEventListener("click", () => set(add.qty - 1));
  const more = paneButton("secondary icon compact", "+", t("More"));
  more.id = "add-more";
  more.addEventListener("click", () => set(add.qty + 1));
  const go = paneButton("primary compact", add.confirmed ? t("Add anyway") : t("Add"));
  go.id = "add-go";
  go.disabled = !add.sku;
  go.addEventListener("click", submitAdd);
  qty.append(el("span", "add-label", t("Quantity")), less, input, more, el("span", "spacer"), go);
  host.append(qty);
  if (!add.sku) return;
  const product = catalog().find((p) => p.sku === add.sku);
  const text = !product
    ? t("{sku} isn't in the stock file. Press Add anyway to add it.", { sku: add.sku })
    : t("{name}: {left} in stock, {after} after adding.", {
      name: str(product.name) || product.sku,
      left: NUMBER.format(product.left),
      after: NUMBER.format(product.left - add.qty),
    });
  host.append(el("p", "add-note" + (!product || product.left < add.qty ? " short" : ""), text));
}

function submitAdd() {
  const add = state.add;
  if (!add || !add.sku || !state.bridge) return;
  if (!add.confirmed && !catalog().some((p) => p.sku === add.sku)) {
    add.confirmed = true;
    renderAddFoot();
    document.getElementById("add-go").focus();
    return;
  }
  state.bridge.addProduct(add.order, add.sku, add.qty);
  closeAdd();
}

function paneNotes(o) {
  const parts = [str(o.Notes).trim(), str(o.Status_Note).trim()].filter(Boolean);
  if (str(o.Tags).trim()) parts.push(t("Shopify tags: {tags}", { tags: str(o.Tags).trim() }));
  return el("p", "pane-notes", parts.length ? parts.join("\n") : t("No notes on this order."));
}

// Never a primary: the screen's one primary is Export. Copy order number
// left with its menu: Ctrl+C copies the cursor's order (bulk.js).
function paneFooter(o) {
  const order = str(o.Order_Number);
  const fulfillable = isFulfillable(o);
  const box = el("div", "pane-actions");
  const verb = paneButton("secondary compact", fulfillable ? t("Hold") : t("Mark ready"));
  verb.id = "pane-status-verb";
  verb.addEventListener("click", () => {
    if (!state.bridge) return;
    if (fulfillable) state.bridge.holdOrder(order);
    else state.bridge.fulfillOrder(order);
  });
  const exclude = paneButton("ghost danger compact", t("Exclude order"));
  exclude.id = "pane-exclude";
  exclude.addEventListener("click", () => state.bridge && state.bridge.excludeOrder(order));
  box.append(verb, el("span", "spacer"), exclude);
  return box;
}

// Spec 6.5: Esc, an outside click, or a choice all return focus to the opener.
// newMenu() passes restoreFocus=false -- it closes only to replace, and placeMenu
// focuses the new menu's first item straight after.
function closePaneMenus(restoreFocus = true) {
  const menus = els.pane.querySelectorAll(".pane-menu");
  if (!menus.length) return;
  for (const menu of menus) menu.remove();
  if (restoreFocus && paneMenuOpener && paneMenuOpener.isConnected) paneMenuOpener.focus();
  paneMenuOpener = null;
}

// Menus open upward inside the pane, which clips anything outside it.
function placeMenu(menu, anchor) {
  const pane = els.pane.getBoundingClientRect();
  const a = anchor.getBoundingClientRect();
  menu.style.left = Math.max(0, Math.min(a.left - pane.left, pane.width - MENU_WIDTH - 8)) + "px";
  menu.style.bottom = Math.round(pane.bottom - a.top + 4) + "px";
  els.pane.append(menu);
  paneMenuOpener = anchor;
  const first = menu.querySelector(".menu-item, input");
  if (first) first.focus();
}

function newMenu(id) {
  closePaneMenus(false);
  const menu = el("div", "menu pane-menu");
  menu.id = id;
  menu.setAttribute("role", "menu");
  return menu;
}

function menuItem(label, act, disabledTitle) {
  const item = el("button", "menu-item", label);
  item.type = "button";
  item.setAttribute("role", "menuitem");
  if (disabledTitle) {
    item.disabled = true;
    item.title = disabledTitle;
  }
  item.addEventListener("click", () => {
    closePaneMenus();
    if (state.bridge) act();
  });
  return item;
}

function openPaneMenu(anchor, id, items) {
  const menu = newMenu(id);
  for (const [label, act, disabledTitle] of items) menu.append(menuItem(label, act, disabledTitle));
  placeMenu(menu, anchor);
}

// A click puts a tag on the order, or takes off one it already carries.
function openTagMenu(anchor, o) {
  const order = str(o.Order_Number);
  const own = new Set((o.Tag_List || []).map(String));
  const menu = newMenu("tag-menu");
  renderTagPicker(menu, {
    inputId: "new-tag",
    on: (tag) => own.has(tag),
    onPick: (tag) => {
      closePaneMenus();
      if (!state.bridge) return;
      if (own.has(tag)) state.bridge.removeOrderTag(order, tag);
      else state.bridge.addOrderTag(order, tag);
    },
    onCreate: (tag) => {
      closePaneMenus();
      if (state.bridge) state.bridge.addOrderTag(order, tag);
    },
  });
  placeMenu(menu, anchor);
}

// Change quantity (spec 2026-09-28 §4.5): the page's own number entry, as the
// tag menu's "New tag" -- actions_handler holds no Qt input dialog. Only a
// whole number from 1 that differs from the line's own is sent.
function openQtyMenu(anchor, order, index, sku, current) {
  const own = num(current);
  const menu = newMenu("qty-menu");
  const input = el("input", "field new-tag");
  input.id = "line-qty";
  input.type = "number";
  input.min = "1";
  input.step = "1";
  input.value = own === null ? "" : String(own);
  input.setAttribute("aria-label", t("Quantity"));
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const n = input.value.trim() === "" ? NaN : Number(input.value);
    closePaneMenus();
    if (Number.isInteger(n) && n >= 1 && n !== own && state.bridge) {
      state.bridge.changeLineQuantity(order, index, sku, n);
    }
  });
  menu.append(input);
  placeMenu(menu, anchor);
}

function hidePane() {
  state.paneHidden = true;
  state.paneForced = false;
  render();
  els.paneShow.focus();
}

function showPane() {
  state.paneHidden = false;
  if (state.narrow) state.paneForced = true; // the table scrolls sideways instead
  render();
  const hide = document.getElementById("pane-hide");
  if (hide) hide.focus();
}

function bindPane() {
  els.paneShow.insertAdjacentHTML("afterbegin", svg(CHEVRON_LEFT, "glyph"));
  els.paneShow.addEventListener("click", showPane);
  els.pane.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !els.pane.querySelector(".pane-menu")) return;
    e.stopPropagation();
    closePaneMenus();
  });
  document.addEventListener("mousedown", (e) => {
    if (!e.target.closest(".pane-menu, .line-menu-button, #pane-add-tag")) closePaneMenus();
  });
}
