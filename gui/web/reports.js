// The Reports page. Python builds every table (gui/reports_state.py) and sends
// it as bridge.state; this file draws it and reports what is picked.
"use strict";

const els = {};
const TOAST_MS = 4000;
// held: the pointer is down, so nothing is redrawn; stale: a state is waiting.
const page = { bridge: null, state: {}, menu: "", renders: 0, toastTimer: null, shown: "", held: false, stale: false };

// Rebuilt only when it differs: a read pushes a state every half second, and
// most of what is on the page is the same as in the last one.
function draw(el, html) {
  if (el.drawn === html) return;
  el.innerHTML = html;
  el.drawn = html;
}

// A button replaced between press and release never gets its click.
function hold() {
  page.held = true;
}

function release() {
  if (!page.held) return;
  page.held = false;
  // After the click, which follows the release at once.
  setTimeout(() => { if (page.stale && !page.held) render(); }, 0);
}

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function options(what, list) {
  return (list || [])
    .map(
      (o) => `<button class="menu-item" type="button" role="menuitemradio" aria-checked="${Boolean(o.on)}" data-pick="${what}" data-value="${esc(o.key)}"><svg class="check" viewBox="0 0 12 12"><path d="M2 6.5 5 9l5-6"/></svg>${esc(o.label)}</button>`,
    )
    .join("");
}

const OUT = '<svg class="glyph" viewBox="0 0 24 24"><path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>';

function cellHtml(cell, cls) {
  const classes = `${cls} ${cell.cls || ""}`.trim();
  if (cell.check !== undefined) {
    return `<td class="${esc(classes)}"><input type="checkbox" data-check="${esc(cell.id)}" aria-label="${esc(cell.label)}"${cell.check ? " checked" : ""}${cell.off ? " disabled" : ""}></td>`;
  }
  if (cell.open !== undefined) {
    return `<td class="${esc(classes)}"><button class="btn ghost compact icon" type="button" data-open="${esc(cell.open)}" title="${esc(cell.label)}" aria-label="${esc(cell.label)}">${OUT}</button></td>`;
  }
  if (cell.tone) {
    return `<td class="${esc(classes)}"><span class="badge ${esc(cell.tone)}">${esc(cell.t)}</span></td>`;
  }
  const bar = cell.bar === undefined
    ? ""
    : `<span class="meter"><i style="width:${Number(cell.bar) || 0}%"></i></span>`;
  const title = cls.includes("grow") ? ` title="${esc(cell.t)}"` : "";
  return `<td class="${esc(classes)}"${title}>${esc(cell.t)}${bar}</td>`;
}

function tableHtml(table) {
  const [column, direction] = table.sort;
  const head = table.columns
    .map((c, i) => {
      const arrow = i === column ? (direction > 0 ? " ↑" : " ↓") : "";
      const sorted = i === column ? ` aria-sort="${direction > 0 ? "ascending" : "descending"}"` : "";
      return `<th class="${esc(c.cls.replace("mono", ""))}"${sorted}><button type="button" data-sort="${i}">${esc(c.title)}${arrow}</button></th>`;
    })
    .join("");
  const rows = table.rows
    .map((row) => {
      const go = row.key ? ` class="go" tabindex="0" data-row="${esc(row.key)}"` : "";
      return `<tr${go}>${row.cells.map((c, i) => cellHtml(c, table.columns[i].cls)).join("")}</tr>`;
    })
    .join("");
  const total = table.total.length
    ? `<tr class="total">${table.total.map((c, i) => cellHtml(c, table.columns[i].cls.replace("mono", ""))).join("")}</tr>`
    : "";
  return `<table><thead><tr>${head}</tr></thead><tbody>${rows}${total}</tbody></table>`;
}

function chartHtml(chart) {
  const bars = chart.bars
    .map(
      (b) => `<div class="col${b.max ? " max" : ""}${b.part ? " part" : ""}" title="${esc(b.title)}"><div class="area"><span class="v">${esc(b.value)}</span><div class="bar" style="height:${Number(b.height) || 0}%"></div></div><span class="l">${esc(b.label)}</span></div>`,
    )
    .join("");
  return `<section class="chart"><h2>${esc(chart.title)}</h2><p>${esc(chart.note)}</p><div class="bars">${bars}</div></section>`;
}

function startHtml(start) {
  const n = start.newest;
  const newest = n
    ? `<div class="newest"><div><div class="dim cap">${esc(n.title)}</div><span class="mono">${esc(n.name)}</span> <span class="dim">· ${esc(n.meta)}</span></div><span class="spacer"></span><button class="btn secondary" type="button" data-act="use">${esc(n.use)}</button></div>`
    : "";
  return `<div class="mid"><div class="dropzone"><span class="dropzone-text">${esc(start.drop)}</span><div class="dropzone-buttons"><button class="btn primary" type="button" data-act="shop">${esc(start.open)}</button><button class="btn secondary" type="button" data-act="choose">${esc(start.choose)}</button></div><span class="dropzone-note">${esc(start.note)}</span></div>${newest}</div>`;
}

