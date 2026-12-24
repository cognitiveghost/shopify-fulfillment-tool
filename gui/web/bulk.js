// The selection bar, its menu, the bulk popover and the toast (Bundle 14).
// The three verbs that remove orders or lines say what will change and confirm
// in the popover; no dialog follows (phase 2 spec section 5.7).
// Loads before results.js: nothing here may name results.js's helpers at the
// top level, only inside a function body.
// Spec: docs/superpowers/specs/2026-09-14-phase9-bundle14-selection-bulk-design.md
"use strict";

function selectedOrders() {
  return state.view.filter((r) => state.selected.has(r.key)).map((r) => r.o);
}

function selectedKeys() {
  return state.view.filter((r) => state.selected.has(r.key)).map((r) => r.key);
}

// Mark fulfillable only means something for an order that is not.
function markableKeys() {
  return state.view.filter((r) => state.selected.has(r.key) && !isFulfillable(r.o)).map((r) => r.key);
}

function theseOrders(n) {
  return n === 1 ? t("this order") : t("these {orders}", { orders: orderCount(n) });
}

function renderSelectionBar() {
  const n = state.selected.size;
  const off = n === 0 || inTest(); // nothing in a test can be changed
  els.selectionBar.hidden = off;
  els.results.classList.toggle("selecting", !off);
  if (off) {
    closeSelectionMenu();
    closeBulkPopover();
    return;
  }
  if (bulkKeys && bulkKeys.join("\n") !== selectedKeys().join("\n")) closeBulkPopover();
  els.selectionCount.textContent = tn("{n} selected", "{n} selected", n, { n: NUMBER.format(n) });
  const markable = markableKeys().length;
  els.selectionMark.textContent = tn("Mark {n} ready", "Mark {n} ready", markable || n, { n: NUMBER.format(markable || n) });
  els.selectionMark.disabled = markable === 0;
  els.selectionHold.textContent = n === 1 ? t("Hold this") : t("Hold these {n}", { n: NUMBER.format(n) });
}

// The button whose menu or popover is up: where they open and focus returns.
let bulkOpener = null;
const MENU_BUTTONS = "#selection-tag, #selection-export, #selection-remove";

function bindSelectionBar() {
  els.selectionMark.addEventListener("click", () => {
    state.bridge.setStatus(markableKeys(), true);
  });
  els.selectionHold.addEventListener("click", () => {
    state.bridge.setStatus(selectedKeys(), false);
  });
  for (const button of [els.selectionTag, els.selectionExport, els.selectionRemove]) {
    button.insertAdjacentHTML("beforeend", svg(CHEVRON_DOWN, "glyph"));
    button.addEventListener("click", () => {
      if (!els.selectionMenu.hidden && bulkOpener === button) closeSelectionMenu();
      else openSelectionMenu(button);
    });
  }
  els.selectionExclude.addEventListener("click", () => {
    bulkOpener = els.selectionExclude;
    closeSelectionMenu();
    openExcludePopover();
  });
  els.selectionClear.addEventListener("click", () => selectAll(false));
  document.addEventListener("mousedown", (e) => {
    if (!e.target.closest("#selection-menu, " + MENU_BUTTONS)) closeSelectionMenu();
    if (!e.target.closest("#bulk-popover, #selection-menu, #selection-exclude, " + MENU_BUTTONS)) closeBulkPopover();
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "c" && !onSkus() && (state.selected.size || state.cursorKey !== null)) {
      const t = document.activeElement;
      if (t && t.matches && t.matches("input, textarea")) return;
      e.preventDefault();
      copySelection();
    }
  });
  // Capture phase: results.js's own Escape handler would otherwise clear the
  // selection before this can close just the innermost thing. Popover, then
  // menu, then -- by falling through -- the selection (spec section 10).
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key !== "Escape") return;
      if (document.getElementById("bulk-popover")) closeBulkPopover();
      else if (!els.selectionMenu.hidden) closeSelectionMenu();
      else return;
      e.stopPropagation();
      if (bulkOpener) bulkOpener.focus();
    },
    { capture: true }
  );
}

function selectionTags() {
  const seen = new Set();
  for (const o of selectedOrders()) for (const t of o.Tag_List || []) seen.add(String(t));
  return [...seen].sort();
}

