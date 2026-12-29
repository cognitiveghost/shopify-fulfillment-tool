// The Today page. Python words every row (gui/today_state.py) and sends it as
// bridge.state; this file draws it and reports the buttons pressed, by row key.
"use strict";

const els = {};
const TOAST_MS = 4000;
const UNDO_TOAST_MS = 10000;
const page = { bridge: null, state: { view: "" }, finishedOpen: false, renders: 0, toastTimer: null };

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function badge(row) {
  return `<span class="badge ${esc(row.tone)}"><span class="badge-dot ${esc(row.dot)}"></span>${esc(row.label)}</span>`;
}

function rowHtml(row, offline) {
  const bar = row.pct === null || row.pct === undefined || row.pct >= 100
    ? ""
    : `<span class="track"><span class="fill" style="width:${Number(row.pct) || 0}%"></span></span>`;
  const off = offline ? " disabled" : "";
  const step = row.action
    ? `<button class="btn secondary" type="button" data-key="${esc(row.key)}"${off}>${esc(row.action_label)}</button>`
    : "";
  const close = row.closable
    ? `<button class="btn ghost" type="button" data-close="${esc(row.key)}" title="${esc(t("Finish this session without the next step"))}"${off}>${esc(t("Close"))}</button>`
    : "";
  const comment = row.comment ? `<span class="sub" title="${esc(row.comment)}">${esc(row.comment)}</span>` : "";
  const untracked = row.untracked
    ? `<span class="sub missing" title="${esc(row.untracked_all)}">${esc(row.untracked)}</span>`
    : "";
  return `<div class="row">
    <span class="client">${esc(row.client)}${comment}</span>
    <span><span class="session">${esc(row.session)}</span><span class="sub">${esc(row.when)}</span></span>
    <span><span class="stands">${esc(row.stands)}</span>${bar}${untracked}</span>
    <span class="steps">${close}${step}</span>
  </div>`;
}

// Rows arrive in stage order: a heading opens each stage, with its count.
function groupsHtml(rows, offline) {
  return rows
    .map((row, i) => {
      const head = i && rows[i - 1].stage === row.stage
        ? ""
        : `<div class="gh" role="heading" aria-level="2">${badge(row)}<span class="count">${rows.filter((r) => r.stage === row.stage).length}</span></div>`;
      return head + rowHtml(row, offline);
    })
    .join("");
}

const PANELS = {
  loading: () => [t("Reading sessions from the server…"), ""],
  lost: () => [t("The server can't be reached"), t("Check the network, then press Refresh.")],
  no_clients: () => [t("No clients yet"), t("Create a client in the bar above.")],
  nothing: () => [t("No open sessions"), t("Start one with New session.")],
};

function render() {
  const s = page.state || {};
  const view = s.view || "";
  els.today.dataset.view = view;
  const focused = document.activeElement && document.activeElement.dataset.key;
  els.summary.textContent = s.summary || "";
  els.readNote.textContent = s.read_note || "";
  renderShops(s.shops, s.offline);
  // The panel says it itself when there is nothing else on the page.
  els.offline.hidden = !(s.offline && view === "list");
  els.offline.textContent = s.offline_note || "";
  els.newSession.disabled = Boolean(s.offline);
  const panel = PANELS[view];
  els.panel.hidden = !panel;
  if (panel) {
    const [title, text] = panel();
    els.panel.innerHTML = `<div class="state"><p class="state-title">${title}</p><p class="state-text">${text}</p></div>`;
  }
  const rows = s.rows || [];
  const finished = s.finished || [];
  const older = s.older || [];
  els.list.hidden = view !== "list" || !(rows.length || finished.length || older.length);
  els.rows.innerHTML = groupsHtml(rows, s.offline);
  els.notes.innerHTML = (s.unreadable || []).map((line) => `<span>${esc(line)}</span>`).join("");
  els.older.innerHTML = older.map((line) => `<span>${esc(line)}</span>`).join("");
  els.finishedToggle.hidden = !finished.length;
  els.finishedToggle.parentElement.hidden = !(finished.length || older.length);
  els.finishedCount.textContent = finished.length;
  els.finishedToggle.setAttribute("aria-expanded", String(page.finishedOpen));
  els.finishedRows.hidden = !(page.finishedOpen && finished.length);
  els.finishedRows.innerHTML = finished
    .map(
      (row) => `<div class="done-row"><span class="client">${esc(row.client)}</span><span class="session">${esc(row.session)}</span><span class="outcome">${badge(row)}${esc(row.orders)}</span><span></span></div>`,
    )
    .join("");
  if (focused) {
    const again = document.querySelector(`[data-key="${CSS.escape(focused)}"]`);
    if (again && !again.disabled) again.focus();
  }
  page.renders += 1;
  document.documentElement.dataset.renders = String(page.renders);
}

function raiseToast(text, undoable) {
  els.toastText.textContent = text;
  els.toastUndo.hidden = !undoable;
  els.toast.hidden = false;
  if (page.toastTimer !== null) clearTimeout(page.toastTimer);
  page.toastTimer = setTimeout(() => { els.toast.hidden = true; }, undoable ? UNDO_TOAST_MS : TOAST_MS);
}

function bind() {
  const ids = {
    today: "today", summary: "summary", refresh: "refresh", newSession: "new-session",
    offline: "offline", panel: "panel", list: "list", rows: "rows", notes: "notes",
    readNote: "read-note", older: "older", finishedCount: "finished-count",
    finishedToggle: "finished-toggle", finishedRows: "finished-rows",
    themeVars: "theme-vars", toast: "toast", toastText: "toast-text", toastUndo: "toast-undo",
  };
  for (const name of Object.keys(ids)) els[name] = document.getElementById(ids[name]);
  els.refresh.addEventListener("click", () => page.bridge && page.bridge.refresh());
  els.newSession.addEventListener("click", () => page.bridge && page.bridge.newSession());
  els.rows.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-key], button[data-close]");
    if (!button || !page.bridge) return;
    if (button.dataset.close) page.bridge.closeSession(button.dataset.close);
    else page.bridge.act(button.dataset.key);
  });
  els.toastUndo.addEventListener("click", () => {
    els.toast.hidden = true;
    if (page.bridge) page.bridge.undo();
  });
  bindShops(() => page.bridge);
  els.finishedToggle.addEventListener("click", () => {
    page.finishedOpen = !page.finishedOpen;
    render();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bind();
  new QWebChannel(qt.webChannelTransport, (channel) => {
    const bridge = channel.objects.today;
    page.bridge = bridge;
    applyStrings(bridge);
    const applyState = () => {
      page.state = bridge.state || { view: "" };
      render();
    };
    const applyTheme = () => {
      els.themeVars.textContent = bridge.themeCss;
      requestAnimationFrame(() => requestAnimationFrame(() => bridge.themeApplied()));
    };
    bridge.stateChanged.connect(applyState);
    bridge.themeCssChanged.connect(applyTheme);
    bridge.toastRaised.connect((text, undoable) => raiseToast(text, undoable));
    applyTheme();
    applyState();
    reportPaints(bridge);
    document.documentElement.dataset.bridge = "ready";
  });
});
