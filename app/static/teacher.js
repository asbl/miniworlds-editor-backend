(() => {
  "use strict";
  const ui = window.miniworldsUI;
  const $ = id => document.getElementById(id);
  const esc = ui.esc;
  const status = (text, isError = false) => ui.status($("dashboard-status"), text, isError);
  const guarded = fn => ui.guarded(fn, $("dashboard-status"));
  let courses = [], projects = [], tasks = [], shares = [], myPublic = [], galleryEntries = [], templateCodes = [];
  let shownStudentCodes = null, codeRequest = 0;
  let codeDefaultsLoaded = false;
  const nameMap = new Map(), pseudonymNames = new Map(), workspaceNames = new Map();
  let localNameCount = 0;
  const fmtDate = value => value ? new Date(value).toLocaleString("de-DE") : "—";
  // Im Unterricht zählt „vor 5 Min.“; das genaue Datum steht im Tooltip.
  const fmtRelative = value => {
    if (!value) return "nie gespeichert";
    const minutes = Math.round((Date.now() - new Date(value).getTime()) / 60000);
    if (minutes < 1) return "gerade eben";
    if (minutes < 60) return "vor " + minutes + " Min.";
    const hours = Math.round(minutes / 60);
    if (hours < 24) return "vor " + hours + " Std.";
    const days = Math.round(hours / 24);
    return days < 8 ? "vor " + days + " Tg." : fmtDate(value);
  };
  const courseName = id => courses.find(c => c.id === id)?.title || "Ohne Klasse";
  const projectCourse = () => $("project-filter-course").value;
  const matchesCourse = (row, filter) => !filter || row.course_id === (filter === "none" ? null : Number(filter));
  const codeSelection = (ids, filter) => filter ? {ids, course_id: filter === "none" ? null : Number(filter)} : {ids};
  const personName = p => p.project_type === "teacher" ? "" :
    pseudonymNames.get(p.pseudonym?.toLowerCase()) || nameMap.get(p.code) || workspaceNames.get(p.workspace_id) || "";
  async function api(path, options = {}) {
    return ui.request(path, options);
  }
  const write = (path, method, body) => api(path, {method, body:JSON.stringify(body)});
  function button(text, callback, className = "secondary") {
    const b = document.createElement("button"); b.type = "button"; b.textContent = text; b.className = className;
    b.addEventListener("click", guarded(callback)); return b;
  }
  // Aktionen nach Aufgabe gruppieren, statt sie als eine Wand gleich aussehender Knöpfe zu zeigen.
  function actionGroup(title, items) {
    const group = document.createElement("div");
    group.className = "action-group";
    const label = document.createElement("h5");
    label.className = "action-group-title"; label.textContent = title;
    group.append(label, ...items);
    return group;
  }
  function link(text, url) { const a = document.createElement("a"); a.textContent = text; a.href = url; a.target = "_blank"; a.rel = "noopener"; return a; }
  function populateCourses() {
    document.querySelectorAll(".course-picker").forEach(select => {
      const value = select.value;
      select.replaceChildren(new Option(select.dataset.all ? "Alle Klassen" : "Ohne Klasse", ""));
      if (select.id === "project-filter-course") select.add(new Option("Ohne Klasse", "none"));
      courses.forEach(c => select.add(new Option(c.title + (c.school_year ? " · " + c.school_year : "") + (c.archived ? " (archiviert)" : ""), c.id)));
      if ([...select.options].some(o => o.value === value)) select.value = value;
    });
    $("courses-list").replaceChildren();
    for (const c of courses) {
      const row = document.createElement("li"); row.className = "course-row";
      const info = document.createElement("span");
      const title = document.createElement("strong"); title.textContent = c.title;
      const meta = document.createElement("span"); meta.className = "course-meta";
      meta.textContent = " · " + [c.school_year, c.projects + " Projekte", c.archived ? "archiviert" : ""].filter(Boolean).join(" · ");
      info.append(title, meta);
      const actions = document.createElement("div");
      actions.className = "toolbar";
      const codes = button("Schülercodes", async () => {
        $("project-filter-course").value = c.id;
        $("project-filter-type").value = "student";
        $("project-filter-state").value = "";
        $("project-search").value = "";
        hideStudentCodes();
        renderProjects();
        renderTemplateCodes();
        $("template-code-panel").open = true;
        $("project-management").scrollIntoView();
        $("project-filter-course").focus({preventScroll: true});
        if (!$("show-student-codes").disabled) await showStudentCodes();
      });
      codes.setAttribute("aria-label", "Schülercodes für " + title.textContent + (c.school_year ? " · " + c.school_year : ""));
      codes.dataset.focusKey = "course-codes-" + c.id;
      const archive = button(c.archived ? "Reaktivieren" : "Archivieren", async () => {
        if (!c.archived && !confirm("Klasse archivieren? Projekte bleiben lesbar und herunterladbar, Änderungen werden gesperrt.")) return;
        await write("/api/teacher/courses/" + c.id, "PATCH", {archived:!c.archived}); await refresh();
      });
      archive.dataset.focusKey = "course-archive-" + c.id;
      actions.append(codes, archive);
      row.append(info, actions); $("courses-list").append(row);
    }
  }
  async function refresh() {
    const focus = ui.focusKey();
    const result = await Promise.all([api("/api/teacher/courses"), api("/api/teacher/projects" + (nameMap.size ? "?with_code=true" : "")), api("/api/teacher/tasks"), api("/api/teacher/share-requests"), api("/api/teacher/my-public-tasks"), api("/api/teacher/gallery-entries"), api("/api/teacher/template-codes")]);
    courses = result[0].courses; projects = result[1].projects; tasks = result[2].tasks; shares = result[3].requests; myPublic = result[4].public_tasks; galleryEntries = result[5].entries;
    if (!codeDefaultsLoaded && result[1].code_defaults) {
      $("project-create-form").code_readonly_days.value=result[1].code_defaults.readonly_days;
      codeDefaultsLoaded=true;
    }
    const policy = result[1].storage_policy;
    $("archive-policy").textContent = policy ? `${(policy.submission_max_bytes/1048576).toFixed(0)} MB pro Projekt · ${policy.submission_max_versions} Versionen je Aufgabe. Bei Platzmangel werden ältere Versionen gelöscht; die letzte Abgabe bleibt.` : "";
    const starter = $("starter-project"), selectedStarter = starter.value;
    starter.replaceChildren(new Option("Leeres Projekt", ""), ...projects.map(p => new Option(p.title + " #" + p.id, p.id)));
    if ([...starter.options].some(o => o.value === selectedStarter)) starter.value = selectedStarter;
    updateCodeMode();
    const taskStarter = $("task-starter-project"), selectedTaskStarter = taskStarter.value;
    taskStarter.replaceChildren(new Option("Kein Bezug", ""), ...projects.map(p => new Option(p.title + " #" + p.id, p.id)));
    if ([...taskStarter.options].some(o => o.value === selectedTaskStarter)) taskStarter.value = selectedTaskStarter;
    for (const p of projects) {
      if (p.project_type === "student" && p.workspace_id && nameMap.has(p.code)) workspaceNames.set(p.workspace_id, nameMap.get(p.code));
    }
    templateCodes = result[6].codes;
    hideStudentCodes();
    populateCourses(); renderProjects(); renderTemplateCodes(); renderTasks(); renderShares(); renderGallery();
    ui.restoreFocus(focus);
  }
  function renderProjects(keepSelection = false) {
    const selected = keepSelection === true ? new Set(selectedProjectIds()) : new Set();
    const filter = projectCourse(), state = $("project-filter-state").value, query = $("project-search").value.trim().toLowerCase();
    const type = $("project-filter-type").value;
    const rows = projects.filter(p =>
      (!type || p.project_type === type) &&
      matchesCourse(p, filter) &&
      (!state || p.read_only === (state === "readonly")) &&
      (!query || [p.id, p.title, p.pseudonym, personName(p)].join(" ").toLowerCase().includes(query))
    );
    // Zuletzt bearbeitete Projekte zuerst, nie gespeicherte ans Ende.
    const saved = p => p.last_save_at ? Date.parse(p.last_save_at) : 0;
    rows.sort((a, b) => saved(b) - saved(a) || b.id - a.id);
    $("print-sheet").href = "/teacher/zettel?course_id=" + (filter || "all");
    const tbody = $("projects-table").querySelector("tbody"); tbody.replaceChildren();
    $("select-all-projects").checked = false;
    for (const p of rows) {
      const typeLabel = p.project_type === "teacher" ? "Lehrer-Beispiel" : "Schüler-Beispiel";
      const meta = [typeLabel, p.course_id ? courseName(p.course_id) : "", p.pseudonym ? "Pseudonym " + p.pseudonym : ""].filter(Boolean).join(" · ");
      const share = p.quota_bytes ? (p.used_bytes / p.quota_bytes) * 100 : 0;
      const row = document.createElement("tr");
      row.innerHTML = `<td><input type="checkbox" class="project-select" value="${p.id}" aria-label="Projekt ${p.id} auswählen"></td><td class="project-cell"><span class="project-title">${esc(p.title)}</span> <span class="project-id">#${p.id}</span><small class="project-meta">${esc(meta)}</small></td><td class="local-name">${esc(personName(p))}</td><td class="code-cell"></td><td class="tasks-cell">${p.tasks_assigned || "—"}</td><td class="storage-cell">${(p.used_bytes/1048576).toFixed(1)} / ${(p.quota_bytes/1048576).toFixed(1)} MB<span class="meter${share >= 90 ? " is-full" : ""}"><span style="width:${Math.min(100, Math.max(2, share)).toFixed(0)}%"></span></span></td><td><span class="pill ${p.read_only ? "is-readonly" : "is-open"}">${p.read_only ? "Nur lesen" : "Bearbeitbar"}</span></td><td class="date-cell"${p.last_save_at ? ` title="${esc(fmtDate(p.last_save_at))}"` : ""}>${esc(fmtRelative(p.last_save_at))}</td><td class="project-actions"></td>`;
      const select = row.querySelector(".project-select");
      select.checked = selected.has(p.id);
      select.dataset.student = String(p.project_type === "student");
      select.dataset.codeRevoked = String(p.code_revoked);
      const cell = row.querySelector(".code-cell");
      if (p.code_revoked) cell.textContent = "Gelöscht";
      else if (shownStudentCodes?.has(p.id)) cell.textContent = shownStudentCodes.get(p.id);
      else cell.append(button("Code anzeigen", async () => {
        const data = await api(`/api/teacher/projects/${p.id}/code`); p.code = data.code;
        cell.textContent = data.code ?? "Gelöscht";
        if (p.project_type === "student" && p.workspace_id && nameMap.has(data.code)) workspaceNames.set(p.workspace_id, nameMap.get(data.code));
        row.querySelector(".local-name").textContent = personName(p);
      }));
      const actions = document.createElement("div"); actions.className="action-items";
      const menu=document.createElement("dialog"); menu.className="panel action-dialog"; menu.setAttribute("aria-label", "Projekt verwalten");
      const head = document.createElement("div"); head.className="action-head";
      head.innerHTML = `<h4>${esc(p.title)} <small>#${p.id}</small></h4>`;
      head.append(button("Schließen", () => menu.close()));
      menu.append(head, actions);
      // Capture-Phase: das Menü schließt vor der Aktion, sonst läge der Zugangs-Dialog über einem
      // noch offenen Modal und der Fokus kehrte in den inaktiven Zeilen-Dialog zurück.
      actions.addEventListener("click", event => { if (event.target.closest("button")) menu.close(); }, true);
      row.querySelector(".local-name").hidden = !localNameCount;
      const approved = shares.find(s => s.project_id === p.id && s.status === "approved");

      const access = [button("Zugang einstellen", async () => editAccess(p)), button(p.code_revoked ? "Neuen Code erstellen" : "Code erneuern", async () => {
        if (!p.code_revoked && !confirm("Code erneuern? Der alte Code und zugehörige Zugangstokens werden ungültig.")) return;
        const result = await write(`/api/teacher/projects/${p.id}/regenerate-code`, "POST", {});
        status("Neuer Code: " + result.code); await refresh();
      })];
      if (p.password_protected) access.push(button("Passwort zurücksetzen", async () => {
        if (!confirm("Schülerpasswort entfernen? Bestehende Sitzungen werden abgemeldet. Der Projektcode bleibt erhalten.")) return;
        await api(`/api/teacher/projects/${p.id}/password`, {method:"DELETE"}); await refresh();
      }));
      if (p.project_type === "student" && !p.code_revoked) access.push(button("Schülercode löschen", () => revokeStudentCodes([p.id]), "danger"));
      actions.append(actionGroup("Zugang", access));
      actions.append(actionGroup("Verlauf", [button("Aktivität", async () => openActivity(p))]));

      actions.append(actionGroup("Projekt", [button("Umbenennen", async () => {
        const title = prompt("Projekttitel (keine Personennamen):", p.title); if (!title?.trim()) return;
        await write(`/api/teacher/projects/${p.id}`, "PATCH", {title:title.trim()}); await refresh();
      }), button(p.project_type === "teacher" ? "Als Schüler-Beispiel führen" : "Als Lehrer-Beispiel führen", async () => {
        const project_type = p.project_type === "teacher" ? "student" : "teacher";
        const change = {project_type};
        if (project_type === "teacher" && p.course_id) {
          if (!confirm("Projekt als Lehrer-Beispiel führen und aus der Klasse entfernen?")) return;
          change.course_id = null;
        }
        await write(`/api/teacher/projects/${p.id}`, "PATCH", change); await refresh();
      }), button("Speicher ändern", async () => {
        const value = prompt("Speicherplatz in MB:", String(p.quota_bytes/1048576)); if (value === null) return;
        const amount = Number(value); if (!Number.isFinite(amount) || amount <= 0) throw new Error("Bitte eine positive Zahl eingeben.");
        await write(`/api/teacher/projects/${p.id}`, "PATCH", {quota_bytes:Math.round(amount*1048576)}); await refresh();
      }), button("Kopie starten", async () => {
        const copy = await write(`/api/teacher/projects/${p.id}/fork`, "POST", {});
        status("Kopie erstellt. Projekt-Code: " + copy.code); await refresh();
      })]));

      row.querySelector(".project-actions").append(link("Ansehen", "/player?teacher=" + p.id), document.createTextNode(" "), link("ZIP", `/api/teacher/projects/${p.id}/download`));
      if (approved?.slug) row.querySelector(".project-actions").append(document.createTextNode(" "), link("Öffentlich", "/p/" + approved.slug));
      else actions.append(actionGroup("Öffentlich", [button("Als Beispiel öffentlich teilen", () => publishProject(p))]));

      actions.append(actionGroup("Löschen", [button("Projekt löschen", async () => {
        if (!confirm("Projekt samt Medien und Abgaben endgültig löschen?")) return;
        await api(`/api/teacher/projects/${p.id}`, {method:"DELETE"}); await refresh();
      }, "danger")]));
      const manage = button("Verwalten", () => menu.showModal(), "secondary row-menu");
      manage.dataset.focusKey = "project-manage-" + p.id;
      row.querySelector(".project-actions").append(manage, menu);
      tbody.append(row);
    }
    document.querySelector("[data-local-names]").hidden = !localNameCount;
    if (!rows.length) tbody.innerHTML=`<tr><td class="empty-row" colspan="${localNameCount ? 9 : 8}">${projects.length ? "Keine passenden Projekte." : "Noch keine Projekte."}</td></tr>`;
    $("show-student-codes").disabled = !shownStudentCodes && !rows.some(p => p.project_type === "student" && !p.code_revoked);
    updateSelection();
  }
  function hideStudentCodes() {
    codeRequest++;
    shownStudentCodes = null;
    $("show-student-codes").textContent = "Schülercodes anzeigen";
    $("show-student-codes").setAttribute("aria-pressed", "false");
  }
  async function showStudentCodes() {
    const filter = projectCourse(), request = ++codeRequest;
    const params = new URLSearchParams({project_type: "student", with_code: "true"});
    if (filter && filter !== "none") params.set("course_id", filter);
    const result = await api("/api/teacher/projects?" + params);
    if (request !== codeRequest) return;
    shownStudentCodes = new Map(result.projects.filter(p => matchesCourse(p, filter) && p.code).map(p => [p.id, p.code]));
    $("show-student-codes").textContent = "Schülercodes ausblenden";
    $("show-student-codes").setAttribute("aria-pressed", "true");
    renderProjects(true);
  }
  function clearNewCodes() {
    $("new-codes").textContent = "";
    $("new-codes").classList.add("hidden");
    $("new-code-downloads").hidden = true;
  }
  async function revokeStudentCodes(ids) {
    const question = ids.length === 1 ? "Schülercode löschen?" : `${ids.length} Schülercodes löschen?`;
    if (!confirm(question + " Die zugehörigen Sitzungen enden. Projekte und Abgaben bleiben erhalten.")) return;
    const {count} = await write("/api/teacher/projects/bulk/code", "DELETE", codeSelection(ids, projectCourse()));
    clearNewCodes();
    status(count === 1 ? "Schülercode gelöscht." : `${count} Schülercodes gelöscht.`);
    await refresh();
  }
  function updateSelection() {
    const all=[...document.querySelectorAll(".project-select")], selected=all.filter(c=>c.checked), count=selected.length;
    for (const id of ["bulk-lock","bulk-unlock","bulk-move"]) $(id).disabled=!count;
    $("bulk-bar").hidden=!count;
    $("selection-count").hidden=!count; $("selection-count").textContent=count+" ausgewählt";
    $("select-all-projects").checked=all.length>0 && count===all.length;
    $("select-all-projects").indeterminate=count>0 && count<all.length;
    $("select-all-projects").disabled=!all.length;
    $("bulk-revoke-codes").disabled = selected.some(c => c.dataset.student !== "true") || !selected.some(c => c.dataset.codeRevoked === "false");
  }
  function selectedProjectIds() {
    return [...document.querySelectorAll(".project-select:checked")].map(c => Number(c.value));
  }
  async function bulk(change) {
    const project_ids = selectedProjectIds();
    if (!project_ids.length) throw new Error("Bitte zuerst Projekte auswählen.");
    await write("/api/teacher/projects/bulk", "PATCH", {project_ids, ...change}); await refresh();
  }
  function localDate(value) {
    if (!value) return "";
    const date = new Date(value); date.setMinutes(date.getMinutes()-date.getTimezoneOffset());
    return date.toISOString().slice(0,16);
  }
  async function editAccess(p) {
    const dialog = document.createElement("dialog"); dialog.className="panel access-dialog"; dialog.setAttribute("aria-labelledby","access-title");
    dialog.innerHTML=`<form><h3 id="access-title">Zugang · ${esc(p.title)}</h3>
      <label><input name="read_only" type="checkbox" ${p.manual_read_only ? "checked" : ""}> Schreibgeschützt</label>
      <label>Bearbeitbar bis <input name="writable_until" type="datetime-local" value="${localDate(p.writable_until)}"></label>
      <label>Tage nach Schreibschutz (leer = unbegrenzt) <input name="days" type="number" min="1" max="36500" value="${p.code_readonly_days ?? ""}"></label>
      <label>Code gültig bis <input name="expires" type="datetime-local" value="${localDate(p.code_expires_at)}"></label>
      <p>Das frühere Ablaufdatum gilt. Aktuell: ${esc(p.effective_code_expires_at ? fmtDate(p.effective_code_expires_at) : "kein festes Ablaufdatum")}.</p>
      <p role="alert"></p><button>Speichern</button> <button type="button" data-cancel>Abbrechen</button></form>`;
    const close=()=>{dialog.close();dialog.remove();};
    dialog.querySelector("[data-cancel]").onclick=close;dialog.addEventListener("cancel",()=>dialog.remove());
    dialog.querySelector("form").addEventListener("submit",async event=>{
      event.preventDefault(); const f=event.target;
      try {
        await write(`/api/teacher/projects/${p.id}`,"PATCH",{read_only:f.read_only.checked,writable_until:f.writable_until.value ? new Date(f.writable_until.value).toISOString() : null,code_readonly_days:f.days.value ? Number(f.days.value) : null,code_expires_at:f.expires.value ? new Date(f.expires.value).toISOString() : null});
        close();await refresh();
      } catch(error) {dialog.querySelector('[role="alert"]').textContent=error.message;}
    });
    document.body.append(dialog);dialog.showModal();
  }
  const dayKey = date => {
    const copy = new Date(date); copy.setMinutes(copy.getMinutes() - copy.getTimezoneOffset());
    return copy.toISOString().slice(0, 10);
  };
  const dayLabel = iso => new Date(iso + "T00:00:00").toLocaleDateString("de-DE", {day:"2-digit", month:"2-digit", year:"numeric"});
  const activityLevel = commits => commits >= 5 ? 4 : commits >= 3 ? 3 : commits === 2 ? 2 : commits === 1 ? 1 : 0;
  const plural = (count, one, many) => count === 1 ? "1 " + one : count.toLocaleString("de-DE") + " " + many;
  function activityCalendar(days) {
    const byDate = new Map(days.map(entry => [entry.date, entry]));
    const today = new Date(); today.setHours(0, 0, 0, 0);
    // 53 Spalten, Montag zuerst, letzte Spalte ist die laufende Woche.
    const start = new Date(today); start.setDate(start.getDate() - ((start.getDay() + 6) % 7) - 52 * 7);
    const grid = document.createElement("div"); grid.className = "activity-grid"; grid.setAttribute("role", "group");
    const months = []; let monthIndex = -1;
    for (let index = 0; index < 371; index++) {
      const date = new Date(start.getTime()); date.setDate(start.getDate() + index);
      const entry = byDate.get(dayKey(date));
      // Ein Eintrag gewinnt gegen "Zukunft": sonst verschwände ein Tag, den der Server
      // in einer anderen Zeitzone schon dem Kalender zugeordnet hat.
      const future = !entry && date > today;
      const cell = document.createElement("span");
      cell.className = "activity-cell" + (future ? " is-empty" : " level-" + activityLevel(entry ? entry.commits : 0));
      const stamp = date.toLocaleDateString("de-DE", {weekday:"short", day:"2-digit", month:"2-digit", year:"numeric"});
      if (entry) {
        const worked = `${entry.commits} Speicherung${entry.commits === 1 ? "" : "en"} · ${entry.added + entry.removed} Zeilen geändert`;
        cell.title = stamp + " · " + worked;
        cell.setAttribute("role", "img");
        cell.setAttribute("aria-label", stamp + ": " + worked);
      } else if (!future) {
        cell.title = stamp + " · keine Arbeit";
        cell.setAttribute("aria-hidden", "true");
      } else {
        cell.setAttribute("aria-hidden", "true");
      }
      grid.append(cell);
      if (date.getDay() === 1) {
        const week = index / 7;
        if (date.getMonth() !== monthIndex) {
          const previous = months[months.length - 1];
          if (previous) previous.span = week - previous.start;
          // Die Jahreszahl am ersten Label macht die Jahresgrenze im Kalender lesbar.
          const text = date.toLocaleDateString("de-DE", {month:"short"}) +
            (months.length ? "" : " " + String(date.getFullYear()).slice(2));
          months.push({text, start: week, span: 1});
          monthIndex = date.getMonth();
        }
      }
    }
    const monthsBox = document.createElement("div"); monthsBox.className = "activity-months";
    const last = months[months.length - 1];
    if (last) last.span = 53 - last.start;
    for (const month of months) {
      const label = document.createElement("span");
      label.textContent = month.text;
      label.style.gridColumn = `${month.start + 1} / span ${Math.max(1, month.span)}`;
      monthsBox.append(label);
    }
    const weekdays = document.createElement("div"); weekdays.className = "activity-weekdays";
    for (const text of ["Mo", "", "Mi", "", "Fr", "", ""]) {
      const row = document.createElement("span"); row.textContent = text; weekdays.append(row);
    }
    return {monthsBox, weekdays, grid};
  }
  async function openActivity(p) {
    const data = await api(`/api/teacher/projects/${p.id}/activity?days=371`);
    const dialog = document.createElement("dialog");
    dialog.className = "panel access-dialog activity-dialog";
    dialog.setAttribute("aria-labelledby", "activity-title");
    const head = document.createElement("div"); head.className = "activity-head";
    head.innerHTML = `<h4 id="activity-title">Aktivität · ${esc(p.title)} <small>#${p.id}</small></h4>`;
    head.append(button("Schließen", () => dialog.close()));
    const summary = document.createElement("p"); summary.className = "activity-summary";
    summary.textContent = data.available === false
      ? "Der Versionsverlauf ließ sich gerade nicht lesen. Bitte den Dialog später erneut öffnen."
      : data.commits
        ? `${plural(data.active_days, "Tag", "Tage")} mit Arbeit · ${plural(data.commits, "Speicherung", "Speicherungen")} · ${plural(data.added + data.removed, "Zeile", "Zeilen")} geändert · zuletzt am ${dayLabel(data.last_date)}`
        : "In den letzten 12 Monaten wurde an diesem Projekt nichts gespeichert. Für neue Projekte entsteht der Verlauf mit dem ersten Speichern im Editor.";
    dialog.append(head, summary);
    let scroller = null;
    if (data.commits && data.available !== false) {
      const {monthsBox, weekdays, grid} = activityCalendar(data.days);
      grid.setAttribute("aria-label", "Arbeitskalender der letzten zwölf Monate");
      const main = document.createElement("div"); main.className = "activity-main"; main.append(weekdays, grid);
      const scroll = document.createElement("div"); scroll.className = "activity-scroll"; scroll.append(monthsBox, main);
      scroller = scroll;
      const legend = document.createElement("p"); legend.className = "activity-legend";
      legend.append(document.createTextNode("weniger "));
      for (let level = 1; level <= 4; level++) {
        const cell = document.createElement("span"); cell.className = "activity-cell level-" + level; legend.append(cell);
      }
      legend.append(document.createTextNode(" mehr"));
      dialog.append(scroll, legend);
    }
    if (data.available !== false) {
      const note = document.createElement("p"); note.className = "muted";
      note.textContent = "Jeder Speichervorgang im Editor ist eine Version im Versionsverlauf; die Farbe zeigt die Speicherungen eines Tages.";
      dialog.append(note);
    }
    dialog.addEventListener("cancel", () => dialog.remove());
    dialog.addEventListener("close", () => dialog.remove());
    document.body.append(dialog); dialog.showModal();
    // Auf schmalen Bildschirmen ist die laufende Woche interessanter als der älteste Monat.
    if (scroller) scroller.scrollLeft = scroller.scrollWidth;
  }
  let declarationText = "";
  async function publishProject(p) {
    if (!declarationText) declarationText = (await api("/api/teacher/share-declaration")).declaration_text;
    const dialog = document.createElement("dialog"); dialog.className="panel access-dialog";
    dialog.innerHTML=`<form><h3>Als Beispiel öffentlich teilen · ${esc(p.title)}</h3>
      <p class="muted">Der aktuelle Stand wird eingefroren und öffentlich erreichbar. Spätere Änderungen am Projekt ändern die veröffentlichte Version nicht; zum Aktualisieren widerrufst du und teilst erneut.</p>
      <label>Adresse (optional, nur a–z, 0–9, „-“) <input name="slug" maxlength="60" placeholder="automatisch"></label>
      <label><input type="checkbox" name="declaration" required> ${esc(declarationText)}</label>
      <label><input type="checkbox" name="publish_tasks"> Zugeordnete Aufgaben jetzt in der Galerie veröffentlichen (<code>/t/&lt;slug&gt;</code>, verlinken automatisch auf dieses Beispiel)</label>
      <div class="publish-result" hidden></div>
      <p role="alert"></p><button>Teilen</button> <button type="button" data-cancel>Schließen</button></form>`;
    const close=()=>{dialog.close();dialog.remove();};
    dialog.querySelector("[data-cancel]").onclick=close;dialog.addEventListener("cancel",()=>dialog.remove());
    dialog.addEventListener("close",()=>{refresh().catch(()=>{});});
    const resultBox=dialog.querySelector(".publish-result");
    const addLink=(label,url)=>{
      const line=document.createElement("p"),a=link(label,location.origin+url);
      line.append(a,document.createTextNode(" "),button("Kopieren",async()=>{await navigator.clipboard.writeText(location.origin+url);status("Link kopiert: "+url);},"secondary"));
      resultBox.append(line);
    };
    dialog.querySelector("form").addEventListener("submit",async event=>{
      event.preventDefault(); const f=event.target;
      try {
        const data=await write(`/api/teacher/projects/${p.id}/publish`,"POST",{slug:f.slug.value.trim()||null,declaration_accepted:f.declaration.checked,publish_tasks:f.publish_tasks.checked});
        resultBox.hidden=false;resultBox.replaceChildren();
        addLink("Öffentliche Seite",data.url);
        addLink("Im Editor starten",data.player_url);
        for (const t of data.tasks||[]) addLink("Aufgabe: "+t.title,t.url);
        status(`Projekt „${p.title}“ ist öffentlich: ${data.url}`);
      } catch(error) {dialog.querySelector('[role="alert"]').textContent=error.message;}
    });
    document.body.append(dialog);dialog.showModal();
  }
  function renderTemplateCodes() {
    const filter = projectCourse(), box = $("template-codes");
    const codes = templateCodes.filter(code => matchesCourse(code, filter));
    box.replaceChildren();
    if (!codes.length) box.textContent = "Keine Kopiercodes oder Moodle-Links.";
    if (filter && codes.length) {
      box.append(button("Kopiercodes und Moodle-Links löschen", async () => {
        if (!confirm(`${codes.length} Kopiercodes und Moodle-Links löschen? Bereits erstellte Projekte bleiben erhalten.`)) return;
        const {count} = await write("/api/teacher/template-codes/bulk", "DELETE", codeSelection(codes.map(code => code.id), filter));
        clearNewCodes();
        status(`${count} Kopiercodes oder Moodle-Links gelöscht.`);
        await refresh();
      }, "danger"));
    }
    for (const code of codes) {
      const line = document.createElement("p");
      const accessType = code.reusable ? "Moodle-Link" : "Kopiercode";
      const state = code.used_at ? "Eingelöst" : code.expires_at && new Date(code.expires_at) < new Date() ? "Abgelaufen" : "Verfügbar";
      const details = [accessType, code.pseudonym, courseName(code.course_id),
        code.project_id ? "Startprojekt #" + code.project_id : "Leeres Projekt", state,
        code.expires_at ? "gültig bis " + fmtDate(code.expires_at) : ""];
      line.textContent = code.code + " · " + details.filter(Boolean).join(" · ") + " ";
      line.append(button("Löschen", async () => {
        if (!confirm(accessType + " löschen? Bereits erstellte Projekte bleiben erhalten.")) return;
        await api(`/api/teacher/template-codes/${code.id}`, {method: "DELETE"});
        clearNewCodes();
        status(accessType + " gelöscht.");
        await refresh();
      }, "danger"));
      box.append(line);
    }
  }
  function renderTasks() {
    $("tasks-list").replaceChildren();
    const filter = $("task-filter-course").value;
    if (!tasks.some(t=>!filter || t.course_id===Number(filter))) $("tasks-list").textContent="Keine Aufgaben.";
    for (const task of tasks.filter(t => !filter || t.course_id === Number(filter))) {
      const card = document.createElement("article"); card.className = "task-card";
      card.innerHTML = `<h4>${esc(task.title)}</h4><p>${esc(courseName(task.course_id))} · ${task.assignments_count} Zuweisungen${task.is_template_for_new_projects ? " · automatisch für neue Projekte" : ""}</p><p class="task-description">${esc(task.description)}</p>`;
      const edit = document.createElement("details");
      edit.innerHTML = `<summary>Aufgabe bearbeiten</summary><form><label>Titel <input name="title" maxlength="255" required value="${esc(task.title)}"></label><label>Beschreibung <textarea name="description">${esc(task.description)}</textarea></label><label><input type="checkbox" name="template" ${task.is_template_for_new_projects ? "checked" : ""}> Künftigen Projekten automatisch zuweisen</label><button>Änderungen speichern</button></form>`;
      edit.querySelector("form").addEventListener("submit", guarded(async event => {
        const f = event.target;
        await write(`/api/teacher/tasks/${task.id}`, "PATCH", {title:f.elements.namedItem("title").value, description:f.description.value, is_template_for_new_projects:f.template.checked}); await refresh();
      })); card.append(edit);
      const list = document.createElement("ol");
      task.items.forEach((item, index) => {
        const li = document.createElement("li"); li.append(document.createTextNode((item.kind === "checkbox" ? "☐ " : "") + item.prompt + " "));
        li.append(button("Bearbeiten", async () => {
          const promptText = prompt("Aufgabentext:", item.prompt); if (promptText === null) return;
          await write(`/api/teacher/tasks/${task.id}/items/${item.id}`, "PATCH", {prompt:promptText}); await refresh();
        }));
        if (index > 0) li.append(button("Nach oben", async () => {
          // Rewrite every position to repair any gaps left by older clients.
          const order = [...task.items]; [order[index-1], order[index]] = [order[index], order[index-1]];
          for (let n=0;n<order.length;n++) await write(`/api/teacher/tasks/${task.id}/items/${order[n].id}`, "PATCH", {position:n});
          await refresh();
        }));
        li.append(button("Entfernen", async () => { if (!confirm("Aufgabenteil entfernen? Vorhandene Abgaben behalten ihre Aufgabenfassung.")) return; await api(`/api/teacher/tasks/${task.id}/items/${item.id}`,{method:"DELETE"}); await refresh(); }, "danger"));
        list.append(li);
      }); card.append(list);
      const add = document.createElement("form");
      add.innerHTML = '<label>Aufgabentyp <select name="kind"><option value="text">Information</option><option value="checkbox">Checkbox</option></select></label><label>Text <input name="prompt" required></label><button>Aufgabenteil hinzufügen</button>';
      add.addEventListener("submit", guarded(async event => {
        await write(`/api/teacher/tasks/${task.id}/items`, "POST", {kind:event.target.kind.value, prompt:event.target.prompt.value}); await refresh();
      })); card.append(add);
      const controls = document.createElement("div"); controls.className = "task-controls";
      controls.append(button(task.course_id ? "Klasse und neuen Projekten zuweisen" : "Allen und neuen Projekten zuweisen", async () => {
        await write(`/api/teacher/tasks/${task.id}/assign`, "POST", {all:true}); await refresh();
      }), button("Ausgewählten Projekten zuweisen", async () => {
        const ids = [...document.querySelectorAll(".project-select:checked")].map(c=>Number(c.value));
        if (!ids.length) throw new Error("Bitte im Bereich Projekte zuerst eine Auswahl treffen.");
        await write(`/api/teacher/tasks/${task.id}/assign`, "POST", {project_ids:ids}); await refresh();
      }), button("Abgaben ansehen", async () => { await showSubmissions(task, card); }), button("In Galerie veröffentlichen", async () => {
        if (!confirm("Die Aufgabenstellung in der öffentlichen Galerie veröffentlichen?")) return;
        await write(`/api/teacher/tasks/${task.id}/publish`, "POST", {}); status("Aufgabe veröffentlicht.");
      }), button("Aufgabe löschen", async () => {
        if (!confirm("Aufgabe und sämtliche zugehörigen Abgaben endgültig löschen?")) return;
        await api(`/api/teacher/tasks/${task.id}`,{method:"DELETE"}); await refresh();
      }, "danger"));
      const pub = myPublic.find(pt => pt.task_id === task.id && pt.status === "published");
      if (pub) controls.append(link("Öffentlich: /t/" + pub.slug, "/t/" + pub.slug));
      card.append(controls);
      const subBox = document.createElement("div"); subBox.className="submissions";card.append(subBox);
      $("tasks-list").append(card);
    }
  }
  async function showSubmissions(task, card) {
    const focus = ui.focusKey();
    const {submissions} = await api(`/api/teacher/tasks/${task.id}/submissions`), box = card.querySelector(".submissions");
    box.replaceChildren();
    const label = document.createElement("label");label.textContent="Abgaben filtern ";
    const filter = document.createElement("select"); filter.add(new Option("Alle", "")); filter.add(new Option("Noch nicht abgegeben", "missing")); filter.add(new Option("Abgegeben, offen", "submitted")); filter.add(new Option("Erledigt", "done")); label.append(filter);box.append(label);
    const table = document.createElement("table"), wrap=document.createElement("div"); wrap.className="table-wrap"; wrap.append(table); box.append(wrap);
    function draw() {
      table.innerHTML = "<thead><tr><th>Projekt / Code</th><th class=local-name>Name</th><th>Status</th><th>Erledigt</th><th>Abgabe</th><th>Aktion</th></tr></thead><tbody></tbody>";
      for (const s of submissions.filter(s => !filter.value || (filter.value === "missing" ? s.status !== "submitted" : filter.value === "done" ? s.done : s.status === "submitted" && !s.done))) {
        const row = document.createElement("tr");
        row.innerHTML = `<td>${esc(s.project_title)} #${s.project_id}<br>${esc(s.pseudonym)} <code>${esc(s.code)}</code></td><td class="local-name">${esc(personName(s))}</td><td>${s.status === "submitted" ? "Abgegeben am " + esc(fmtDate(s.submitted_at)) : s.submitted_at ? "Wieder geöffnet" : "Noch nicht abgegeben"}</td><td class="done-cell"></td><td class="answers-cell"></td><td class="action-cell"></td>`;
        const done = document.createElement("input"); done.type="checkbox";done.checked=s.done;done.setAttribute("aria-label","Abgabe als erledigt markieren");
        done.addEventListener("change",guarded(async()=>{await write(`/api/teacher/submissions/${s.submission_id}`,"PATCH",{done:done.checked});s.done=done.checked;})); row.querySelector(".done-cell").append(done);
        const detail = document.createElement("details"); detail.innerHTML="<summary>Versionen</summary>";
        detail.addEventListener("toggle",guarded(async()=>{
          if (!detail.open || detail.dataset.loaded) return;
          const {versions} = await api(`/api/teacher/submissions/${s.submission_id}/versions`);
          if (!versions.length) detail.append(document.createTextNode("Noch keine Abgabe vorhanden."));
          for (const v of versions) {
            const entry = document.createElement("div");entry.className="panel";
            entry.append(document.createTextNode("Version " + v.version + " · " + fmtDate(v.created_at) + " "));
            if (v.snapshot_available) {
              entry.append(link("Ansehen / Starten", `/player?submission=${s.submission_id}&version=${v.version}`),document.createTextNode(" "),link("ZIP", `/api/teacher/submissions/${s.submission_id}/versions/${v.version}/download`));
              const snapshot = await api(`/api/teacher/submissions/${s.submission_id}/versions/${v.version}`);
              for (const item of snapshot.snapshot.task.items) {
                const answer = snapshot.answers[item.id]; if (item.kind !== "checkbox" || typeof answer?.checked !== "boolean") continue;
                const text = document.createElement("p");text.className="answers-view";
                text.textContent = item.prompt + ": " + (answer.checked ? "Ja" : "Nein");entry.append(text);
              }
            } else entry.append(document.createTextNode("Programmstand nicht verfügbar."));
            detail.append(entry);
          }
          detail.dataset.loaded="true";
        })); row.querySelector(".answers-cell").append(detail);
        if (s.status === "submitted") {
          const reopen = button("Wieder öffnen",async()=>{await write(`/api/teacher/submissions/${s.submission_id}/reopen`,"POST",{});await showSubmissions(task,card);});
          reopen.dataset.focusKey = "submission-reopen-" + s.submission_id;
          row.querySelector(".action-cell").append(reopen);
        }
        table.querySelector("tbody").append(row);
      }
    }
    const render = () => {
      draw();
      table.querySelectorAll(".local-name").forEach(c => c.hidden = !localNameCount);
    };
    filter.addEventListener("change", render);
    render();
    ui.restoreFocus(focus);
  }
  function renderShares() {
    $("share-list").replaceChildren();
    if (!shares.length) $("share-list").textContent="Keine Freigaben.";
    for(const s of shares) {
      const card=document.createElement("article");card.className="task-card";
      const p=projects.find(p=>p.id===s.project_id);
      card.innerHTML=`<h4>${esc(p?.title || "Projekt #"+s.project_id)}</h4><p>${esc({pending:"Prüfung ausstehend",approved:"Öffentlich",rejected:"Abgelehnt",revoked:"Zurückgezogen"}[s.status] || s.status)} · ${esc(fmtDate(s.declared_at))}</p>`;
      card.append(link("Programm prüfen", "/player?teacher="+s.project_id));
      for (const m of s.media) {const text=document.createElement("p");text.textContent=[m.orig_name,m.license,m.source].filter(Boolean).join(" · ");card.append(text);}
      if(s.status==="pending") card.append(button("Freigeben",async()=>{await write(`/api/teacher/share-requests/${s.id}/approve`,"POST",{});await refresh();}),button("Ablehnen",async()=>{await write(`/api/teacher/share-requests/${s.id}/reject`,"POST",{});await refresh();}));
      if(s.status==="approved") card.append(link("Öffentlich ansehen","/p/"+s.slug),button("In Galerie stellen",async()=>{const alias=prompt("Autor-Alias (optional — nie der echte Name):","")||"";await write(`/api/teacher/share-requests/${s.id}/feature`,"POST",{author_alias:alias});await refresh();}),button("Widerrufen",async()=>{await write(`/api/teacher/share-requests/${s.id}/revoke`,"POST",{});await refresh();},"danger"));
      $("share-list").append(card);
    }
  }
  async function loadGallery() {
    const result=await api("/api/teacher/gallery?q="+encodeURIComponent($("gallery-q").value));$("gallery").replaceChildren();
    if (!result.tasks.length) $("gallery").textContent="Keine passenden Aufgaben.";
    for(const t of result.tasks) {const card=document.createElement("article");card.className="task-card";card.innerHTML=`<h4>${esc(t.title)}</h4><p>${esc(t.description)}</p>`;card.append(button("Für mich kopieren",async()=>{await write(`/api/teacher/gallery/${t.id}/copy`,"POST",{});await refresh();}));$("gallery").append(card);}
  }
  async function renderGallery() {
    const list = $("gallery-entries"); if (!list) return; list.replaceChildren();
    if (!galleryEntries.length) { list.textContent = "Noch keine Galerie-Beiträge."; return; }
    for (const e of galleryEntries) {
      const card = document.createElement("article"); card.className = "task-card";
      card.innerHTML = `<h4>${esc(e.title)} <small>· ${esc(e.slug)}</small></h4>
        <p class="muted">${esc({published:"Öffentlich",hidden:"Versteckt"}[e.status]||e.status)} · ${esc(e.source_type==="github" ? (e.mode==="link" ? "GitHub-Link" : "GitHub-Import") : "Community")}${e.category ? " · " + esc(e.category) : ""}${e.license ? " · Lizenz: " + esc(e.license) : ""}${e.commit_sha ? " · Commit " + esc(e.commit_sha.slice(0,8)) : ""}${e.files_count ? " · " + e.files_count + " Dateien" : ""}</p>
        <p class="muted">${esc(e.short_description || "Keine Kurzbeschreibung")}</p>`;
      const actions = document.createElement("div"); actions.className = "task-controls";
      if (e.page_url) actions.append(link("Ansehen", e.page_url));
      if (e.player_url) actions.append(link("Starten", e.player_url));
      if (e.github_url) actions.append(link("GitHub", e.github_url));
      actions.append(link("Cover", e.cover_url));
      actions.append(button(e.status === "published" ? "Verstecken" : "Veröffentlichen", async () => {
        await write(`/api/teacher/gallery-entries/${e.id}/${e.status === "published" ? "hide" : "publish"}`, "POST", {}); await refresh();
      }));
      actions.append(button("Bearbeiten", async () => {
        const title = prompt("Titel:", e.title); if (title === null) return;
        const category = prompt("Kategorie:", e.category); if (category === null) return;
        const alias = prompt("Autor-Alias:", e.author_alias); if (alias === null) return;
        const license = prompt("Lizenz:", e.license); if (license === null) return;
        const short_description = prompt("Kurzbeschreibung (Was erwartet beim Starten? Leer = automatisch):", e.short_description_manual); if (short_description === null) return;
        await write(`/api/teacher/gallery-entries/${e.id}`, "PATCH", { title, category, author_alias: alias, license, short_description }); await refresh();
      }));
      actions.append(button("Cover hochladen", () => {
        const input = document.createElement("input"); input.type = "file"; input.accept = "image/*";
        input.addEventListener("change", guarded(async () => {
          if (!input.files[0]) return;
          const fd = new FormData(); fd.append("file", input.files[0]);
          const r = await fetch(`/api/teacher/gallery-entries/${e.id}/cover`, { method: "POST", headers: { "X-CSRF-Token": sessionStorage.getItem("csrf") || "" }, body: fd });
          if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "Upload fehlgeschlagen");
          await refresh();
        }));
        input.click();
      }));
      actions.append(button("Eigenes Cover entfernen", async () => { await api(`/api/teacher/gallery-entries/${e.id}/cover`, { method: "DELETE" }); await refresh(); }));
      if (e.source_type === "github" && e.mode === "import") actions.append(button("Neu importieren", async () => {
        const r = await write(`/api/teacher/gallery-entries/${e.id}/refresh`, "POST", {});
        status(r.changed.length ? `Neu importiert (${r.commit_sha.slice(0, 8)}): ${r.changed.length} Datei(en) geändert${r.changed.length <= 5 ? " — " + r.changed.join(", ") : ""}` : "Bereits aktuell (" + r.commit_sha.slice(0, 8) + ").");
        await refresh();
      }));
      actions.append(button("Löschen", async () => {
        if (!confirm("Galerie-Eintrag löschen?" + (e.source_type === "github" && e.mode === "import" ? " Das importierte Projekt wird mit gelöscht." : ""))) return;
        await api(`/api/teacher/gallery-entries/${e.id}`, { method: "DELETE" }); await refresh();
      }, "danger"));
      card.append(actions);
      list.append(card);
    }
  }
  async function loadCatalog() {
    const box = $("gallery-catalog"); box.textContent = "Lade Katalog …";
    const data = await api("/api/teacher/gallery-entries/catalog");
    box.replaceChildren();
    if (!data.examples.length) { box.textContent = "Katalog ist leer."; return; }
    for (const ex of data.examples) {
      const row = document.createElement("p");
      row.append(document.createTextNode(`${ex.name} · ${ex.category || "—"} · ${ex.license || "—"} `));
      row.append(
        button("Importieren", async () => { await write("/api/teacher/gallery-entries/from-catalog", "POST", { name: ex.name, mode: "import" }); await refresh(); }),
        button("Nur verlinken", async () => { await write("/api/teacher/gallery-entries/from-catalog", "POST", { name: ex.name, mode: "link" }); await refresh(); })
      );
      box.append(row);
    }
  }
  const TABS = [...document.querySelectorAll(".tab")].map(b => b.dataset.tab);
  const tabFromHash = () => { const name = location.hash.slice(1); return TABS.includes(name) ? name : "projects"; };
  function activateTab(name) {
    document.querySelectorAll(".tab").forEach(x => {
      const active = x.dataset.tab === name;
      x.classList.toggle("active", active);
      x.setAttribute("aria-selected", String(active));
      x.tabIndex = active ? 0 : -1;
    });
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("hidden", p.id !== "tab-" + name));
  }
  document.querySelector(".tabs").addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    const currentTab = document.activeElement?.dataset?.tab;
    if (currentTab == null) return;
    event.preventDefault();
    const index = TABS.indexOf(currentTab);
    const next = event.key === "Home" ? 0 : event.key === "End" ? TABS.length - 1
      : (index + (event.key === "ArrowRight" ? 1 : -1) + TABS.length) % TABS.length;
    const name = TABS[next];
    if (location.hash === "#" + name) showTab(name).catch(error => status(error.message, true));
    else location.hash = name;
    // Erst nach dem Hashwechsel fokussieren: die Fragmentnavigation setzt den Fokus auf <body>
    // zurück, sobald ein Element dieselbe id trägt (z.B. #gallery im Aufgaben-Tab). Sonst
    // landen die Pfeiltasten wieder auf dem Dokument statt auf dem nächsten Tab.
    const target = document.querySelector('.tab[data-tab="' + name + '"]');
    if (target) target.focus();
  });
  async function showTab(name) {
    activateTab(name);
    if(name==="tasks") await loadGallery();
    if(name==="gallery") await renderGallery();
  }
  // Der Hash ist die Adresse des Tabs: Neuladen, Lesezeichen und Zurück-Button bleiben auf dem Bereich.
  document.querySelectorAll(".tab").forEach(b=>b.addEventListener("click",guarded(async()=>{
    if (location.hash === "#" + b.dataset.tab) await showTab(b.dataset.tab);
    else location.hash = b.dataset.tab;
  })));
  window.addEventListener("hashchange", guarded(async()=>{ await showTab(tabFromHash()); }));
  activateTab(tabFromHash());
  $("course-create-form").addEventListener("submit",guarded(async e=>{await write("/api/teacher/courses","POST",{title:e.target.elements.namedItem("title").value,school_year:e.target.school_year.value});e.target.reset();await refresh();}));
  $("project-create-form").addEventListener("submit",guarded(async e=>{
    const f=e.target;
    const mode = f.access_mode.value, type = f.project_type.value;
    const result = await write("/api/teacher/projects", "POST", {
      count: mode === "moodle_link" ? 1 : Number(f.count.value),
      course_id: f.course_id.disabled ? null : Number(f.course_id.value) || null,
      template_project_id: Number(f.template_project_id.value) || null,
      title: f.elements.namedItem("title").disabled ? null : f.elements.namedItem("title").value.trim() || null,
      project_type: type,
      access_mode: mode,
      code_readonly_days: f.code_readonly_days.value ? Number(f.code_readonly_days.value) : null,
      writable_until: f.writable_until.value ? new Date(f.writable_until.value).toISOString() : null,
      code_expires_at: f.code_expires_at.value ? new Date(f.code_expires_at.value).toISOString() : null,
    });
    $("new-codes").textContent = result.projects.map(p => p.pseudonym ? p.pseudonym + " · " + p.code : p.code).join("\n");
    $("new-codes").classList.remove("hidden");
    const downloads = $("new-code-downloads");
    downloads.hidden = type !== "student" || mode === "moodle_link";
    if (!downloads.hidden) {
      const params = new URLSearchParams({access_mode: mode});
      for (const p of result.projects) params.append("id", p.id);
      $("download-name-mapping").href = "/api/teacher/code-downloads.xlsx?" + params;
      $("download-code-cards").href = "/api/teacher/code-downloads.docx?" + params;
    }
    await refresh();
  }));
  const taskItemPlaceholder = kind => kind === "checkbox" ? "z. B. Spieler bewegt sich mit den Pfeiltasten" : "z. B. Tipp: Schau dir on_key_down im Beispiel an";
  function newTaskItemRow(kind = "text") {
    const li = document.createElement("li");
    const kindSel = document.createElement("select"); kindSel.name = "kind"; kindSel.setAttribute("aria-label", "Aufgabentyp");
    kindSel.append(new Option("Information / Tipp", "text"), new Option("Checkbox (abhakbar)", "checkbox"));
    kindSel.value = kind;
    const input = document.createElement("input"); input.name = "prompt"; input.maxLength = 2000;
    input.placeholder = taskItemPlaceholder(kind); input.setAttribute("aria-label", "Aufgabentext");
    kindSel.addEventListener("change", () => { input.placeholder = taskItemPlaceholder(kindSel.value); });
    li.append(kindSel, input, button("Entfernen", () => li.remove(), "danger"));
    return li;
  }
  function resetNewTaskItems() { const list = $("new-task-items"); list.replaceChildren(newTaskItemRow()); }
  $("add-task-item").addEventListener("click", () => $("new-task-items").append(newTaskItemRow()));
  $("task-create-form").addEventListener("submit",guarded(async e=>{
    const f=e.target;
    const title=f.elements.namedItem("title").value;
    const created=await write("/api/teacher/tasks","POST",{title,description:f.description.value,course_id:Number(f.course_id.value)||null,is_template_for_new_projects:f.is_template_for_new_projects.checked});
    const tid=created.task.id;
    for (const li of $("new-task-items").querySelectorAll("li")) {
      const kind=li.querySelector("select[name=kind]").value, promptText=li.querySelector("input[name=prompt]").value.trim();
      if (promptText) await write(`/api/teacher/tasks/${tid}/items`,"POST",{kind,prompt:promptText});
    }
    const starter=Number(f.starter_project_id.value)||null;
    if (starter) await write(`/api/teacher/tasks/${tid}/assign`,"POST",{project_ids:[starter]});
    f.reset(); resetNewTaskItems(); await refresh();
    status(`Aufgabe „${title}“ angelegt.`);
  }));
  $("project-filter-course").addEventListener("change", () => {
    hideStudentCodes();
    renderProjects();
    renderTemplateCodes();
  });
  for (const id of ["project-filter-state", "project-filter-type"]) $(id).addEventListener("change", renderProjects);
  $("show-student-codes").addEventListener("click", guarded(async () => {
    if (shownStudentCodes) {
      hideStudentCodes();
      renderProjects(true);
    } else await showStudentCodes();
  }));
  $("project-search").addEventListener("input",renderProjects);$("task-filter-course").addEventListener("change",renderTasks);
  $("refresh-projects").addEventListener("click",guarded(refresh));
  $("select-all-projects").addEventListener("change",e=>{document.querySelectorAll(".project-select").forEach(c=>c.checked=e.target.checked);updateSelection();});
  $("projects-table").addEventListener("change",updateSelection);
  const updateCodeMode = () => {
    const form = $("project-create-form"), teacher = form.project_type.value === "teacher";
    const title = form.elements.namedItem("title");
    if (teacher) form.access_mode.value = "project";
    form.access_mode.disabled = teacher;
    const mode = form.access_mode.value, template = mode !== "project";
    // Ein Moodle-Link darf ohne Startprojekt auskommen: Dann beginnt jede Person leer,
    // und die Klasse der neuen Projekte wird hier gewählt.
    const emptyLink = mode === "moodle_link" && !form.template_project_id.value;
    form.count.disabled = mode === "moodle_link";
    form.count.closest("label").hidden = form.count.disabled;
    form.course_id.disabled = teacher || (template && !emptyLink);
    form.course_id.closest("label").hidden = form.course_id.disabled;
    title.disabled = template;
    title.closest("label").hidden = template;
    form.template_project_id.required = template && !emptyLink;
    form.template_project_id.options[0].text = template && !emptyLink ? "Bitte auswählen" : "Leeres Projekt";
    document.querySelectorAll(".project-access-field").forEach(label => label.hidden = template);
    const descriptions = {
      project: teacher
        ? "Der Projektcode öffnet das Lehrer-Beispiel; später für die Galerie freigebbar."
        : "Jeder Code öffnet ein eigenes Schülerprojekt.",
      template_once: "Jeder Kopiercode erzeugt beim ersten Einlösen eine Kopie mit eigenem Projektcode.",
      moodle_link: emptyLink
        ? "Ein gemeinsamer Link für Moodle; jede Person beginnt mit einem leeren Projekt in der gewählten Klasse."
        : "Ein gemeinsamer Link für Moodle; jede Person erhält beim ersten Start eine eigene Kopie.",
    };
    $("access-mode-hint").textContent = descriptions[mode];
    $("code-expiry-hint").textContent = template ? "Das Datum begrenzt die Einlösung des Kopiercodes oder Moodle-Links."
      : "„Bearbeitbar bis“ startet den Schreibschutz; der Code gilt bis zum früheren der beiden Daten.";
  };
  for (const field of ["project_type", "access_mode", "template_project_id"]) $("project-create-form").elements.namedItem(field).addEventListener("change", updateCodeMode);
  updateCodeMode();
  $("bulk-lock").addEventListener("click",guarded(()=>bulk({read_only:true})));$("bulk-unlock").addEventListener("click",guarded(()=>bulk({read_only:false})));
  $("bulk-move").addEventListener("click",guarded(()=>bulk({course_id:Number($("bulk-course").value)||null})));
  $("bulk-revoke-codes").addEventListener("click", guarded(() => revokeStudentCodes(selectedProjectIds())));
  $("gallery-search").addEventListener("click",guarded(loadGallery));
  resetNewTaskItems();
  $("namejoin-file").addEventListener("change",guarded(async event=>{
    const file=event.target.files[0];if(!file)return;const workbook=XLSX.read(await file.arrayBuffer(),{type:"array"});
    const rows=XLSX.utils.sheet_to_json(workbook.Sheets[workbook.SheetNames[0]],{header:1});
    const header = (rows.shift() || []).map(s => String(s).trim().toLowerCase());
    const codeIndex = header.indexOf("code"), pseudonymIndex = header.indexOf("pseudonym");
    const nameIndex = header.includes("echter nutzer") ? header.indexOf("echter nutzer") : header.indexOf("name");
    if ((codeIndex < 0 && pseudonymIndex < 0) || nameIndex < 0) throw new Error("Die Datei benötigt „Code“ oder „Pseudonym“ sowie „Echter Nutzer“ (in älteren Dateien „Name“).");
    nameMap.clear(); pseudonymNames.clear(); workspaceNames.clear();
    localNameCount = 0;
    for (const row of rows) {
      const name = String(row[nameIndex] ?? "").trim();
      const pseudonym = String(row[pseudonymIndex] ?? "").trim().toLowerCase();
      const code = String(row[codeIndex] ?? "").trim().toUpperCase();
      if (!name || (!pseudonym && !code)) continue;
      if (pseudonym) pseudonymNames.set(pseudonym, name);
      else nameMap.set(code, name);
      localNameCount++;
    }
    $("namejoin-status").textContent = localNameCount + " Zuordnungen lokal geladen.";
    await refresh();
  }));
  $("gallery-refresh").addEventListener("click", guarded(refresh));
  $("gallery-backfill").addEventListener("click", guarded(async () => {
    const r = await write("/api/teacher/gallery-entries/backfill", "POST", {});
    status(`${r.created} bestehende Freigabe(n) als versteckte Galerie-Einträge übernommen — bei Bedarf in der Liste veröffentlichen.`);
    await refresh();
  }));
  $("gallery-catalog-load").addEventListener("click", guarded(loadCatalog));
  $("gallery-catalog-all").addEventListener("click", guarded(async () => {
    const url = "/api/teacher/gallery-entries/from-catalog-all";
    const box = $("gallery-catalog-status"), plan = $("gallery-sync-plan");
    plan.replaceChildren();
    box.textContent = "Prüfe Katalog …";
    const preview = await write(url, "POST", {preview:true});
    const rows = Object.entries(preview.plan);
    const count = key => rows.filter(([, item]) => item.action === key).length;
    box.textContent = `${count("create")} neu · ${count("update")} aktualisieren · ${count("protected")} geschützt · ${count("unchanged")} unverändert`;
    const labels = {create:"Veröffentlichen", update:"Aktualisieren", protected:"Geschützt"};
    const fields = {title:"Titel", description:"Beschreibung", tags:"Tags", category:"Kategorie", license:"Lizenz", commit:"Projektdateien", learning:"Lernmaterial", compare:"Stilvergleich"};
    const list = document.createElement("ul");
    for (const [slug, item] of rows) {
      if (item.action === "unchanged") continue;
      const line = document.createElement("li");
      const changes = item.fields?.map(field => fields[field]).join(", ");
      line.textContent = `${labels[item.action]}: ${slug}${changes ? " – " + changes : ""}`;
      list.append(line);
    }
    plan.append(list);
    if (!count("create") && !count("update")) return;
    const hint = document.createElement("p");
    hint.textContent = "Neue Beispiele werden öffentlich. Eigene Kurztexte und Cover bleiben erhalten. Die bisherige Processing-Sammlung wird nach vollständigem Import ausgeblendet.";
    plan.append(hint, button("Änderungen veröffentlichen", async () => {
      plan.replaceChildren();
      box.textContent = "Import läuft …";
      try {
        const result = await api(url, {method:"POST", body:JSON.stringify({revision:preview.revision}), timeoutMs:600000});
        box.textContent = `${result.created.length} neu · ${result.updated.length} aktualisiert · ${result.skipped.length} übersprungen · ${result.failed.length} Fehler`;
        for (const failure of result.failed) {
          const line = document.createElement("p");
          line.textContent = `${failure.name}: ${failure.error}`;
          plan.append(line);
        }
        await refresh();
      } catch (error) {
        box.textContent = "Bitte den Abgleich erneut prüfen.";
        throw error;
      }
    }, ""), button("Abbrechen", () => { plan.replaceChildren(); box.textContent = ""; }));
  }));
  $("gallery-create-form").addEventListener("submit", guarded(async e => {
    const f = e.target;
    const result = await write("/api/teacher/gallery-entries", "POST", {
      mode: f.mode.value, repo_url: f.repo_url.value.trim(), repo_path: f.repo_path.value.trim() || null,
      commit_sha: f.commit_sha.value.trim() || null, slug: f.slug.value.trim() || null,
      title: f.title.value.trim() || null, category: f.category.value.trim() || null,
      author_alias: f.author_alias.value.trim() || null, license: f.license.value.trim() || null,
    });
    f.reset(); status(`„${result.entry.title}“ zur Galerie hinzugefügt (${result.entry.slug}).`); await refresh();
  }));
  guarded(async()=>{const session=await api("/api/auth/session");sessionStorage.setItem("csrf",session.csrf);await refresh();await showTab(tabFromHash());})();
})();
