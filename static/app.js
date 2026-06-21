"use strict";

// --- elements ---------------------------------------------------------------
const input   = document.getElementById("q");
const list    = document.getElementById("suggestions");
const spinner = document.getElementById("spinner");
const goBtn   = document.getElementById("go");
const modeBox = document.getElementById("mode");
const errBox  = document.getElementById("error");
const result  = document.getElementById("result");
const trendEl = document.getElementById("trending-list");
const statsEl = document.getElementById("stats");

let suggestions = [];   // current dropdown items
let activeIdx = -1;     // keyboard highlight
let seq = 0;            // request sequence guard against out-of-order responses

const DEBOUNCE_MS = 120;
const fmt = (n) => Intl.NumberFormat().format(n);

// --- suggestions ------------------------------------------------------------
const debounce = (fn, ms) => {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
};

async function fetchSuggestions() {
  const q = input.value;
  const mine = ++seq;
  spinner.classList.remove("hidden");
  try {
    const mode = modeBox.checked ? "&mode=enhanced" : "";
    const res = await fetch(`/suggest?q=${encodeURIComponent(q)}${mode}`);
    if (!res.ok) throw new Error(`suggest failed (${res.status})`);
    const data = await res.json();
    if (mine !== seq) return;       // a newer keystroke already fired
    suggestions = data.suggestions || [];
    renderSuggestions(q);
    clearError();
  } catch (e) {
    if (mine === seq) showError(e.message);
  } finally {
    if (mine === seq) spinner.classList.add("hidden");
  }
}

function renderSuggestions(q) {
  list.innerHTML = "";
  activeIdx = -1;
  if (!suggestions.length) { closeList(); return; }
  const pfx = q.trim().toLowerCase();
  for (const s of suggestions) {
    const li = document.createElement("li");
    li.setAttribute("role", "option");
    const text = document.createElement("span");
    text.className = "text";
    // highlight the matched prefix
    if (pfx && s.query.toLowerCase().startsWith(pfx)) {
      const m = document.createElement("span");
      m.className = "match";
      m.textContent = s.query.slice(0, pfx.length);
      text.append(m, document.createTextNode(s.query.slice(pfx.length)));
    } else {
      text.textContent = s.query;
    }
    const cnt = document.createElement("span");
    cnt.className = "count";
    cnt.textContent = fmt(s.count);
    li.append(text, cnt);
    li.addEventListener("mousedown", (ev) => { ev.preventDefault(); submit(s.query); });
    list.appendChild(li);
  }
  openList();
}

function openList()  { list.classList.remove("hidden"); input.setAttribute("aria-expanded", "true"); }
function closeList() { list.classList.add("hidden");  input.setAttribute("aria-expanded", "false"); activeIdx = -1; }

function highlight(idx) {
  const items = [...list.children];
  items.forEach((el, i) => el.classList.toggle("active", i === idx));
  if (idx >= 0 && items[idx]) items[idx].scrollIntoView({ block: "nearest" });
  activeIdx = idx;
}

// --- search submission ------------------------------------------------------
async function submit(query) {
  const q = (query ?? input.value).trim();
  if (!q) { showError("Type something to search."); return; }
  input.value = q;
  closeList();
  try {
    const res = await fetch("/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `search failed (${res.status})`);
    result.classList.remove("hidden");
    result.innerHTML = `<b>${data.status}</b>: “${data.query}” &middot; count now ${fmt(data.count)}`;
    clearError();
    loadTrending();
    loadStats();
  } catch (e) {
    showError(e.message);
  }
}

// --- trending ---------------------------------------------------------------
async function loadTrending() {
  try {
    const res = await fetch("/trending");
    if (!res.ok) return;                 // endpoint not available yet — leave default
    const data = await res.json();
    const items = data.trending || [];
    if (!items.length) return;
    trendEl.innerHTML = "";
    items.forEach((it, i) => {
      const li = document.createElement("li");
      const rank = `<span class="rank">${i + 1}</span>`;
      const q = `<span class="q">${it.query}</span>`;
      const delta = it.recent ? `<span class="delta">+${fmt(it.recent)} recent</span>` : "";
      li.innerHTML = rank + q + delta;
      li.addEventListener("click", () => { input.value = it.query; submit(it.query); });
      trendEl.appendChild(li);
    });
  } catch { /* trending is best-effort */ }
}

// --- stats footer -----------------------------------------------------------
async function loadStats() {
  try {
    const res = await fetch("/stats");
    if (!res.ok) return;
    const s = await res.json();
    const c = s.cache;
    const parts = [`${fmt(s.store.rows)} queries indexed`];
    if (c) parts.push(`cache hit-rate ${(c.hit_rate * 100).toFixed(1)}%`);
    parts.push(`primary writes ${fmt(s.store.primary_writes)}`);
    statsEl.textContent = parts.join("  ·  ");
  } catch { /* ignore */ }
}

// --- error helpers ----------------------------------------------------------
function showError(msg) { errBox.textContent = msg; errBox.classList.remove("hidden"); }
function clearError()   { errBox.classList.add("hidden"); }

// --- events -----------------------------------------------------------------
const debouncedFetch = debounce(fetchSuggestions, DEBOUNCE_MS);
input.addEventListener("input", debouncedFetch);
input.addEventListener("focus", () => { if (suggestions.length) openList(); });

input.addEventListener("keydown", (e) => {
  const open = !list.classList.contains("hidden");
  switch (e.key) {
    case "ArrowDown":
      e.preventDefault();
      if (!open) { fetchSuggestions(); return; }
      highlight(Math.min(activeIdx + 1, suggestions.length - 1));
      break;
    case "ArrowUp":
      e.preventDefault();
      highlight(Math.max(activeIdx - 1, -1));
      break;
    case "Enter":
      if (open && activeIdx >= 0) submit(suggestions[activeIdx].query);
      else submit();
      break;
    case "Escape":
      closeList();
      break;
  }
});

document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-box")) closeList();
});
goBtn.addEventListener("click", () => submit());
modeBox.addEventListener("change", fetchSuggestions);

// --- boot -------------------------------------------------------------------
loadTrending();
loadStats();
setInterval(loadTrending, 15000);
