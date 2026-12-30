// The shops column on Today. Python words everything (gui/shop_counts.py) and
// sends it as bridge.state.shops; this only draws it. Loaded before today.js,
// which calls these and owns esc() and button().
"use strict";

const COUNTS_PER_LINE = 3;

function countHtml(count, i) {
  const at = `grid-column:${2 + (i % COUNTS_PER_LINE)};grid-row:${1 + Math.floor(i / COUNTS_PER_LINE)}`;
  const zero = count.value === 0 ? " zero" : "";
  const figure = count.reading
    ? `<span class="muted">${esc(count.reading)}</span>`
    : `<span class="shops-n">${esc(count.value)}</span>`;
  return `<span class="cnt${i ? "" : " first"}${zero}" style="${at}">${figure}<span>${esc(count.name)}</span></span>`;
}

// One reason shared by every failed count is said once; reasons that differ
// each go with their count. What was last read is in the tooltip.
function failureHtml(row, offline) {
  const failed = row.counts.filter((count) => count.error);
  if (!failed.length) return "";
  const named = row.counts.length > 1;
  const last = failed
    .filter((count) => count.last)
    .map((count) => (named ? `${count.name}. ${count.last}` : count.last))
    .join("\n");
  const shared = new Set(failed.map((count) => count.error)).size === 1;
  const why = shared
    ? esc(failed[0].error)
    : failed.map((count) => esc(`${count.name}: ${count.error}`)).join("<br>");
  const signIn = row.sign_in ? button("shop", row.key, "secondary compact", esc(t("Sign in")), offline) : "";
  return `<span class="shop-failed"><span class="shop-why" title="${esc(last)}">${why}</span>${signIn}</span>`;
}

function shopLine(row, offline) {
  const ok = row.counts.filter((count) => !count.error);
  // Said once when every count of the shop is in the same state.
  const waiting = ok.length > 1 && ok.every((count) => count.reading === ok[0].reading) && ok[0].reading;
  const counts = waiting
    ? `<span class="cnt wide muted">${esc(waiting)}</span>`
    : ok.map(countHtml).join("");
  const when = row.when ? `<span class="shop-when">${esc(row.when)}</span>` : "";
  return `<div class="shop-line"><span class="shop-name">${esc(row.name)}</span>${counts}${failureHtml(row, offline)}${when}</div>`;
}

function shopsCell(shops, client, offline) {
  const rows = shops.rows.filter((row) => row.client === client);
  const none = (shops.unread || []).includes(client)
    ? t("The shop setup couldn't be read.")
    : t("No shop set up");
  const lines = rows.length
    ? rows.map((row) => shopLine(row, offline)).join("")
    : `<div class="shop-line"><span class="shop-none">${esc(none)}</span></div>`;
  return `<div class="shopsc">${lines}</div>`;
}

function renderShopsHead(shops, offline) {
  document.getElementById("shops-head").hidden = !shops;
  if (!shops) return;
  document.getElementById("shops-header").textContent = shops.header || "";
  document.getElementById("shops-read").disabled = Boolean(offline || shops.busy);
}

function bindShops(bridge) {
  document.getElementById("shops-read").addEventListener("click", () => bridge() && bridge().readShops());
}