function menuItems(which) {
  const n = state.selected.size;
  const orders = orderCount(n);
  if (which === "tag") {
    const tagged = selectionTags().length > 0;
    return [
      { id: "more-add-tag", label: t("Add a tag to {orders}", { orders }), run: () => openTagPopover("add") },
      {
        id: "more-remove-tag",
        label: t("Remove a tag from {orders}", { orders }),
        disabled: !tagged,
        title: tagged
          ? ""
          : n === 1
            ? t("This order doesn't carry a tag")
            : t("None of these {orders} carry a tag", { orders }),
        run: () => openTagPopover("remove"),
      },
    ];
  }
  if (which === "export") {
    return [
      {
        id: "more-export-xlsx",
        label: t("Export {orders} to Excel", { orders: theseOrders(n) }),
        run: () => exportSelectionAs("xlsx"),
      },
      {
        id: "more-export-csv",
        label: t("Export {orders} to CSV", { orders: theseOrders(n) }),
        run: () => exportSelectionAs("csv"),
      },
      { separator: true },
      {
        id: "more-copy",
        label: tn("Copy {n} order number", "Copy {n} order numbers", n, { n: NUMBER.format(n) }),
        hint: "Ctrl+C",
        run: copySelection,
      },
    ];
  }
  return [
    { id: "more-remove-sku", label: t("Remove a SKU from {orders}", { orders: theseOrders(n) }), danger: true, run: () => openSkuPopover("line") },
    { id: "more-remove-orders", label: t("Remove whole orders containing a SKU"), danger: true, run: () => openSkuPopover("order") },
  ];
}

// The checked orders, or with none checked the order the cursor is on.
function copySelection() {
  const keys = state.selected.size ? selectedKeys() : [state.cursorKey];
  state.bridge.copyText(keys.join("\n"));
  raiseToast(tn("{n} order number copied", "{n} order numbers copied", keys.length, { n: NUMBER.format(keys.length) }), false);
}

function exportSelectionAs(fmt) {
  state.bridge.exportSelection(selectedKeys(), fmt);
}

function renderSelectionMenu(which) {
  els.selectionMenu.textContent = "";
  for (const item of menuItems(which)) {
    if (item.separator) {
      els.selectionMenu.appendChild(el("div", "menu-separator"));
      continue;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.id = item.id;
    button.className = "menu-item" + (item.danger ? " danger" : "");
    button.setAttribute("role", "menuitem");
    button.disabled = Boolean(item.disabled);
    if (item.title) button.title = item.title;
    button.appendChild(document.createTextNode(item.label));
    if (item.hint) button.appendChild(el("span", "menu-hint", item.hint));
    button.addEventListener("click", () => {
      closeSelectionMenu();
      item.run();
    });
    els.selectionMenu.appendChild(button);
  }
}

function openSelectionMenu(opener) {
  closeSelectionMenu();
  closeBulkPopover();
  bulkOpener = opener;
  renderSelectionMenu(opener.dataset.menu);
  els.selectionMenu.style.left = opener.offsetLeft + "px";
  els.selectionMenu.hidden = false;
  opener.setAttribute("aria-expanded", "true");
  const first = els.selectionMenu.querySelector(".menu-item:not(:disabled)");
  if (first) first.focus();
}

function closeSelectionMenu() {
  if (!els.selectionMenu) return;
  els.selectionMenu.hidden = true;
  for (const b of document.querySelectorAll(MENU_BUTTONS)) b.setAttribute("aria-expanded", "false");
}

function tagRows(categories, exclude) {
  const skip = exclude || new Set();
  const rows = [];
  for (const id of Object.keys(categories || {})) {
    const category = categories[id] || {};
    const tags = (category.tags || []).map(String).filter((t) => !skip.has(t));
    if (tags.length) rows.push({ id: id, label: str(category.label) || id, tags: tags });
  }
  return rows;
}

// `badge` is {total, counts}. A row with no label is drawn without a group
// header -- remove-a-tag lists tags you can already see, so a category does
// not help you find one.
function renderTagList(host, rows, badge, onPick) {
  for (const row of rows) {
    if (row.label) host.appendChild(el("div", "menu-group", row.label));
    for (const tag of row.tags) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "menu-item bulk-row";
      button.dataset.tag = tag;
      button.appendChild(document.createTextNode(tag));
      const on = badge ? badge.counts.get(tag) || 0 : 0;
      if (on) {
        button.appendChild(
          el("span", "bulk-count", t("on {count} of {total}", {
            count: NUMBER.format(on),
            total: NUMBER.format(badge.total),
          }))
        );
      }
      button.addEventListener("click", () => onPick(tag, button));
      host.appendChild(button);
    }
  }
}

