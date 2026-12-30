// The Shops window. Python holds the drafts and words every value
// (gui/shops_state.py) and sends them as bridge.state; this file draws them and
// reports what was done. Only which menu is open lives here.
"use strict";

const els = {};
const TOAST_MS = 4000;
const page = { bridge: null, state: { shops: [] }, shop: 0, open: "", renders: 0, toastTimer: null };
const TICK = '<svg class="check" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';
const BIN = '<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2m3 0-1 14H6L5 6m5 5v5m4-5v5"/></svg>';

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function edit(action, ...args) {
  if (page.bridge) page.bridge.edit(action, args);
}

function chipHtml(count, chip) {
  const id = `${count.id}-${chip.key}`;
  const open = page.open === id;
  const many = chip.key === "statuses";
  let menu = "";
  if (open) {
    const items = chip.options
      .map((o) => `<button id="opt-${esc(id)}-${esc(o.value)}" class="menu-item" type="button" role="${many ? "menuitemcheckbox" : "menuitemradio"}" aria-checked="${o.checked}" data-count="${count.id}" data-key="${chip.key}" data-value="${esc(o.value)}">${TICK}<span>${esc(o.label)}</span></button>`)
      .join("");
    const custom = chip.key === "days"
      ? `<div class="menu-separator"></div><label class="custom"><span>${esc(t("Last"))}</span><input id="custom-${count.id}" class="field" type="number" min="1" max="365" value="${esc(chip.custom)}" data-count="${count.id}"><span>${esc(t("days"))}</span></label>`
      : "";
    menu = `<div class="menu" role="menu">${items}${custom}</div>`;
  }
  return `<span class="menu-anchor"><button id="chip-${esc(id)}" class="btn secondary pick" type="button" aria-haspopup="menu" aria-expanded="${open}" data-chip="${esc(id)}"><span class="what">${esc(chip.label)}</span><b>${esc(chip.value)}</b><span class="what" aria-hidden="true">▾</span></button>${menu}</span>`;
}

function countHtml(count) {
  const name = esc(t("Name, e.g. To ship"));
  const remove = esc(t("Remove count"));
  return `<div class="count">
    <input id="count-${count.id}" class="field" type="text" autocomplete="off" spellcheck="false" placeholder="${name}" aria-label="${name}" value="${esc(count.name)}" data-count="${count.id}">
    <span class="number">${esc(count.number)}</span>
    <button id="remove-${count.id}" class="btn ghost icon" type="button" title="${remove}" aria-label="${remove}" data-remove="${count.id}">${BIN}</button>
    <div class="chips">${count.chips.map((chip) => chipHtml(count, chip)).join("")}</div>
  </div>`;
}

// A field the person is in keeps what they typed: Python may be one key behind.
function fill(input, value) {
  if (document.activeElement !== input) input.value = value;
}

function placeMenu() {
  const menu = document.querySelector(".menu");
  if (!menu) return;
  const pane = els.pane.getBoundingClientRect();
  const box = menu.getBoundingClientRect();
  const anchor = menu.parentElement.getBoundingClientRect();
  if (box.bottom > pane.bottom && anchor.top - pane.top > box.height) menu.classList.add("up");
  else if (box.bottom > pane.bottom) menu.scrollIntoView({ block: "nearest" });
  if (box.right > pane.right) menu.classList.add("left");
}

function render() {
  const s = page.state || {};
  const shop = s.shop;
  const active = document.activeElement;
  const focus = active && active.id;
  const typed = active && active.tagName === "INPUT" ? active.value : null;
  const caret = typed === null || active.selectionStart === null ? null : [active.selectionStart, active.selectionEnd];
  els.shopList.innerHTML = (s.shops || [])
    .map((item, i) => `<button id="shop-${i}" class="shop-item" type="button" aria-current="${i === s.current}" data-index="${i}"><span>${esc(item.name)}</span><small>${esc(item.kind)}</small></button>`)
    .join("");
  els.none.hidden = Boolean(shop);
  els.shop.hidden = !shop;
  els.removeShop.disabled = !shop;
  els.error.textContent = s.error || "";
  els.hint.hidden = Boolean(s.error);
  if (shop) {
    page.shop = shop.id;
    fill(els.name, shop.name);
    fill(els.address, shop.address);
    els.address.placeholder = shop.hint;
    for (const segment of els.type.children) {
      segment.setAttribute("aria-checked", String(segment.dataset.type === shop.type));
    }
    els.note.textContent = shop.note;
    els.problem.textContent = shop.error;
    els.signIn.hidden = !shop.sign_in;
    els.test.disabled = shop.reading;
    els.counts.innerHTML = shop.counts.map(countHtml).join("");
  }
  const again = focus && document.getElementById(focus);
  if (again && again !== document.activeElement) {
    if (typed !== null) again.value = typed;
    again.focus({ preventScroll: true });
    if (caret) again.setSelectionRange(...caret);
  }
  placeMenu();
  page.renders += 1;
  document.documentElement.dataset.renders = String(page.renders);
}

function setMenu(id, focusId) {
  page.open = id;
  render();
  const target = focusId
    ? document.getElementById(focusId)
    : document.querySelector('.menu [aria-checked="true"]') || document.querySelector(".menu .menu-item");
  if (target) target.focus({ preventScroll: true });
}

