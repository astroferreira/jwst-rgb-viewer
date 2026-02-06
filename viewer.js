const state = {
  total: 0,
  itemsByIndex: new Map(),
  loadedPages: new Set(),
  inflightPages: new Set(),
  pageSize: 240,
  minCardWidth: 220,
  gap: 0,
  columns: 1,
  cardWidth: 220,
  rowHeight: 220,
  totalRows: 0,
  pruneRadiusPages: 50,
  query: "",
  epoch: 0,
  detailCache: new Map(),
  detailEpoch: 0,
};

const qs = (id) => document.getElementById(id);

function fmtAny(v) {
  if (v === null || v === undefined) return "null";
  if (typeof v === "number") return Number.isFinite(v) ? String(v) : "null";
  if (typeof v === "boolean") return v ? "true" : "false";
  return String(v);
}

async function fetchJson(url) {
  const res = await fetch(url);
  const raw = await res.text();
  if (!res.ok) {
    let brief = raw.replace(/\s+/g, " ").trim().slice(0, 180);
    try {
      const parsed = raw ? JSON.parse(raw) : null;
      if (parsed && typeof parsed.error === "string" && parsed.error.trim()) {
        brief = parsed.error.trim();
      }
    } catch {
      // Ignore JSON parse errors here; keep plain-text fallback.
    }
    throw new Error(`${url} -> HTTP ${res.status}${brief ? ` (${brief})` : ""}`);
  }
  try {
    return raw ? JSON.parse(raw) : {};
  } catch {
    throw new Error(`${url} -> invalid JSON response`);
  }
}

function buildApiUrl(path, params = {}) {
  const usp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === "") return;
    usp.set(k, String(v));
  });
  const query = usp.toString();
  return query ? `${path}?${query}` : path;
}

function setQueryError(msg) {
  const el = qs("queryError");
  if (!el) return;
  if (!msg) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.textContent = msg;
}

function setActiveQuery(query) {
  const el = qs("activeQuery");
  if (!el) return;
  el.textContent = query || "(none)";
}

function detailPanelEl() {
  return qs("detailPanel");
}

function detailBackdropEl() {
  return qs("detailBackdrop");
}

function hideDetail() {
  const panel = detailPanelEl();
  const backdrop = detailBackdropEl();
  if (!panel || !backdrop) return;
  panel.classList.remove("open");
  panel.setAttribute("aria-hidden", "true");
  window.setTimeout(() => {
    if (!panel.classList.contains("open")) backdrop.hidden = true;
  }, 260);
}

function showDetailShell() {
  const panel = detailPanelEl();
  const backdrop = detailBackdropEl();
  if (!panel || !backdrop) return;
  backdrop.hidden = false;
  panel.setAttribute("aria-hidden", "false");
  panel.classList.add("open");
}

function renderDetailRows(item) {
  const meta = qs("detailMeta");
  if (!meta) return;
  meta.innerHTML = "";
  Object.keys(item).forEach((key) => {
    const row = document.createElement("div");
    row.className = "detail-row";
    const k = document.createElement("div");
    k.className = "detail-key";
    k.textContent = key;
    const v = document.createElement("div");
    v.className = "detail-val";
    v.textContent = fmtAny(item[key]);
    row.appendChild(k);
    row.appendChild(v);
    meta.appendChild(row);
  });
}

async function fetchDetail(id) {
  if (state.detailCache.has(id)) return state.detailCache.get(id);
  const payload = await fetchJson(buildApiUrl("/api/item", { id }));
  if (!payload || !payload.item) throw new Error(`No detail returned for id=${id}`);
  state.detailCache.set(id, payload.item);
  return payload.item;
}

async function openDetail(id) {
  const title = qs("detailTitle");
  const img = qs("detailImage");
  const meta = qs("detailMeta");
  if (!title || !img || !meta) return;

  state.detailEpoch += 1;
  const epoch = state.detailEpoch;
  showDetailShell();
  title.textContent = `Source ${id}`;
  img.removeAttribute("src");
  meta.innerHTML = '<div class="detail-loading">Loading source detail...</div>';

  try {
    const item = await fetchDetail(id);
    if (epoch !== state.detailEpoch) return;
    title.textContent = String(item.id || id);
    if (item.url) {
      img.src = item.url;
    } else {
      img.removeAttribute("src");
    }
    renderDetailRows(item);
  } catch (err) {
    if (epoch !== state.detailEpoch) return;
    meta.innerHTML = "";
    const div = document.createElement("div");
    div.className = "detail-error";
    div.textContent = err.message || String(err);
    meta.appendChild(div);
  }
}

function applyMeta(meta) {
  state.total = Number(meta.total || 0);
  qs("totalCount").textContent = String(state.total);
}

function clearLoadedState() {
  state.itemsByIndex.clear();
  state.loadedPages.clear();
  state.inflightPages.clear();
  qs("cards").innerHTML = "";
}

function updateLayout() {
  const scroller = qs("scroller");
  const canvas = qs("canvas");
  const w = scroller.clientWidth;
  const columns = Math.max(1, Math.floor((w + state.gap) / (state.minCardWidth + state.gap)));
  const cardWidth = Math.floor((w - (columns - 1) * state.gap) / columns);
  state.columns = columns;
  state.cardWidth = cardWidth;
  state.rowHeight = cardWidth + state.gap;
  state.totalRows = Math.ceil(state.total / state.columns);
  canvas.style.height = `${Math.max(0, state.totalRows * state.rowHeight)}px`;
}