function askHtml(ask) {
  return `<div class="mid"><div class="askbox"><b>${esc(ask.title)}</b><p>${esc(ask.text)}</p><div class="dropzone-buttons"><button class="btn primary" type="button" data-act="yes">${esc(ask.yes)}</button><button class="btn secondary" type="button" data-act="choose">${esc(ask.choose)}</button></div></div></div>`;
}

function renderCompare(s) {
  const c = s.compare;
  els.pickFile.hidden = !c;
  els.pickPeriod.hidden = Boolean(c);
  els.fileLabel.textContent = (c && c.file_label) || "";
  els.fileSpan.textContent = (c && c.file_span) || "";
  els.files.innerHTML = c ? options("file", c.files).replace(/data-pick="file"/g, 'data-act="file"') : "";
  els.warnings.innerHTML = ((c && c.warnings) || []).map((line) => `<span>${esc(line)}</span>`).join("");
  els.waits.hidden = !(c && c.switch);
  if (c && c.switch) {
    els.waitsBox.checked = c.switch.on;
    els.waitsLabel.textContent = c.switch.label;
  }
  els.action.hidden = !(c && c.action);
  els.action.textContent = (c && c.action) || "";
  els.action.disabled = Boolean(c && c.action_off);
  els.action.title = (c && c.action_off) || "";
}

function showMenus() {
  for (const menu of document.querySelectorAll(".menu")) {
    menu.hidden = menu.id !== `menu-${page.menu}`;
  }
}

function render() {
  const s = page.state || {};
  if (!s.tabs) return;
  page.stale = false;
  const active = document.activeElement;
  const focusedRow = active && active.dataset ? active.dataset.row : undefined;
  const focusedSort = active && active.dataset ? active.dataset.sort : undefined;
  const focusedCheck = active && active.dataset ? active.dataset.check : undefined;
  els.clientLabel.textContent = s.client_label;
  els.periodLabel.textContent = s.period_label;
  els.periodText.textContent = s.period_text;
  draw(els.menuClient, options("client", s.clients));
  draw(els.periods, options("period", s.periods));
  if (page.menu !== "period") {
    els.from.value = s.from;
    els.to.value = s.to;
  }
  els.reading.textContent = s.reading;
  els.offline.hidden = !s.offline;
  els.offline.textContent = s.offline;
  draw(els.tabs, s.tabs
    .map((tab) => `<button class="tab" type="button" role="tab" aria-selected="${Boolean(tab.on)}" data-pick="tab" data-value="${esc(tab.key)}">${esc(tab.label)}</button>`)
    .join(""));

  els.segments.hidden = !s.segments.length;
  els.segments.innerHTML = s.segments
    .map((g) => `<button class="segment" type="button" role="radio" aria-checked="${Boolean(g.on)}"${g.off ? ` disabled title="${esc(g.off)}"` : ""} data-pick="segment" data-value="${esc(g.key)}">${esc(g.label)}${g.count ? ` <span class="segment-count">${esc(g.count)}</span>` : ""}</button>`)
    .join("");
  els.pickStatus.hidden = !s.statuses.length;
  els.statusLabel.textContent = s.status_label || "";
  draw(els.menuStatus, options("status", s.statuses));
  els.onlyNever.hidden = !s.only_never;
  els.onlyNever.textContent = s.only_never ? `${s.only_never} ×` : "";
  els.pickCourier.hidden = !s.couriers.length;
  els.courierLabel.textContent = s.courier_label || "";
  draw(els.menuCourier, options("courier", s.couriers));
  // Status sits on the left; on To check the courier goes to the far side.
  els.toolsGap.hidden = !s.segments.length;
  renderCompare(s);
  els.tools.hidden = !(s.segments.length || s.statuses.length || s.couriers.length);

  const shown = `${s.tabs.findIndex((tab) => tab.on)}:${s.table ? s.table.id : ""}`;
  const scroll = shown === page.shown ? els.body.scrollTop : 0;
  page.shown = shown;
  if (s.compare && s.compare.start) els.body.innerHTML = startHtml(s.compare.start);
  else if (s.compare && s.compare.ask) els.body.innerHTML = askHtml(s.compare.ask);
  else if (s.empty) els.body.innerHTML = `<div class="empty">${esc(s.empty)}</div>`;
  else if (s.table) els.body.innerHTML = tableHtml(s.table);
  else if (s.charts.length) els.body.innerHTML = `<div class="charts">${s.charts.map(chartHtml).join("")}</div>`;
  else els.body.innerHTML = "";
  els.body.scrollTop = scroll;

  els.foot.textContent = s.foot;
  els.footRight.textContent = s.foot_right;
  els.showThem.hidden = !s.show_them;
  els.showThem.textContent = s.show_them;
  els.unreadable.innerHTML = s.unreadable.map((line) => `<span>${esc(line)}</span>`).join("");
  showMenus();
  if (focusedCheck !== undefined) document.querySelector(`[data-check="${CSS.escape(focusedCheck)}"]`)?.focus();
  else if (focusedRow !== undefined) document.querySelector(`[data-row="${CSS.escape(focusedRow)}"]`)?.focus();
  else if (focusedSort !== undefined) document.querySelector(`[data-sort="${CSS.escape(focusedSort)}"]`)?.focus();
  page.renders += 1;
  document.documentElement.dataset.renders = String(page.renders);
}

