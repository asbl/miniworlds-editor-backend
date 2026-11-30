/* Öffentliche Galerie (gallery.miniworlds.opencoding.de) — Vanilla JS, CSP: nur externe Dateien */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const state = { q: "", category: "", source: "", sort: "newest", offset: 0, limit: 24, total: 0, loading: false };
  const grid = $("g-grid"), statusEl = $("g-status"), moreBtn = $("g-more");
  const reportDialog = $("g-report"), reportForm = $("g-report-form"), reportMsg = $("g-report-msg");

  const icons = {
    play: '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false"><path d="M4.5 2.6v10.8c0 .7.8 1.1 1.4.7l8.6-5.4c.5-.3.5-1.1 0-1.4L5.9 1.9c-.6-.4-1.4 0-1.4.7z" fill="currentColor"/></svg>',
    edit: '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false"><path d="M11.3 2.2l2.5 2.5L5.3 13.2l-3.1.9.9-3.1z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>',
    github: '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false"><path fill="currentColor" d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>',
    flag: '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false"><path d="M4 1.5v13M4 2.5h8.5l-2 3 2 3H4" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/></svg>',
  };

  async function load(reset) {
    if (state.loading) return;
    state.loading = true;
    if (reset) { state.offset = 0; grid.replaceChildren(); }
    const params = new URLSearchParams({ q: state.q, category: state.category, source: state.source, sort: state.sort, limit: String(state.limit), offset: String(state.offset) });
    const response = await fetch("/api/gallery?" + params);
    if (!response.ok) { statusEl.textContent = "Die Galerie kann gerade nicht geladen werden."; state.loading = false; return; }
    const data = await response.json();
    state.total = data.total;
    const catSel = $("g-category"), keep = catSel.value;
    for (const c of data.categories) if (![...catSel.options].some(o => o.value === c)) catSel.add(new Option(c, c));
    if ([...catSel.options].some(o => o.value === keep)) catSel.value = keep;
    render(data.entries);
    state.offset += data.entries.length;
    moreBtn.hidden = state.offset >= state.total;
    statusEl.textContent = data.total ? `${data.total} Beispiel${data.total === 1 ? "" : "e"}` : "Noch keine Beispiele veröffentlicht.";
    state.loading = false;
  }

  function actionLink(href, label, icon, extraClass, iconOnly) {
    const a = document.createElement("a");
    a.href = href; a.className = "button secondary" + (extraClass ? " " + extraClass : "");
    if (href.startsWith("http")) { a.target = "_blank"; a.rel = "noopener"; }
    a.innerHTML = icons[icon] + (iconOnly ? "" : " " + esc(label));
    if (iconOnly) { a.setAttribute("aria-label", label); a.title = label; }
    return a;
  }

  function card(e) {
    const el = document.createElement("article");
    el.className = "gallery-card";
    const img = document.createElement("img");
    img.src = e.cover_url; img.alt = ""; img.loading = "lazy";
    img.onerror = () => { img.replaceWith(Object.assign(document.createElement("div"), { className: "gallery-cover-fallback", textContent: "miniworlds" })); };
    const body = document.createElement("div"); body.className = "gallery-card-body";
    const license = e.license && !/^siehe license/i.test(e.license) ? " · " + esc(e.license) : "";
    body.innerHTML = `<h3>${esc(e.title)}</h3>
      <p class="muted">${esc(e.category || "Allgemein")}${e.author_alias ? " · von " + esc(e.author_alias) : ""}${license}</p>
      <p>${esc(e.short_description || "")}</p>`;
    const actions = document.createElement("p"); actions.className = "gallery-card-actions";
    if (e.player_url) actions.append(actionLink(e.player_url, "Starten", "play"));
    if (e.edit_url) actions.append(actionLink(e.edit_url, "Bearbeiten", "edit"));
    if (e.github_url) actions.append(actionLink(e.github_url, "GitHub", "github", "icon-only", true));
    if (e.slug) {
      const report = document.createElement("button"); report.type = "button"; report.className = "secondary";
      report.innerHTML = icons.flag + " Melden";
      report.title = "Eintrag melden";
      report.addEventListener("click", () => {
        reportForm.slug.value = e.slug;
        reportForm.reason.value = "";
        reportMsg.textContent = "";
        reportDialog.showModal();
        reportForm.reason.focus();
      });
      actions.append(report);
    }
    body.append(actions);
    el.append(img, body);
    return el;
  }

  function render(entries) { for (const e of entries) grid.append(card(e)); }

  $("g-search").addEventListener("click", () => { state.q = $("g-q").value.trim(); state.category = $("g-category").value; state.source = $("g-source").value; state.sort = $("g-sort").value; load(true); });
  $("g-q").addEventListener("input", () => { state.q = $("g-q").value.trim(); load(true); });
  for (const id of ["g-category", "g-source", "g-sort"]) $(id).addEventListener("change", () => { state.category = $("g-category").value; state.source = $("g-source").value; state.sort = $("g-sort").value; load(true); });
  moreBtn.addEventListener("click", () => load(false));
  $("g-report-cancel").addEventListener("click", () => reportDialog.close());
  reportDialog.addEventListener("click", event => { if (event.target === reportDialog) reportDialog.close(); });
  reportForm.addEventListener("submit", async event => {
    event.preventDefault();
    const f = event.target;
    reportMsg.textContent = "";
    try {
      const response = await fetch(`/api/gallery/${encodeURIComponent(f.slug.value)}/report`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reason: f.reason.value }) });
      if (response.ok) {
        f.reset();
        reportDialog.close();
        statusEl.textContent = "Danke für die Meldung.";
      } else {
        reportMsg.textContent = response.status === 429 ? "Zu viele Meldungen — bitte kurz warten." : "Meldung fehlgeschlagen.";
      }
    } catch {
      reportMsg.textContent = "Meldung fehlgeschlagen (keine Verbindung).";
    }
  });
  load(true);
})();