// The one tag picker, for one order (the pane) or many (the selection bar):
// find a tag or create it, grouped by category, with how many orders of the
// session carry each. opts: inputId, on(tag), onPick(tag, row), onCreate(name).
function renderTagPicker(host, opts) {
  const categories = (state.bridge && state.bridge.tagCategories) || {};
  const counts = new Map(filterItems("tag").map((i) => [i.value, i.count]));
  const rows = tagRows(categories, null);
  const known = new Set(rows.flatMap((r) => r.tags));
  const loose = [...counts.keys()].filter((tag) => !known.has(tag));
  if (loose.length) rows.push({ id: "other", label: t("Other"), tags: loose });
  const all = [...known, ...loose];

  const input = el("input", "field new-tag");
  input.id = opts.inputId;
  input.placeholder = t("Find or create a tag");
  input.setAttribute("aria-label", t("Find or create a tag"));
  input.autocomplete = "off";
  const list = el("div", "picker-list");
  const draw = () => {
    const query = input.value.trim();
    const needle = query.toLowerCase();
    list.textContent = "";
    for (const row of rows) {
      const tags = row.tags.filter((tag) => tag.toLowerCase().includes(needle));
      if (!tags.length) continue;
      list.append(el("div", "menu-group", row.label));
      for (const tag of tags) {
        const button = el("button", "menu-item bulk-row");
        button.type = "button";
        button.dataset.tag = tag;
        button.setAttribute("aria-checked", String(Boolean(opts.on(tag))));
        button.innerHTML = svg(CHECK, "check");
        button.append(document.createTextNode(tag),
          el("span", "bulk-count", orderCount(counts.get(tag) || 0)));
        button.addEventListener("click", () => opts.onPick(tag, button));
        list.append(button);
      }
    }
    if (query && !all.some((tag) => tag.toLowerCase() === needle)) {
      const create = el("button", "menu-item picker-create", t("Create “{tag}”", { tag: query.toUpperCase() }));
      create.type = "button";
      create.addEventListener("click", () => opts.onCreate(query));
      list.append(create);
    }
  };
  input.addEventListener("input", () => {
    draw();
    if (opts.onType) opts.onType();
  });
  input.addEventListener("keydown", (e) => {
    const query = input.value.trim();
    if (e.key !== "Enter" || !query) return;
    e.preventDefault();
    const same = all.find((tag) => tag.toLowerCase() === query.toLowerCase());
    if (same) list.querySelector('[data-tag="' + CSS.escape(same) + '"]').click();
    else opts.onCreate(query);
  });
  draw();
  host.append(input, list, el("p", "picker-note", t("New names are saved in capitals")));
}

function tagCounts(tags) {
  const counts = new Map();
  for (const o of selectedOrders()) {
    for (const t of o.Tag_List || []) {
      const key = String(t);
      if (tags.has(key)) counts.set(key, (counts.get(key) || 0) + 1);
    }
  }
  return counts;
}

let bulkPicked = null;
// The checked orders the open popover speaks for. It is the only confirmation
// a removal gets, so it commits these keys and no others, and it closes when
// the checked set or the orders under it change (renderSelectionBar, onOrders).
let bulkKeys = null;

function closeBulkPopover() {
  const open = document.getElementById("bulk-popover");
  if (open) open.remove();
  bulkPicked = null;
  bulkKeys = null;
}