function onClick(event) {
  const find = (selector) => event.target.closest(selector);
  const bridge = page.bridge;
  let found;
  if ((found = find("[data-menu]"))) {
    page.menu = page.menu === found.dataset.menu ? "" : found.dataset.menu;
    showMenus();
    return;
  }
  if (find("#apply")) {
    if (els.from.value && els.to.value && els.from.value <= els.to.value) {
      page.menu = "";
      showMenus();
      if (bridge) bridge.dates(els.from.value, els.to.value);
    }
    return;
  }
  if (find(".menu") && !find("[data-pick]") && !find("[data-act]")) return;
  page.menu = "";
  showMenus();
  if (!bridge) return;
  // A box or an arrow sits in a row: they are asked first.
  if ((found = find("[data-check]"))) bridge.compare("tick", found.dataset.check);
  else if ((found = find("[data-open]"))) bridge.compare("open_shop", found.dataset.open);
  else if ((found = find("[data-act]"))) bridge.compare(found.dataset.act, found.dataset.value || "");
  else if (find("#waits-box")) bridge.compare("waits", "");
  else if (find("#waits")) return;
  else if ((found = find("[data-pick]"))) bridge.pick(found.dataset.pick, found.dataset.value);
  else if ((found = find("[data-sort]"))) bridge.sortBy(Number(found.dataset.sort));
  else if ((found = find("[data-row]"))) bridge.openRow(found.dataset.row);
  else if (find("#show-them")) bridge.pick("show_never", "");
  else if (find("#only-never")) bridge.pick("all_packed", "");
  else if (find("#export")) bridge.exportView();
}

function onKey(event) {
  if (event.key === "Escape" && page.menu) {
    page.menu = "";
    showMenus();
  } else if (event.key === "Enter" && event.target.tagName !== "BUTTON" && event.target.dataset && event.target.dataset.row && page.bridge) {
    page.bridge.openRow(event.target.dataset.row);
  }
}

function raiseToast(text) {
  els.toastText.textContent = text;
  els.toast.hidden = false;
  if (page.toastTimer !== null) clearTimeout(page.toastTimer);
  page.toastTimer = setTimeout(() => { els.toast.hidden = true; }, TOAST_MS);
}

function bind() {
  const ids = {
    clientLabel: "client-label", periodLabel: "period-label", periodText: "period-text",
    menuClient: "menu-client", periods: "periods", from: "from", to: "to", reading: "reading",
    offline: "offline", tabs: "tabs", tools: "tools", segments: "segments", pickStatus: "pick-status",
    statusLabel: "status-label", menuStatus: "menu-status", onlyNever: "only-never", toolsGap: "tools-gap",
    pickCourier: "pick-courier", courierLabel: "courier-label", menuCourier: "menu-courier", body: "body",
    foot: "foot", showThem: "show-them", footRight: "foot-right", unreadable: "unreadable",
    pickFile: "pick-file", pickPeriod: "pick-period", fileLabel: "file-label", fileSpan: "file-span",
    files: "files", warnings: "warnings", waits: "waits", waitsBox: "waits-box", waitsLabel: "waits-label",
    action: "action", themeVars: "theme-vars", toast: "toast", toastText: "toast-text",
  };
  for (const name of Object.keys(ids)) els[name] = document.getElementById(ids[name]);
  document.addEventListener("click", onClick);
  document.addEventListener("pointerdown", hold, true);
  document.addEventListener("pointerup", release, true);
  document.addEventListener("pointercancel", release, true);
  // A release that never arrives (a native popup took it) must not freeze the page.
  document.addEventListener("pointermove", (event) => { if (!event.buttons) release(); }, true);
  window.addEventListener("blur", release);
  document.addEventListener("keydown", onKey);
}

document.addEventListener("DOMContentLoaded", () => {
  bind();
  new QWebChannel(qt.webChannelTransport, (channel) => {
    const bridge = channel.objects.reports;
    page.bridge = bridge;
    applyStrings(bridge);
    const applyState = () => {
      page.state = bridge.state || {};
      if (page.held) page.stale = true;
      else render();
    };
    const applyTheme = () => {
      els.themeVars.textContent = bridge.themeCss;
      requestAnimationFrame(() => requestAnimationFrame(() => bridge.themeApplied()));
    };
    bridge.stateChanged.connect(applyState);
    bridge.themeCssChanged.connect(applyTheme);
    bridge.toastRaised.connect((text) => raiseToast(text));
    applyTheme();
    applyState();
    reportPaints(bridge);
    document.documentElement.dataset.bridge = "ready";
  });
});
