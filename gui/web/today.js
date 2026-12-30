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

// A button the page can find again after a redraw, to give it the focus back.
function button(kind, id, cls, inner, off, title) {
  const tip = title ? ` title="${esc(title)}"` : "";
  return `<button class="btn ${cls}" type="button" data-${kind}="${esc(id)}" data-f="${kind}:${esc(id)}"${tip}${off ? " disabled" : ""}>${inner}</button>`;
}

function rowHtml(row, offline) {
  const bar = row.pct === null || row.pct === undefined || row.pct >= 100
    ? ""
    : `<span class="track"><span class="fill" style="width:${Number(row.pct) || 0}%"></span></span>`;
  const step = row.action ? button("key", row.key, "secondary", esc(row.action_label), offline) : "";
  const close = row.closable
    ? button("close", row.key, "ghost", esc(t("Close")), offline, t("Finish this session without the next step"))
    : "";
  const comment = row.comment ? `<span class="sub comment" title="${esc(row.comment)}">${esc(row.comment)}</span>` : "";
  const untracked = row.untracked
    ? `<span class="sub missing" title="${esc(row.untracked_all)}">${esc(row.untracked)}</span>`
    : "";
  return `<div class="row">
    <span>${badge(row)}</span>
    <span><span class="session">${esc(row.session)}</span><span class="sub">${esc(row.when)}</span></span>
    <span><span class="stands">${esc(row.stands)}</span>${bar}${untracked}${comment}</span>
    <span class="steps">${close}${step}</span>
  </div>`;
}

const PLUS = '<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M12 5v14"/></svg>';

function sessionsHtml(client, offline) {
  if (client.error) return `<div class="row"><span class="unreadable">${esc(client.error)}</span></div>`;
  if (client.rows.length) return client.rows.map((row) => rowHtml(row, offline)).join("");
  const start = button("new", client.id, "ghost quiet", `${PLUS}<span>${esc(t("New session"))}</span>`, offline);
  return `<div class="row"><span class="none">${esc(t("No open session"))}</span><span class="steps">${start}</span></div>`;
}

function clientHtml(client, shops, offline) {
  const dot = client.colour ? ` style="background:${esc(client.colour)}"` : "";
  return `<div class="cl">
    <span class="client"><span class="dot"${dot}></span><span>${esc(client.name)}</span></span>
    ${shops ? shopsCell(shops, client.id, offline) : ""}
    <div class="ses">${sessionsHtml(client, offline)}</div>
  </div>`;
}

function olderHtml(older, offline) {
  if (!older.length) return "";
  const links = older
    .map((c) => `<span>${button("browse", c.id, "link", esc(c.name), offline)} ${Number(c.count) || 0}</span>`)
    .join("<span>·</span>");
  return `<span>${esc(t("Older open sessions:"))}</span>${links}`;
}

const PANELS = {
  loading: () => [t("Reading sessions from the server…"), ""],
  lost: () => [t("The server can't be reached"), t("Check the network, then press Refresh.")],
  no_clients: () => [t("No clients yet"), t("Create a client in the bar above.")],
};

function render() {
  const s = page.state || {};
  const view = s.view || "";
  els.today.dataset.view = view;
  const focused = document.activeElement && document.activeElement.dataset.f;
  els.summary.textContent = s.summary || "";
  els.readNote.textContent = s.read_note || "";
  // The panel says it itself when there is nothing else on the page.
  els.offline.hidden = !(s.offline && view === "list");
  els.offline.textContent = s.offline_note || "";
  const panel = PANELS[view];
  els.panel.hidden = !panel;
  if (panel) {
    const [title, text] = panel();
    els.panel.innerHTML = `<div class="state"><p class="state-title">${title}</p><p class="state-text">${text}</p></div>`;
  }
  const clients = s.clients || [];
  const finished = s.finished || [];
  const older = s.older || [];
  const shops = s.shops && s.shops.rows && s.shops.rows.length ? s.shops : null;
  els.list.hidden = view !== "list";
  els.list.classList.toggle("with-shops", Boolean(shops));
  renderShopsHead(shops, s.offline);
  els.rows.innerHTML = clients.map((client) => clientHtml(client, shops, s.offline)).join("");
  els.older.innerHTML = olderHtml(older, s.offline);
  els.finishedToggle.hidden = !finished.length;
  els.finishedToggle.parentElement.hidden = !(finished.length || older.length);
  els.finishedCount.textContent = finished.length;
  els.finishedToggle.setAttribute("aria-expanded", String(page.finishedOpen));
  els.finishedRows.hidden = !(page.finishedOpen && finished.length);
  els.finishedRows.innerHTML = finished
    .map(
      (row) => `<div class="done-row"><span class="client">${esc(row.client)}</span><span class="done-badge">${badge(row)}</span><span class="session">${esc(row.session)}</span><span>${esc(row.orders)}</span></div>`,
    )
    .join("");
  if (focused) {
    const again = document.querySelector(`[data-f="${CSS.escape(focused)}"]`);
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
    today: "today", summary: "summary", refresh: "refresh",
    offline: "offline", panel: "panel", list: "list", rows: "rows",
    readNote: "read-note", older: "older", finishedCount: "finished-count",
    finishedToggle: "finished-toggle", finishedRows: "finished-rows",
    themeVars: "theme-vars", toast: "toast", toastText: "toast-text", toastUndo: "toast-undo",
  };
  for (const name of Object.keys(ids)) els[name] = document.getElementById(ids[name]);
  els.refresh.addEventListener("click", () => page.bridge && page.bridge.refresh());
  els.list.addEventListener("click", (event) => {
    const pressed = event.target.closest("button[data-f]");
    if (!pressed || !page.bridge) return;
    const { key, close, shop, browse } = pressed.dataset;
    if (key) page.bridge.act(key);
    else if (close) page.bridge.closeSession(close);
    else if (shop) page.bridge.signInShop(shop);
    else if (browse) page.bridge.browse(browse);
    else if (pressed.dataset.new) page.bridge.newSession(pressed.dataset.new);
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
