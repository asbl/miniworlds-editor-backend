/* Öffentliche Galerie (gallery.miniworlds.opencoding.de) */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const fields = { q: $("g-q"), category: $("g-category"), source: $("g-source"), sort: $("g-sort") };
  const defaults = { q: "", category: "", source: "", sort: "newest" };
  const levels = { leicht: "Leicht", mittel: "Mittel", schwer: "Schwer" };
  const categories = { processing: "Processing", objects_first: "Objects First", classes_first: "Classes First" };
  const categoryLabel = value => Object.hasOwn(categories, value) ? categories[value] : value;
  const grid = $("g-grid"), status = $("g-status"), more = $("g-more");
  const reset = $("g-reset"), retry = $("g-retry"), fallback = $("g-sketches-fallback");
  const dialog = $("g-report"), reportForm = $("g-report-form"), reportMessage = $("g-report-msg");
  const reason = reportForm.elements.namedItem("reason"), send = $("g-report-submit");
  const requestTimeout = 15000;
  let active, debounce, retryReset, offset = 0, reportEntry;

  function restoreFilters() {
    const params = new URLSearchParams(location.search);
    for (const [key, field] of Object.entries(fields)) {
      let value = params.get(key) || defaults[key];
      if (key === "q" || key === "category") value = value.slice(0, key === "q" ? 100 : 64);
      if (key === "category" && value && !Array.from(field.options).some(option => option.value === value)) {
        field.add(new Option(categoryLabel(value), value));
      }
      field.value = value;
      if (field.tagName === "SELECT" && field.selectedIndex === -1) field.value = defaults[key];
    }
  }

  function filters() {
    return { q: fields.q.value.trim().slice(0, 100), category: fields.category.value, source: fields.source.value, sort: fields.sort.value };
  }

  function updateUrl(push) {
    const url = new URL(location.href);
    const values = Object.entries(filters());
    for (const [key, value] of values) {
      if (value === defaults[key]) url.searchParams.delete(key);
      else url.searchParams.set(key, value);
    }
    if (url.href !== location.href) history[push ? "pushState" : "replaceState"](history.state, "", url);
    reset.hidden = !values.some(([key, value]) => value !== defaults[key]);
  }

  function updateCategories(categories, selected) {
    const select = fields.category;
    const values = [...categories];
    if (selected && !values.includes(selected)) values.push(selected);
    if (Array.from(select.options).slice(1).map(option => option.value).join("\n") === values.join("\n")) return;
    select.replaceChildren(new Option("Alle", ""), ...values.map(value => new Option(categoryLabel(value), value)));
    select.value = selected;
  }

  async function load(replace) {
    clearTimeout(debounce);
    if (!replace && active) return;
    active?.abort();
    const request = new AbortController();
    active = request;
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      request.abort();
    }, requestTimeout);
    const current = filters();
    const params = new URLSearchParams({ ...current, limit: "24", offset: String(replace ? 0 : offset) });
    const retryFocused = document.activeElement === retry;
    retry.hidden = true;
    fallback.hidden = true;
    if (replace) {
      more.hidden = true;
      grid.replaceChildren();
    }
    more.setAttribute("aria-disabled", "true");
    grid.setAttribute("aria-busy", "true");
    status.textContent = replace ? "Beispiele werden gesucht …" : "Weitere Beispiele werden geladen …";

    try {
      const response = await fetch("/api/gallery?" + params, { signal: request.signal });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (request !== active) return;
      updateCategories(data.categories, current.category);
      const cards = data.entries.map(card);
      if (replace) grid.replaceChildren(...cards);
      else grid.append(...cards);
      offset = (replace ? 0 : offset) + cards.length;
      const moveFocus = !replace && document.activeElement === more;
      more.hidden = offset >= data.total;
      if (moveFocus && cards.length) {
        const heading = cards[0].querySelector("h2");
        heading.tabIndex = -1;
        heading.focus();
      }
      fallback.hidden = data.total > 0 || current.category !== "processing" || !!current.q || !!current.source;
      status.textContent = data.total
        ? `${data.total} Beispiel${data.total === 1 ? "" : "e"}`
        : fallback.hidden ? "Keine Beispiele gefunden." : "Einzelne Skizzen sind in der Galerie noch nicht veröffentlicht.";
      if (retryFocused && document.activeElement === document.body) fields.q.focus();
    } catch (error) {
      if (request !== active || (request.signal.aborted && !timedOut)) return;
      status.textContent = replace ? "Die Galerie konnte nicht geladen werden." : "Weitere Beispiele konnten nicht geladen werden.";
      retryReset = replace;
      retry.hidden = false;
      if (retryFocused && document.activeElement === document.body) retry.focus();
    } finally {
      clearTimeout(timer);
      if (request === active) {
        active = null;
        more.removeAttribute("aria-disabled");
        grid.removeAttribute("aria-busy");
      }
    }
  }

  function element(tag, value, className) {
    const node = document.createElement(tag);
    if (value) node.textContent = value;
    if (className) node.className = className;
    return node;
  }

  function link(url, label, title, className, newTab = false) {
    const node = element("a", label, className);
    node.href = url;
    node.setAttribute("aria-label", `${label}: ${title}${newTab ? " (neuer Tab)" : ""}`);
    if (newTab) {
      node.target = "_blank";
      node.rel = "noopener";
    }
    return node;
  }

  function card(entry) {
    const article = element("article", "", "gallery-card");
    if (entry.preview_url) {
      const img = element("img", "", "gallery-cover");
      img.alt = "";
      img.loading = "lazy";
      img.addEventListener("error", () => img.remove(), { once: true });
      img.src = entry.preview_url;
      article.append(img);
    }

    const body = element("div", "", "gallery-card-body");
    const meta = [categoryLabel(entry.category || "Allgemein")];
    if (entry.category === "processing" && entry.tags.includes("objects_first")) meta.push("Objects First");
    const level = entry.tags.find(tag => Object.hasOwn(levels, tag));
    if (level) meta.push(levels[level]);
    if (entry.uses_keyboard) meta.push("Tastatur");
    if (entry.author_alias) meta.push("von " + entry.author_alias);
    body.append(element("p", meta.join(" · "), "muted"), element("h2", entry.title));
    if (entry.short_description) body.append(element("p", entry.short_description));

    const actions = element("div", "", "gallery-card-actions");
    if (entry.collection_query) {
      actions.append(link(entry.collection_query, "Skizzen entdecken", entry.title, "button gallery-primary"));
    } else {
      if (entry.player_url) actions.append(link(entry.player_url, "Starten", entry.title, "button gallery-primary"));
      if (entry.edit_url) actions.append(link(entry.edit_url, "Im Editor öffnen", entry.title, "button secondary", true));
    }
    if (!entry.page_url && !entry.collection_query && entry.github_url) {
      actions.append(link(entry.github_url, "Auf GitHub ansehen", entry.title, "button gallery-primary", true));
    }
    const secondary = element("div", "", "gallery-card-links");
    if (entry.page_url) secondary.append(link(entry.page_url, "Code ansehen", entry.title));
    const report = element("button", "Melden", "gallery-text-button");
    report.type = "button";
    report.setAttribute("aria-label", "Melden: " + entry.title);
    report.setAttribute("aria-haspopup", "dialog");
    report.addEventListener("click", () => {
      reportEntry = { slug: entry.slug, trigger: report };
      $("g-report-project").textContent = entry.title;
      reportForm.hidden = false;
      reportForm.reset();
      send.hidden = false;
      send.disabled = false;
      reportMessage.textContent = "";
      dialog.showModal();
      reason.focus();
    });
    secondary.append(report);
    body.append(actions, secondary);
    article.append(body);
    return article;
  }

  $("g-search").addEventListener("submit", event => {
    event.preventDefault();
    updateUrl(false);
    load(true);
  });
  fields.q.addEventListener("input", () => {
    updateUrl(false);
    clearTimeout(debounce);
    active?.abort();
    more.hidden = true;
    retry.hidden = true;
    fallback.hidden = true;
    debounce = setTimeout(() => load(true), 250);
  });
  for (const field of [fields.category, fields.source, fields.sort]) {
    field.addEventListener("change", () => {
      updateUrl(true);
      load(true);
    });
  }
  window.addEventListener("popstate", () => {
    restoreFilters();
    updateUrl(false);
    load(true);
  });
  reset.addEventListener("click", () => {
    for (const [key, field] of Object.entries(fields)) field.value = defaults[key];
    fields.q.focus();
    updateUrl(true);
    load(true);
  });
  retry.addEventListener("click", () => load(retryReset));
  more.addEventListener("click", () => load(false));

  $("g-report-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    if (reportEntry?.trigger.isConnected) reportEntry.trigger.focus();
    else fields.q.focus();
    reportEntry = null;
  });
  reportForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (send.disabled) return;
    const value = reason.value.trim();
    if (!value) {
      reportMessage.textContent = "Bitte gib einen Grund für die Meldung ein.";
      reason.focus();
      return;
    }
    const entry = reportEntry;
    send.disabled = true;
    reportMessage.textContent = "Meldung wird gesendet …";
    const request = new AbortController();
    const timer = setTimeout(() => request.abort(), requestTimeout);
    try {
      const response = await fetch(`/api/gallery/${encodeURIComponent(entry.slug)}/report`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: value }),
        signal: request.signal,
      });
      if (entry !== reportEntry || !dialog.open) return;
      if (response.status === 429) {
        reportMessage.textContent = "Zu viele Meldungen. Bitte versuche es später erneut.";
      } else if (response.ok) {
        reportMessage.textContent = "Danke für die Meldung.";
        reportForm.hidden = true;
        send.hidden = true;
        $("g-report-close").focus();
      } else {
        reportMessage.textContent = "Meldung fehlgeschlagen. Bitte versuche es erneut.";
      }
    } catch {
      if (entry === reportEntry && dialog.open) reportMessage.textContent = "Meldung fehlgeschlagen. Bitte versuche es erneut.";
    } finally {
      clearTimeout(timer);
      if (entry === reportEntry) send.disabled = false;
    }
  });

  restoreFilters();
  updateUrl(false);
  load(true);
})();
