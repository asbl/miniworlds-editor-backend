/* Öffentliche Galerie (gallery.miniworlds.opencoding.de) — Vanilla JS, CSP: nur externe Dateien */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const categoryLabel = value => ({ processing: "Processing", objects_first: "Objects First", classes_first: "Classes First" })[value] || value;
  let active;
  const state = { q: "", category: "", source: "", sort: "newest", offset: 0, limit: 24, total: 0, loading: false };
  const grid = $("g-grid"), statusEl = $("g-status"), moreBtn = $("g-more");

  async function load(reset) {
    if (!reset && state.loading) return;
    if (reset) {
      active?.abort();
      state.offset = 0;
      grid.replaceChildren();
    }
    const request = new AbortController();
    active = request;
    state.loading = true;
    moreBtn.hidden = true;
    const params = new URLSearchParams({ q: state.q, category: state.category, source: state.source, sort: state.sort, limit: String(state.limit), offset: String(state.offset) });
    try {
      const response = await fetch("/api/gallery?" + params, { signal: request.signal });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (request !== active) return;
      state.total = data.total;
      const catSel = $("g-category");
      catSel.replaceChildren(new Option("Alle", ""), ...data.categories.map(c => new Option(categoryLabel(c), c)));
      catSel.value = state.category;
      render(data.entries);
      state.offset += data.entries.length;
      moreBtn.hidden = state.offset >= state.total;
      statusEl.textContent = data.total ? `${data.total} Beispiel${data.total === 1 ? "" : "e"}` : "Keine Beispiele gefunden.";
    } catch (error) {
      if (request === active) statusEl.textContent = "Die Galerie kann gerade nicht geladen werden.";
    } finally {
      if (request === active) state.loading = false;
    }
  }

  function card(e) {
    const el = document.createElement("article");
    el.className = "gallery-card";
    const img = document.createElement("img");
    img.src = e.cover_url; img.alt = ""; img.loading = "lazy";
    img.onerror = () => { img.replaceWith(Object.assign(document.createElement("div"), { className: "gallery-cover-fallback", textContent: "miniworlds" })); };
    const body = document.createElement("div"); body.className = "gallery-card-body";
    body.innerHTML = `<h3>${esc(e.title)}</h3>
      <p class="muted">${esc(categoryLabel(e.category || "Allgemein"))}${e.category === "processing" && e.tags.includes("objects_first") ? ' · <span class="gallery-method">Objects First</span>' : ""}${e.author_alias ? " · von " + esc(e.author_alias) : ""}${e.license ? " · " + esc(e.license) : ""}</p>
      <p>${esc(e.short_description || "")}</p>`;
    const actions = document.createElement("p"); actions.className = "gallery-card-actions";
    if (e.player_url) { const a = document.createElement("a"); a.href = e.player_url; a.textContent = "▶ Starten"; a.className = "button"; actions.append(a); }
    if (e.edit_url) { const a = document.createElement("a"); a.href = e.edit_url; a.textContent = "Bearbeiten"; a.className = "button secondary"; a.target = "_blank"; a.rel = "noopener"; actions.append(a); }
    if (e.page_url) { const a = document.createElement("a"); a.href = e.page_url; a.textContent = "Ansehen"; a.className = "button secondary"; actions.append(a); }
    if (e.github_url) { const a = document.createElement("a"); a.href = e.github_url; a.textContent = "GitHub"; a.target = "_blank"; a.rel = "noopener"; a.className = "button secondary"; actions.append(a); }
    const report = document.createElement("button"); report.type = "button"; report.className = "secondary"; report.textContent = "Melden";
    report.addEventListener("click", () => { const f = $("g-report-form"); f.slug.value = e.slug; f.closest("details").open = true; });
    actions.append(report);
    body.append(actions);
    el.append(img, body);
    return el;
  }

  function render(entries) { for (const e of entries) grid.append(card(e)); }

  $("g-search").addEventListener("click", () => { state.q = $("g-q").value.trim(); state.category = $("g-category").value; state.source = $("g-source").value; state.sort = $("g-sort").value; load(true); });
  $("g-q").addEventListener("input", () => { state.q = $("g-q").value.trim(); load(true); });
  for (const id of ["g-category", "g-source", "g-sort"]) $(id).addEventListener("change", () => { state.category = $("g-category").value; state.source = $("g-source").value; state.sort = $("g-sort").value; load(true); });
  moreBtn.addEventListener("click", () => load(false));
  $("g-report-form").addEventListener("submit", async event => {
    event.preventDefault();
    const f = event.target;
    const response = await fetch(`/api/gallery/${encodeURIComponent(f.slug.value)}/report`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: f.reason.value }) });
    $("g-report-msg").textContent = response.ok ? "Danke für die Meldung." : "Meldung fehlgeschlagen.";
    if (response.ok) f.reset();
  });
  load(true);
})();
