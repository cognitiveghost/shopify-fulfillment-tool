// The test session's part of Results (PR F): the stock numbers beside the
// table, and the Compared column. Python words it (gui/trial_session.py,
// bridge.trial); this draws it and sends the typed numbers back.
"use strict";

function trialData() {
  return (state.bridge && state.bridge.trial) || {};
}

function inTest() {
  return Boolean(trialData().rows);
}

function comparing() {
  return Boolean(trialData().compare);
}

// "was Ready" / "was Blocked" on an order the typed numbers moved.
function comparedText(o) {
  const was = (trialData().was || {})[str(o.Order_Number)];
  if (!was) return "";
  return was === "ready" ? t("was Ready") : t("was Blocked");
}

function changedCount() {
  const was = trialData().was || {};
  return state.records.filter((r) => was[r.key]).length;
}

function onTrial() {
  const on = inTest();
  els.results.classList.toggle("in-test", on);
  if (!on) {
    state.stockHidden = false;
    state.chips = state.chips.filter((c) => !(c.kind === "status" && c.value === "changed"));
  }
  // The pane's editing menus belong to a real session.
  if (on) closePaneMenus(false);
  measureColumns();
  render();
}

// Focus and the caret survive a redraw: Python answers each keystroke.
function renderTestPanel() {
  const data = trialData();
  const panel = els.testPanel;
  const active = panel.contains(document.activeElement) ? document.activeElement : null;
  const held = active
    ? { id: active.id, value: active.value, from: active.selectionStart, to: active.selectionEnd }
    : null;
  const before = panel.querySelector(".pane-body");
  const top = before ? before.scrollTop : 0;
  panel.textContent = "";

  const head = el("div", "pane-head");
  head.append(el("span", "pane-title", t("Stock for this test")), el("span", "spacer"));
  const close = paneButton("ghost icon compact", undefined, t("Close"));
  close.id = "test-close";
  close.innerHTML = svg(X_MARK, "glyph");
  close.addEventListener("click", () => {
    state.stockHidden = true;
    render();
    els.stockShow.focus();
  });
  head.append(close);

  const body = el("div", "pane-body");
  data.rows.forEach((row, index) => {
    const line = el("label", "test-row");
    const text = el("span", "test-name");
    text.append(el("strong", "mono", row.sku), el("span", "test-caption", row.caption));
    const field = el("input", "field test-field" + (row.bad ? " bad" : ""));
    field.id = "test-stock-" + index;
    field.type = "text";
    field.inputMode = "numeric";
    field.value = row.value;
    field.setAttribute("aria-label", t("Stock in test for {sku}", { sku: row.sku }));
    field.setAttribute("aria-invalid", String(row.bad));
    field.disabled = data.running;
    field.addEventListener("input", () => state.bridge.setTestStock(row.sku, field.value));
    field.addEventListener("keydown", (e) => {
      if (e.key === "Enter") state.bridge.runTest();
    });
    line.append(text, field);
    body.append(line);
  });

  const foot = el("div", "pane-actions");
  if (data.reason) foot.append(el("span", "test-reason", data.reason));
  const run = paneButton("primary", data.running ? t("Running…") : t("Run again"));
  run.id = "test-run";
  run.disabled = !data.canRun;
  run.addEventListener("click", () => state.bridge.runTest());
  const reset = paneButton("ghost", t("Reset"));
  reset.id = "test-reset";
  reset.disabled = data.running;
  reset.addEventListener("click", () => state.bridge.resetTestStock());
  foot.append(run, reset);
  panel.append(head, body, foot);

  body.scrollTop = top;
  if (held && held.id) {
    const again = document.getElementById(held.id);
    if (again && !again.disabled) {
      if (held.value !== undefined && again.tagName === "INPUT") again.value = held.value;
      again.focus({ preventScroll: true });
      if (again.tagName === "INPUT") again.setSelectionRange(held.from, held.to);
    }
  }
}

function bindTest() {
  els.stockShow.addEventListener("click", () => {
    state.stockHidden = false;
    render();
    const first = els.testPanel.querySelector("input, button");
    if (first) first.focus();
  });
}
