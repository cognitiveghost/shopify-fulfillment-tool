// The "Waiting in shops" card on Today. Python words everything
// (gui/shop_counts.py) and sends it as bridge.state.shops; this only draws it.
// Loaded before today.js, which calls renderShops and bindShops and owns esc().
"use strict";

function shopCell(cell) {
  if (cell.none) return '<td class="muted">–</td>';
  if (cell.reading) return `<td class="muted">${esc(cell.reading)}</td>`;
  if (cell.error) {
    const last = cell.last ? ` ${esc(cell.last)}` : "";
    return `<td><span class="badge danger">${esc(t("Couldn't read"))}</span><span class="shops-why">${esc(cell.error)}${last}</span></td>`;
  }
  const when = cell.when ? `<span class="shops-why">${esc(cell.when)}</span>` : "";
  return `<td><span class="shops-n">${esc(cell.value)}</span>${when}</td>`;
}

function renderShops(shops, offline) {
  const card = document.getElementById("shops");
  const rows = (shops && shops.rows) || [];
  card.hidden = !rows.length;
  if (!rows.length) return;
  document.getElementById("shops-header").textContent = shops.header || "";
  const read = document.getElementById("shops-read");
  read.disabled = Boolean(offline || shops.busy);
  const head = shops.columns.map((name) => `<th>${esc(name)}</th>`).join("");
  let client = null;
  const body = rows
    .map((row) => {
      const first = row.client !== client;
      client = row.client;
      const signIn = row.sign_in
        ? `<button class="btn secondary" type="button" data-shop="${esc(row.key)}"${offline ? " disabled" : ""}>${esc(t("Open and sign in"))}</button>`
        : "";
      return `<tr><td class="client">${first ? esc(row.client) : ""}</td><td>${esc(row.shop)}</td>${row.cells.map(shopCell).join("")}<td class="shops-step">${signIn}</td></tr>`;
    })
    .join("");
  document.getElementById("shops-table").innerHTML =
    `<thead><tr><th>${esc(t("Client"))}</th><th>${esc(t("Shop"))}</th>${head}<th></th></tr></thead><tbody>${body}</tbody>`;
}

function bindShops(bridge) {
  document.getElementById("shops-read").addEventListener("click", () => bridge() && bridge().readShops());
  document.getElementById("shops-table").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-shop]");
    if (button && bridge()) bridge().signInShop(button.dataset.shop);
  });
}
