// The export panel (design round option 3): what to write, in the pane's place.
// Python holds the ticks and words every line (gui/export_state.py, bridge
// exportPanel); the page draws it and sends the clicks back.
"use strict";

const WRITEOFF = [
  ["off", () => t("Leave out")],
  ["merged", () => t("Include")],
  ["separate", () => t("Own file")],
];

function exportData() {
  return (state.bridge && state.bridge.exportPanel) || {};
}

function exportOpen() {
  return Boolean(exportData().button);
}

let exportWasOpen = false;

function onExportPanel() {
  const data = exportData();
  const open = exportOpen();
  // "Show" keeps to what is off the ticked lists as ticks and orders change.
  if (open) state.offList = new Set((data.coverage && data.coverage.show) || []);
  const opened = open && !exportWasOpen;
  exportWasOpen = open;
  render();
  if (opened) {
    const first = els.exportPanel.querySelector("input, button");
    if (first) first.focus();
  }
}

function closeExportPanel() {
  if (state.bridge) state.bridge.closeExport();
  els.exportBtn.focus();
}

function showOffList() {
  state.tab = "orders";
  state.query = "";
  els.search.value = "";
  state.chips = [{ kind: "offlist", value: "offlist" }];
  state.cursorKey = null;
  state.anchorKey = null;
  filterChanged();
}

function exportRow(id, checked, name, words, count, change, mark, stale) {
  const row = el("label", "export-row");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.id = id;
  box.checked = checked;
  box.addEventListener("change", () => change(box.checked));
  const text = el("span", "export-name");
  text.append(el("strong", "", name), el("span", "export-words", words));
  if (mark) text.append(el("span", "badge export-mark " + (stale ? "warning" : "info"), mark));
  row.append(box, text);
  if (count) row.append(el("span", "export-count", count));
  return row;
}

function exportList(body, title, kind, rows) {
  if (!rows.length) return;
  body.append(el("div", "export-heading", title));
  for (const r of rows) {
    body.append(exportRow("export-" + kind + "-" + r.index, r.ticked, r.name, r.words, r.orders,
      (on) => state.bridge.setExportTick(kind, r.index, on), r.mark, r.stale));
  }
}

function coverageBlock(coverage) {
  const box = el("div", "export-coverage" + (coverage.complete ? " complete" : ""));
  box.id = "export-coverage";
  box.append(el("span", "", coverage.text));
  if (!coverage.complete) {
    const show = paneButton("secondary compact", t("Show"));
    show.id = "export-show";
    show.addEventListener("click", showOffList);
    box.append(show);
  }
  return [box, ...coverage.notes.map((note) => el("p", "export-note", note))];
}

function writeoffSwitch(current) {
  const seg = el("div", "segmented");
  seg.setAttribute("role", "radiogroup");
  seg.setAttribute("aria-label", t("Packaging"));
  for (const [mode, label] of WRITEOFF) {
    const b = el("button", "segment", label());
    b.type = "button";
    b.id = "export-writeoff-" + mode;
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(mode === current));
    b.addEventListener("click", () => state.bridge.setExportWriteoff(mode));
    seg.append(b);
  }
  return seg;
}

function resultList(results) {
  const list = el("ul", "export-results");
  list.id = "export-results";
  list.setAttribute("aria-live", "polite");
  for (const r of results) {
    const item = el("li", r.ok ? "" : "failed");
    item.append(el("strong", "", r.name), el("span", "", r.text));
    list.append(item);
  }
  return list;
}

function renderExportPanel() {
  const data = exportData();
  const panel = els.exportPanel;
  // A redraw keeps the reader's place: the same control, the same scroll.
  const focused = panel.contains(document.activeElement) ? document.activeElement.id : "";
  const before = panel.querySelector(".pane-body");
  const top = before ? before.scrollTop : 0;
  const hadResults = Boolean(panel.querySelector("#export-results"));
  panel.textContent = "";

  const head = el("div", "pane-head");
  head.append(el("span", "pane-title", t("Export")), el("span", "spacer"));
  const close = paneButton("ghost icon compact", undefined, t("Close"));
  close.id = "export-close";
  close.innerHTML = svg(X_MARK, "glyph");
  close.addEventListener("click", closeExportPanel);
  head.append(close);

  const body = el("div", "pane-body");
  if (data.results.length) body.append(resultList(data.results));
  exportList(body, t("Packing lists"), "packing_lists", data.lists);
  if (data.warning) body.append(el("p", "export-note", data.warning));
  if (data.coverage) body.append(...coverageBlock(data.coverage));
  exportList(body, t("Stock exports"), "stock_exports", data.stock);
  if (data.stock.length) body.append(el("div", "export-heading", t("Packaging")), writeoffSwitch(data.writeoff));
  if (data.lists.length) {
    body.append(exportRow("export-labels", data.labels, t("Make barcode labels too"),
      t("One PDF for each packing list"), "", (on) => state.bridge.setExportLabels(on)));
  }

  const foot = el("div", "pane-actions");
  const run = paneButton("primary", data.button);
  run.id = "export-run";
  run.disabled = !data.enabled;
  run.addEventListener("click", () => state.bridge.runExport());
  foot.append(run);
  panel.append(head, body, foot);

  body.scrollTop = data.results.length && !hadResults ? 0 : top;
  if (focused) {
    const again = document.getElementById(focused);
    // Export is disabled while it runs: keep the focus inside, so Escape works.
    const target = again && !again.disabled ? again : close;
    target.focus({ preventScroll: true });
  }
}

function bindExport() {
  els.exportPanel.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    closeExportPanel();
  });
}
