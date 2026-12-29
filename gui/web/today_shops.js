// The "Shops" side card on Today. Python words everything
// (gui/shop_counts.py) and sends it as bridge.state.shops; this only draws it.
// Loaded before today.js, which calls renderShops and bindShops and owns esc().
"use strict";

function shopCount(count) {
  if (count.error) return "";
  const figure = count.reading
    ? `<span class="muted">${esc(count.reading)}</span>`
    : `<span><span class="shops-n">${esc(count.value)}</span>${count.when ? `<span class="shop-when">${esc(count.when)}</span>` : ""}</span>`;
  return `<div class="shop-count"><span>${esc(count.name)}</span>${figure}</div>`;
}

// One reason shared by every failed count is said once, then what each last
// read. Reasons that differ each go with their count.
function shopFailures(row, offline) {
  const failed = row.counts.filter((count) => count.error);
  if (!failed.length) return "";
  const named = row.counts.length > 1;
  const reasons = new Set(failed.map((count) => count.error));
  const why = reasons.size === 1 ? `<span class="shop-why">${esc(failed[0].error)}</span>` : "";
  const lines = failed
    .map((count) => {
      const last = named ? [count.name, count.last].filter(Boolean).join(". ") : count.last;
      const own = why ? "" : `<span class="shop-why">${esc(count.error)}</span>`;
      return (last ? `<span class="shop-last">${esc(last)}</span>` : "") + own;
    })
    .join("");
  const signIn = row.sign_in
    ? `<button class="btn secondary compact" type="button" data-shop="${esc(row.key)}"${offline ? " disabled" : ""}>${esc(t("Sign in"))}</button>`
    : "";
  return `<div class="shop-failed"><div>${why}${lines}</div>${signIn}</div>`;
}

function renderShops(shops, offline) {
  const card = document.getElementById("shops");
  const rows = (shops && shops.rows) || [];
  card.hidden = !rows.length;
  card.parentElement.classList.toggle("with-shops", rows.length > 0);
  if (!rows.length) return;
  document.getElementById("shops-header").textContent = shops.header || "";
  document.getElementById("shops-header").hidden = !shops.header;
  const read = document.getElementById("shops-read");
  read.disabled = Boolean(offline || shops.busy);
  const list = document.getElementById("shops-table");
  const scroll = list.scrollTop;
  list.innerHTML = rows
    .map((row) => `<div class="shop"><div class="shop-name">${esc(row.title)}</div>${row.counts.map(shopCount).join("")}${shopFailures(row, offline)}</div>`)
    .join("");
  list.scrollTop = scroll;
}

function bindShops(bridge) {
  document.getElementById("shops-read").addEventListener("click", () => bridge() && bridge().readShops());
  document.getElementById("shops-table").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-shop]");
    if (button && bridge()) bridge().signInShop(button.dataset.shop);
  });
}