function onCountsClick(event) {
  const chip = event.target.closest("[data-chip]");
  if (chip) {
    setMenu(page.open === chip.dataset.chip ? "" : chip.dataset.chip, page.open === chip.dataset.chip ? chip.id : "");
    return;
  }
  const item = event.target.closest(".menu-item");
  if (item) {
    const { count, key, value } = item.dataset;
    if (key === "statuses") {
      edit("toggle_status", Number(count), value);
    } else {
      setMenu("", `chip-${count}-${key}`);
      edit("set_filter", Number(count), key, value);
    }
    return;
  }
  const remove = event.target.closest("[data-remove]");
  if (remove) edit("remove_count", Number(remove.dataset.remove));
}

function onKeys(event) {
  if (!page.open) {
    // As in every small window: Esc closes it.
    if (event.key === "Escape" && page.bridge) page.bridge.closeWindow();
    return;
  }
  if (event.key === "Escape") {
    setMenu("", `chip-${page.open}`);
  } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    const items = [...document.querySelectorAll(".menu .menu-item")];
    const at = items.indexOf(document.activeElement);
    const step = event.key === "ArrowDown" ? 1 : -1;
    items[(at + step + items.length) % items.length].focus();
  } else {
    return;
  }
  event.preventDefault();
}

function raiseToast(text) {
  els.toastText.textContent = text;
  els.toast.hidden = false;
  if (page.toastTimer !== null) clearTimeout(page.toastTimer);
  page.toastTimer = setTimeout(() => { els.toast.hidden = true; }, TOAST_MS);
}

function bind() {
  const ids = {
    shopList: "shop-list", addShop: "add-shop", none: "none", shop: "shop", name: "name",
    type: "type", address: "address", note: "note", problem: "problem", signIn: "sign-in",
    test: "test", counts: "counts", addCount: "add-count", removeShop: "remove-shop",
    error: "error", hint: "hint", close: "close", save: "save", themeVars: "theme-vars",
    toast: "toast", toastText: "toast-text",
  };
  for (const name of Object.keys(ids)) els[name] = document.getElementById(ids[name]);
  els.pane = document.querySelector(".pane");
  els.shopList.addEventListener("click", (event) => {
    const item = event.target.closest("[data-index]");
    if (item) edit("select", Number(item.dataset.index));
  });
  els.addShop.addEventListener("click", () => edit("add_shop"));
  els.removeShop.addEventListener("click", () => edit("remove_shop"));
  els.addCount.addEventListener("click", () => edit("add_count"));
  els.type.addEventListener("click", (event) => {
    const segment = event.target.closest("[data-type]");
    if (segment) edit("set_type", segment.dataset.type);
  });
  els.name.addEventListener("input", () => {
    edit("set_name", page.shop, els.name.value);
    // The list shows the name as it is typed, without a redraw.
    const label = document.querySelector('.shop-item[aria-current="true"] span');
    if (label && els.name.value) label.textContent = els.name.value;
  });
  els.address.addEventListener("input", () => edit("set_address", page.shop, els.address.value));
  els.counts.addEventListener("click", onCountsClick);
  els.counts.addEventListener("input", (event) => {
    const input = event.target;
    if (input.type === "text") edit("set_count_name", Number(input.dataset.count), input.value);
  });
  // A typed number of days applies on Enter or on leaving the box.
  els.counts.addEventListener("change", (event) => {
    const input = event.target;
    const days = Number(input.value);
    if (input.type !== "number" || !Number.isInteger(days) || days < 1 || days > 365) return;
    const id = input.dataset.count;
    setMenu("", `chip-${id}-days`);
    edit("set_filter", Number(id), "days", String(days));
  });
  els.test.addEventListener("click", () => page.bridge && page.bridge.testRead());
  els.signIn.addEventListener("click", () => page.bridge && page.bridge.signIn());
  els.save.addEventListener("click", () => page.bridge && page.bridge.save());
  els.close.addEventListener("click", () => page.bridge && page.bridge.closeWindow());
  document.addEventListener("keydown", onKeys);
  document.addEventListener("mousedown", (event) => {
    if (!page.open || event.target.closest(".menu-anchor")) return;
    // Only the menu goes: redrawing here would take away what is being pressed.
    const menu = document.querySelector(".menu");
    page.open = "";
    if (menu) {
      menu.parentElement.querySelector("[data-chip]").setAttribute("aria-expanded", "false");
      menu.remove();
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bind();
  new QWebChannel(qt.webChannelTransport, (channel) => {
    const bridge = channel.objects.shops;
    page.bridge = bridge;
    applyStrings(bridge);
    const applyState = () => {
      page.state = bridge.state || { shops: [] };
      render();
    };
    const applyTheme = () => {
      els.themeVars.textContent = bridge.themeCss;
      requestAnimationFrame(() => requestAnimationFrame(() => bridge.themeApplied()));
    };
    bridge.stateChanged.connect(applyState);
    bridge.themeCssChanged.connect(applyTheme);
    bridge.toastRaised.connect(raiseToast);
    applyTheme();
    applyState();
    reportPaints(bridge);
    document.documentElement.dataset.bridge = "ready";
  });
});