// opts: title, danger, verb(value) -> {text, disabled}, onCommit(value, keys),
// and optionally fill(list, pick) for a picker, prompt (the verb's label
// before a pick) and changes(value) -> string[] for a verb that removes
// something.
function openBulkPopover(opts) {
  closeBulkPopover();
  bulkKeys = selectedKeys();
  const box = el("div", "popover bulk-popover");
  box.id = "bulk-popover";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", opts.title);
  // opts.title, opts.prompt and the verb's text are already in the PC's language.
  // Never taller than the table under the bar, so the foot stays on screen.
  box.style.maxHeight = Math.max(200, els.tableArea.clientHeight - 12) + "px";

  const title = el("div", "bulk-title", opts.title);
  title.id = "bulk-title";

  const body = el("div", "bulk-body");
  body.id = "bulk-body";
  const list = el("div", "bulk-list");
  list.id = "bulk-list";
  list.hidden = !opts.fill;
  const changes = el("div", "bulk-changes");
  changes.id = "bulk-changes";
  changes.hidden = true;
  const hint = el("p", "bulk-hint", t("You can undo this from the confirmation that follows."));
  hint.hidden = !opts.changes;
  body.append(list, changes, hint);

  const verb = document.createElement("button");
  verb.type = "button";
  verb.id = "bulk-verb";
  verb.className = "btn " + (opts.danger ? "critical" : "primary");
  verb.textContent = opts.prompt || "";
  verb.disabled = true;
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "btn secondary";
  cancel.textContent = t("Cancel");
  cancel.addEventListener("click", closeBulkPopover);
  const footer = el("div", "bulk-footer");
  footer.append(cancel, verb);
  box.append(title, body, footer);

  const pick = (value, row) => {
    bulkPicked = value;
    if (value === null && opts.fill) {
      for (const other of list.querySelectorAll(".bulk-row")) other.classList.remove("picked");
      verb.textContent = opts.prompt || "";
      verb.disabled = true;
      return;
    }
    if (row) {
      for (const other of list.querySelectorAll(".bulk-row")) other.classList.remove("picked");
      row.classList.add("picked");
    }
    const label = opts.verb(value);
    verb.textContent = label.text;
    verb.disabled = label.disabled;
    if (opts.changes) renderBulkChanges(changes, opts.changes(value));
  };
  if (opts.fill) opts.fill(list, pick);

  list.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const rows = [...list.querySelectorAll(".bulk-row")].filter((r) => !r.hidden);
    const here = rows.indexOf(document.activeElement);
    const next = here + (e.key === "ArrowDown" ? 1 : -1);
    if (next < 0 || next >= rows.length) return;
    e.preventDefault();
    rows[next].focus();
  });

  verb.addEventListener("click", () => {
    const value = bulkPicked;
    const keys = bulkKeys;
    closeBulkPopover();
    opts.onCommit(value, keys);
  });

  // Above the button that opened it; the bar is its positioned parent.
  if (bulkOpener) box.style.left = Math.min(bulkOpener.offsetLeft, els.selectionBar.clientWidth - 392) + "px";
  els.selectionBar.appendChild(box);
  if (!opts.fill) pick(null, null); // nothing to choose: say what will change at once
  const first = list.querySelector(".bulk-row");
  (first || cancel).focus();
  return box;
}

function renderBulkChanges(host, lines) {
  host.textContent = "";
  host.hidden = false;
  host.append(el("div", "bulk-changes-title", t("What will change")));
  for (const line of lines) host.append(el("div", "bulk-change", line));
}

function openTagPopover(mode) {
  const n = state.selected.size;
  const orders = orderCount(n);
  const present = new Set(selectionTags());
  const add = mode === "add";
  const badge = { total: n, counts: tagCounts(add ? new Set(filterItems("tag").map((i) => i.value)) : present) };

  openBulkPopover({
    title: add ? t("Add a tag to {orders}", { orders }) : t("Remove a tag from {orders}", { orders }),
    danger: false,
    prompt: t("Pick a tag"),
    fill: (host, onPick) => {
      // Section 5.2: the remove list is ungrouped, so its one row carries no label.
      if (!add) return renderTagList(host, [{ id: "on", label: "", tags: [...present] }], badge, onPick);
      renderTagPicker(host, {
        inputId: "bulk-new-tag",
        on: (tag) => (badge.counts.get(tag) || 0) === n,
        onPick,
        // A pick that has scrolled out of the search must not stay armed.
        onType: () => onPick(null),
        onCreate: (tag) => {
          const keys = bulkKeys;
          closeBulkPopover();
          state.bridge.addTag(keys, tag);
        },
      });
    },
    verb: (tag) => {
      const on = badge.counts.get(tag) || 0;
      if (add) {
        return on === n
          ? { text: t("Already on all {n}", { n: NUMBER.format(n) }), disabled: true }
          : { text: t("Add to {orders}", { orders: orderCount(n - on) }), disabled: false };
      }
      return { text: t("Remove from {orders}", { orders: orderCount(on) }), disabled: on === 0 };
    },
    onCommit: (tag, keys) => {
      if (add) state.bridge.addTag(keys, tag);
      else state.bridge.removeTag(keys, tag);
    },
  });
}