function getVisibleRange() {
  const scroller = qs("scroller");
  const top = scroller.scrollTop;
  const h = scroller.clientHeight;
  const firstRow = Math.max(0, Math.floor(top / state.rowHeight) - 3);
  const lastRow = Math.max(firstRow, Math.ceil((top + h) / state.rowHeight) + 3);
  const start = Math.max(0, firstRow * state.columns);
  const end = Math.min(state.total, (lastRow + 1) * state.columns);
  return { start, end };
}

async function ensureRange(start, end, epoch) {
  if (epoch !== state.epoch) return;
  if (start >= end) return;
  const firstPage = Math.floor(start / state.pageSize);
  const lastPage = Math.floor((end - 1) / state.pageSize);
  const tasks = [];
  for (let p = firstPage; p <= lastPage; p += 1) {
    const inflightKey = `${epoch}:${p}`;
    if (state.loadedPages.has(p) || state.inflightPages.has(inflightKey)) continue;
    state.inflightPages.add(inflightKey);
    const offset = p * state.pageSize;
    const url = buildApiUrl("/api/items", {
      offset,
      limit: state.pageSize,
      q: state.query,
    });
    tasks.push(
      fetchJson(url)
        .then((payload) => {
          if (epoch !== state.epoch) return;
          const items = Array.isArray(payload.items) ? payload.items : [];
          items.forEach((item) => {
            if (typeof item.index === "number") state.itemsByIndex.set(item.index, item);
          });
          state.loadedPages.add(p);
        })
        .catch((err) => {
          if (epoch !== state.epoch) return;
          setQueryError(err.message || String(err));
        })
        .finally(() => {
          state.inflightPages.delete(inflightKey);
        })
    );
  }
  if (tasks.length) await Promise.all(tasks);
}

function pruneFarPages(start, end) {
  const center = Math.floor((start + end) / 2);
  const centerPage = Math.floor(center / state.pageSize);
  const keepMin = centerPage - state.pruneRadiusPages;
  const keepMax = centerPage + state.pruneRadiusPages;

  for (const p of Array.from(state.loadedPages)) {
    if (p >= keepMin && p <= keepMax) continue;
    state.loadedPages.delete(p);
    const offset = p * state.pageSize;
    for (let i = offset; i < offset + state.pageSize; i += 1) {
      state.itemsByIndex.delete(i);
    }
  }
}

function makeCard(index, item) {
  const row = Math.floor(index / state.columns);
  const col = index % state.columns;
  const x = col * (state.cardWidth + state.gap);
  const y = row * state.rowHeight;

  const card = document.createElement("article");
  card.className = "card";
  card.style.left = `${x}px`;
  card.style.top = `${y}px`;
  card.style.width = `${state.cardWidth}px`;
  card.style.height = `${state.cardWidth}px`;

  const img = document.createElement("img");
  img.width = state.cardWidth;
  img.height = state.cardWidth;
  img.loading = "lazy";
  img.decoding = "async";

  if (!item) {
    img.className = "placeholder";
  } else {
    card.classList.add("is-clickable");
    if (item.id !== undefined && item.id !== null) card.dataset.itemId = String(item.id);
    img.src = item.url;
  }
  card.appendChild(img);
  return card;
}

function renderRange(start, end) {
  const cards = qs("cards");
  cards.innerHTML = "";
  for (let i = start; i < end; i += 1) {
    cards.appendChild(makeCard(i, state.itemsByIndex.get(i)));
  }
}

let ticking = false;
async function scheduleRender() {
  if (ticking) return;
  ticking = true;
  const epoch = state.epoch;
  window.requestAnimationFrame(async () => {
    ticking = false;
    if (epoch !== state.epoch) return;
    const { start, end } = getVisibleRange();
    await ensureRange(start, end, epoch);
    if (epoch !== state.epoch) return;
    pruneFarPages(start, end);
    renderRange(start, end);
  });
}

async function applyQuery(rawQuery, opts = {}) {
  const query = String(rawQuery || "").trim();
  setQueryError("");
  const meta = await fetchJson(buildApiUrl("/api/meta", { q: query }));

  state.epoch += 1;
  state.query = query;
  setActiveQuery(query);
  clearLoadedState();
  applyMeta(meta);

  updateLayout();
  const scroller = qs("scroller");
  if (!opts.preserveScroll) scroller.scrollTop = 0;
  await scheduleRender();
}

function bindQueryControls() {
  const form = qs("queryForm");
  const input = qs("queryInput");
  if (!form || !input) return;

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await applyQuery(input.value);
    } catch (err) {
      setQueryError(err.message || String(err));
    }
  });
}

function bindDetailPanelControls() {
  const closeBtn = qs("detailClose");
  const backdrop = detailBackdropEl();
  if (closeBtn) closeBtn.addEventListener("click", hideDetail);
  if (backdrop) backdrop.addEventListener("click", hideDetail);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") hideDetail();
  });
}

function bindCardInteractions() {
  const cards = qs("cards");
  if (!cards) return;
  cards.addEventListener("click", (ev) => {
    if (!(ev.target instanceof Element)) return;
    const card = ev.target.closest(".card");
    if (!card) return;
    const id = card.dataset.itemId;
    if (!id) return;
    openDetail(id);
  });
}

async function boot() {
  setActiveQuery("");
  bindQueryControls();
  bindCardInteractions();
  bindDetailPanelControls();
  const scroller = qs("scroller");
  scroller.addEventListener("scroll", scheduleRender, { passive: true });
  window.addEventListener("resize", () => {
    updateLayout();
    scheduleRender();
  });
  await applyQuery("");
}

boot().catch((err) => {
  console.error("Gallery boot failed", err);
  setQueryError(err.message || String(err));
});
