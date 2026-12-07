/* miniworlds backend — Kontoseite: Passwort, KI-Schlüssel, Protokoll */
(() => {
  "use strict";
  const ui = window.miniworldsUI;
  const $ = id => document.getElementById(id);
  const esc = ui.esc;
  const fmtDate = ui.fmtDate;
  const status = (text, isError = false) => ui.status($("dashboard-status"), text, isError);
  const guarded = fn => ui.guarded(fn, $("dashboard-status"));
  async function api(path, options = {}) {
    return ui.request(path, options);
  }
  const write = (path, method, body) => api(path, {method, body:JSON.stringify(body)});
  function button(text, callback, className = "secondary") {
    const b = document.createElement("button"); b.type = "button"; b.textContent = text; b.className = className;
    b.addEventListener("click", guarded(callback)); return b;
  }

  let apiKeyScopes = null, apiKeyDefaultDate = "";
  const isoDay = date => `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;
  const shiftDay = (value, days) => { const d = new Date(value + "T00:00:00"); d.setDate(d.getDate()+days); return isoDay(d); };
  const scopeLabel = id => (apiKeyScopes || []).find(s => s.id === id)?.label || id;
  async function loadKeyScopes() {
    if (apiKeyScopes) return;
    const result = await api("/api/teacher/api-keys/scopes");
    apiKeyScopes = result.scopes;
    const box = $("apikey-scopes"); box.replaceChildren();
    for (const scope of result.scopes) {
      const label = document.createElement("label"), input = document.createElement("input");
      input.type = "checkbox"; input.value = scope.id;
      label.append(input, document.createTextNode(" " + scope.label)); box.append(label);
    }
    const field = $("apikey-form").expires_at;
    field.min = result.today; field.max = result.max_date;
    apiKeyDefaultDate = shiftDay(result.today, Math.min(30, result.max_days));
    field.value = apiKeyDefaultDate;
    $("apikey-max-hint").textContent = `Schlüssel sind höchstens ${result.max_days} Tage gültig, längstens bis ${result.max_date}.`;
    $("apikey-example").textContent = [
      "POST " + location.origin + "/api/teacher/projects",
      "Authorization: Bearer " + "<Schlüssel>",
      "Content-Type: application/json",
      "",
      '{"count": 5, "course_id": 1, "access_mode": "project"}',
      "",
      "GET  " + location.origin + "/api/teacher/projects   (antwortet mit den eigenen Projekten)",
    ].join("\n");
  }
  async function renderApiKeys() {
    const focus = ui.focusKey();
    const {keys} = await api("/api/teacher/api-keys"), box = $("apikey-list");
    box.replaceChildren();
    if (!keys.length) { box.textContent = "Noch keine Schlüssel."; ui.restoreFocus(focus); return; }
    for (const k of keys) {
      const card = document.createElement("article"); card.className = "task-card";
      const until = k.expires_at ? new Date(k.expires_at) : null;
      card.innerHTML = `<h4>${esc(k.name)}</h4><p><code>${esc(k.prefix)}…</code> · ${k.expired ? "abgelaufen" : "gültig"} bis ${esc(fmtDate(k.expires_at))}${until && !k.expired ? " (" + Math.max(0, Math.ceil((until-new Date())/86400000)) + " Tage)" : ""} · zuletzt benutzt ${esc(fmtDate(k.last_used_at))}</p><p>${esc(k.scopes.map(scopeLabel).join(" · "))}</p>`;
      const revoke = button("Widerrufen", async () => {
        if (!confirm("Schlüssel „" + k.name + "“ widerrufen? Er gilt ab sofort nicht mehr.")) return;
        await api("/api/teacher/api-keys/" + k.id, {method:"DELETE"});
        status("Schlüssel widerrufen."); await renderApiKeys();
      }, "danger");
      revoke.dataset.focusKey = "apikey-revoke-" + k.id;
      card.append(revoke);
      box.append(card);
    }
    ui.restoreFocus(focus);
  }
  $("apikey-form").addEventListener("submit", guarded(async e => {
    const f = e.target;
    const scopes = [...$("apikey-scopes").querySelectorAll("input:checked")].map(i => i.value);
    if (!scopes.length) throw new Error("Bitte mindestens einen Rechtebereich auswählen.");
    if (!f.expires_at.value) throw new Error("Bitte ein Ablaufdatum wählen.");
    const result = await write("/api/teacher/api-keys", "POST", {
      name: f.elements.namedItem("name").value.trim(),
      scopes,
      expires_at: new Date(f.expires_at.value + "T23:59:59").toISOString(),
    });
    $("apikey-result").textContent = "Schlüssel — jetzt kopieren, er wird nicht erneut angezeigt:\n" + result.token;
    $("apikey-result").classList.remove("hidden");
    f.reset(); await loadKeyScopes();
    f.expires_at.value = apiKeyDefaultDate;
    await renderApiKeys();
  }));

  async function loadAudit() {
    const {entries} = await api("/api/teacher/audit?limit=100");
    const label = action => window.miniworldsAuditLabel ? window.miniworldsAuditLabel(action) : action;
    $("audit-list").replaceChildren(...entries.map(entry => {
      const li = document.createElement("li");
      li.textContent = fmtDate(entry.ts) + " · " + label(entry.action) + (entry.target ? " · " + entry.target : "");
      return li;
    }));
  }

  guarded(async () => {
    const session = await api("/api/auth/session");
    sessionStorage.setItem("csrf", session.csrf);
    await loadKeyScopes();
    await renderApiKeys();
    await loadAudit();
  })();
})();