// Section 5.3: "the search row shows above 10 rows" -- at exactly ten, no row.
const BULK_SEARCH_ABOVE = 10;

function skuCounts() {
  const counts = new Map();
  for (const o of selectedOrders()) {
    const own = new Set();
    for (const line of o.lines || []) {
      const sku = str(line.SKU).trim();
      if (sku) own.add(sku);
    }
    for (const sku of own) counts.set(sku, (counts.get(sku) || 0) + 1);
  }
  return counts;
}

// Up to four order numbers in full; beyond that three and a count.
function orderList(orders) {
  const ids = orders.map((o) => str(o.Order_Number));
  if (ids.length <= 4) return ids.join(", ");
  return t("{names} and {count} more", { names: ids.slice(0, 3).join(", "), count: NUMBER.format(ids.length - 3) });
}

// `leaving` fulfillable orders drop out of the export.
function exportLine(leaving) {
  const s = (state.bridge && state.bridge.summary) || {};
  const from = num(s.fulfillable) || 0;
  if (leaving === 0) return t("Export stays at {orders}", { orders: orderCount(from) });
  return t("Export goes from {from} to {orders}", { from: NUMBER.format(from), orders: orderCount(from - leaving) });
}

function skuLinesOf(o, sku) {
  return (o.lines || []).filter((line) => str(line.SKU).trim() === sku);
}

function unitsOf(lines) {
  return lines.reduce((sum, line) => sum + (num(line.Quantity) || 0), 0);
}

// Only a fulfillable order's SKU lines draw stock (ADR 0010), so only those
// give units back.
function skuRemovalChanges(sku) {
  const hit = selectedOrders().filter((o) => skuLinesOf(o, sku).length);
  if (!hit.length) return [t("None of these orders contain {sku}", { sku })];
  const lines = hit.reduce((sum, o) => sum + skuLinesOf(o, sku).length, 0);
  const emptied = hit.filter((o) => skuLinesOf(o, sku).length === (o.lines || []).length);
  const blocked = hit.filter((o) => !emptied.includes(o) && !isFulfillable(o));
  const units = unitsOf(hit.filter(isFulfillable).flatMap((o) => skuLinesOf(o, sku)));
  const out = [tn("{n} {sku} line removed from {orders}", "{n} {sku} lines removed from {orders}", lines,
    { n: NUMBER.format(lines), sku, orders: orderList(hit) })];
  if (emptied.length) {
    out.push(tn("{orders} has no lines left and leaves the session", "{orders} have no lines left and leave the session",
      emptied.length, { orders: orderList(emptied) }));
  }
  if (units) {
    out.push(tn("{n} unit of {sku} goes back to stock", "{n} units of {sku} go back to stock", units,
      { n: NUMBER.format(units), sku }));
  }
  if (blocked.length) {
    out.push(tn("{orders} stays Blocked until marked ready", "{orders} stay Blocked until marked ready",
      blocked.length, { orders: orderList(blocked) }));
  }
  out.push(exportLine(emptied.filter(isFulfillable).length));
  return out;
}

function orderRemovalChanges(hit, sku) {
  if (!hit.length) return [t("None of these orders contain {sku}", { sku })];
  const ready = hit.filter(isFulfillable);
  const units = unitsOf(ready.flatMap((o) => (o.lines || []).filter((line) => str(line.SKU).trim())));
  const out = [tn("{orders} leaves the session: results, export and labels", "{orders} leave the session: results, export and labels",
    hit.length, { orders: orderList(hit) })];
  if (units) {
    out.push(tn(
      "{n} unit goes back to stock. Other orders do not get them until you mark them ready or run the analysis again",
      "{n} units go back to stock. Other orders do not get them until you mark them ready or run the analysis again",
      units, { n: NUMBER.format(units) }));
  }
  out.push(exportLine(ready.length));
  return out;
}

