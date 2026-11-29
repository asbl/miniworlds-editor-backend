/* Popup-Seite /teacher/offer: bestätigt dem Editor-Fenster per postMessage die Lehrer-Session
   und schickt das Angebot (Projekt + Aufgabe) an POST /api/teacher/offers. */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const origins = JSON.parse($("offer-origins").textContent || "[]");
  let csrf = null, savePayload = null;

  async function api(path, options = {}) {
    const response = await fetch(path, {...options, credentials:"same-origin", cache:"no-store",
      headers:{"Content-Type":"application/json", "X-CSRF-Token":csrf || "", ...(options.headers || {})}});
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Fehler (" + response.status + ").");
    return body;
  }

  function showLinks(data) {
    const box = $("offer-result"); box.hidden = false; box.replaceChildren();
    const line = (label, text, isLink) => {
      const p = document.createElement("p");
      p.append(document.createTextNode(label + " "));
      if (isLink) { const a = document.createElement("a"); a.href = text; a.textContent = location.origin + text; a.target = "_blank"; a.rel = "noopener"; p.append(a); }
      else { const c = document.createElement("code"); c.textContent = text; p.append(c); }
      p.append(document.createTextNode(" "));
      const b = document.createElement("button"); b.type = "button"; b.className = "secondary"; b.textContent = "Kopieren";
      b.addEventListener("click", async () => { await navigator.clipboard.writeText(isLink ? location.origin + text : text); });
      p.append(b); box.append(p);
    };
    line("Projekt-Code:", data.code, false);
    if (data.links.project) line("Öffentliche Seite:", data.links.project, true);
    if (data.links.player) line("Im Editor starten:", data.links.player, true);
    if (data.links.task) line("Aufgabe:", data.links.task, true);
    const hint = document.createElement("p"); hint.className = "muted";
    hint.textContent = "Fertig — dieses Fenster kann geschlossen werden. Verwalten und Widerrufen im Lehrerbereich.";
    box.append(hint);
  }

  window.addEventListener("message", event => {
    if (!window.opener || event.source !== window.opener || !origins.includes(event.origin)) return;
    const data = event.data;
    if (!data || data.app !== "miniworlds-editor") return;
    if (data.type === "offer" && data.save) {
      savePayload = data.save;
      const f = $("offer-form");
      f.title.value = String(data.title || "Beispiel").slice(0, 120);
      const files = data.save.files || {};
      const names = Object.keys(files).sort();
      const bytes = (data.save.source || "").length + names.reduce((n, k) => n + (files[k].length * 3 / 4), 0);
      $("offer-summary").textContent = names.length + " Dateien · ca. " + Math.max(1, Math.round(bytes / 1024)) + " KB · main.py: " + (data.save.source || "").split("\n").length + " Zeilen";
      const list = $("offer-filelist"); list.replaceChildren();
      for (const name of names.slice(0, 200)) {
        const li = document.createElement("li");
        li.textContent = name + " · " + Math.max(1, Math.round(files[name].length * 3 / 4096)) + " KB";
        list.append(li);
      }
      $("offer-files").hidden = names.length === 0;
      f.hidden = false;
      $("offer-status").textContent = "Projekt „" + f.title.value + "“ empfangen. Angaben prüfen und übernehmen.";
    } else if (data.type === "error") {
      $("offer-error").textContent = String(data.message || "Der Editor konnte das Projekt nicht senden.");
    }
  });

  $("offer-form").addEventListener("submit", async event => {
    event.preventDefault();
    const f = event.target;
    $("offer-error").textContent = "";
    if (f.publish_project.checked && !f.declaration.checked) {
      $("offer-error").textContent = "Bitte die Versicherung bestätigen, um das Projekt öffentlich zu teilen.";
      return;
    }
    let task = null;
    if (f.with_task.checked) {
      if (!f.task_title.value.trim()) { $("offer-error").textContent = "Bitte einen Aufgabentitel eingeben."; return; }
      const items = f.task_items.value.split("\n").map(l => l.trim()).filter(Boolean)
        .map(l => l.startsWith("[x]") ? {kind:"checkbox", prompt:l.slice(3).trim()} : {kind:"text", prompt:l});
      task = {title: f.task_title.value.trim(), description: f.task_description.value, items};
    }
    try {
      const data = await api("/api/teacher/offers", {method:"POST", body:JSON.stringify({
        title: f.title.value.trim(),
        save: savePayload,
        task,
        declaration_accepted: f.declaration.checked,
        publish_project: f.publish_project.checked,
        slug: f.slug.value.trim() || null,
        publish_task: f.publish_task.checked,
        task_slug: f.task_slug.value.trim() || null,
        author_alias: f.author_alias.value.trim() || null,
        license: f.license.value,
      })});
      f.hidden = true;
      $("offer-status").textContent = "Übernommen.";
      showLinks(data);
    } catch (error) {
      $("offer-error").textContent = error.message;
    }
  });

  (async () => {
    try {
      const res = await fetch("/api/auth/session", {credentials:"same-origin", cache:"no-store"});
      if (!res.ok) { $("offer-login").hidden = false; $("offer-status").textContent = "Nicht angemeldet."; return; }
      const session = await res.json();
      csrf = session.csrf;
      if (!window.opener) {
        $("offer-status").textContent = "Dieses Fenster wurde direkt geöffnet — bitte im Editor über das Projekt-Menü „Als Beispiel in die Galerie stellen“ öffnen.";
        return;
      }
      $("offer-status").textContent = "Warte auf Projekt aus dem Editor …";
      for (const origin of origins) window.opener.postMessage({app:"miniworlds-backend", type:"ready", role:session.role, apiVersion:1}, origin);
    } catch (error) {
      $("offer-status").textContent = error.message;
    }
  })();
})();