function openSkuPopover(mode) {
  const n = state.selected.size;
  const badge = { total: n, counts: skuCounts() };
  const skus = [...badge.counts.keys()].sort(
    (a, b) => badge.counts.get(b) - badge.counts.get(a) || a.localeCompare(b)
  );
  const line = mode === "line";

  openBulkPopover({
    title: line
      ? t("Remove a SKU from {orders}", { orders: theseOrders(n) })
      : t("Remove whole orders containing a SKU"),
    danger: true,
    prompt: t("Pick a SKU"),
    changes: (sku) =>
      line
        ? skuRemovalChanges(sku)
        : orderRemovalChanges(selectedOrders().filter((o) => skuLinesOf(o, sku).length), sku),
    fill: (host, onPick) => {
      if (skus.length > BULK_SEARCH_ABOVE) {
        const search = el("input", "field bulk-search");
        search.id = "bulk-search";
        search.type = "search";
        search.placeholder = t("Find a SKU");
        search.setAttribute("aria-label", t("Find a SKU"));
        search.addEventListener("input", () => {
          const q = search.value.trim().toLowerCase();
          for (const row of host.querySelectorAll(".bulk-row")) {
            row.hidden = q !== "" && !row.dataset.tag.toLowerCase().includes(q);
          }
        });
        host.appendChild(search);
      }
      renderTagList(host, [{ id: "skus", label: t("SKUs on these orders"), tags: skus }], badge, onPick);
    },
    verb: (sku) => {
      const on = badge.counts.get(sku) || 0;
      return {
        text: line
          ? t("Remove {sku} from {n}", { sku, n: NUMBER.format(on) })
          : t("Remove {orders}", { orders: orderCount(on) }),
        disabled: on === 0,
      };
    },
    onCommit: (sku, keys) => {
      if (line) state.bridge.removeSkuFromOrders(keys, sku);
      else state.bridge.removeOrdersWithSku(keys, sku);
    },
  });
}

// Exclude from the run: no picker, so the popover opens already saying what
// will change.
function openExcludePopover() {
  const n = state.selected.size;
  openBulkPopover({
    title: t("Exclude {orders} from the run", { orders: theseOrders(n) }),
    danger: true,
    changes: () => orderRemovalChanges(selectedOrders(), ""),
    verb: () => ({ text: t("Exclude {orders}", { orders: orderCount(n) }), disabled: n === 0 }),
    onCommit: (_none, keys) => state.bridge.excludeOrders(keys),
  });
}

// The page's own toast (ADR 0007). It follows the web kit; the Qt toast in
// shared/components/toast.py keeps its look until its screens move.
const TOAST_MS = 4000;
const TOAST_BADGE_AT = 3;
let toastTimer = null;
let toastRun = 0;
let toastUndoable = false;

function raiseToast(text, undoable) {
  toastRun += 1;
  els.toastText.textContent = text;
  els.toastBadge.hidden = toastRun < TOAST_BADGE_AT;
  els.toastBadge.textContent = String(toastRun);
  toastUndoable = Boolean(undoable);
  updateToastUndo();
  els.toast.hidden = false;
  if (toastTimer !== null) clearTimeout(toastTimer);
  // A notice carrying a warning is longer, and needs longer to be read.
  toastTimer = setTimeout(dismissToast, Math.max(TOAST_MS, text.length * 60));
}

// QWebChannel can deliver toastRaised before a same-tick undoAvailable
// property push lands, so results.js also calls this from
// undoAvailableChanged rather than trusting a single read at raise time.
function updateToastUndo() {
  els.toastUndo.hidden = !(toastUndoable && state.bridge && state.bridge.undoAvailable);
}

function dismissToast() {
  if (toastTimer !== null) clearTimeout(toastTimer);
  toastTimer = null;
  toastRun = 0;
  toastUndoable = false;
  els.toast.hidden = true;
}

function bindToast() {
  els.toastUndo.addEventListener("click", () => {
    dismissToast();
    if (state.bridge) state.bridge.undo();
  });
  els.toastDismiss.innerHTML = svg(X_MARK, "glyph");
  els.toastDismiss.addEventListener("click", dismissToast);
}
