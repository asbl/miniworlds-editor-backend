/* Öffentliche Galerie (gallery.miniworlds.opencoding.de) */
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const defaults = { q: "", category: "", source: "", sort: "featured", topic: "", level: "", kind: "", control: "", trail: "" };
  const fields = Object.fromEntries(Object.keys(defaults).map(key => [key, $("g-" + key)]));
  const controls = {maus:"Maus", tastatur:"Tastatur", beide:"Maus und Tastatur", keine:"Ohne Eingabe"};
  const topicLabel = value => value.charAt(0).toUpperCase() + value.slice(1).replaceAll("_", " ");
  const discovery = $("g-discover");
  let discovered = false;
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
      if (["category", "topic", "trail"].includes(key) && value && !Array.from(field.options).some(option => option.value === value)) {
        field.add(new Option(categoryLabel(value), value));
      }
      field.value = value;
      if (field.tagName === "SELECT" && field.selectedIndex === -1) field.value = defaults[key];
    }
  }

  function filters() {
    const values = Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value]));
    values.q = values.q.trim().slice(0, 100);
    return values;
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
    discovery.hidden = !discovered || !reset.hidden;
    fields.sort.parentElement.hidden = !!fields.trail.value;
    $("g-heading").textContent = fields.trail.value || (reset.hidden ? "Alle Beispiele" : "Suchergebnisse");
  }

  function choose(key, value) {
    fields[key].value = value;
    updateUrl(true);
    load(true);
    fields[key].focus();
    $("g-heading").scrollIntoView({block:"start"});
  }

  function showDiscovery(data) {
    const trails = $("g-trails"), picks = $("g-picks");
    for (const [select, values] of [[fields.trail, Object.keys(data.trails)], [fields.topic, data.topics]]) {
      const selected = select.value;
      if (selected && !values.includes(selected)) values.push(selected);
      select.replaceChildren(new Option("Alle", ""), ...values.map(value => new Option(topicLabel(value), value)));
      select.value = selected;
    }
    for (const [name, count] of Object.entries(data.trails).sort(([left], [right]) => left.localeCompare(right, "de"))) {
      const button = element("button", "", "gallery-trail");
      button.type = "button";
      button.append(element("span", `${count} Schritte`), element("strong", name + " →"));
      button.addEventListener("click", () => choose("trail", name));
      trails.append(button);
    }
    $("g-trails-title").hidden = !trails.childElementCount;
    for (const group of data.groups) {
      const list = element("div", "", "gallery-pick");
      list.append(element("h2", group.title));
      const cover = group.items.find(item => item.image);
      if (cover) {
        const image = element("img");
        image.alt = "";
        image.src = cover.image;
        image.addEventListener("error", () => image.remove(), {once:true});
        list.append(image);
      }
      const links = element("div");
      for (const item of group.items) links.append(link(item.url, item.title, group.title));
      list.append(links);
      picks.append(list);
    }
    discovered = true;
    discovery.hidden = !reset.hidden;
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
    if (!discovered) params.set("discover", "true");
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
      if (data.discovery && !discovered) showDiscovery(data.discovery);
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
      fallback.hidden = data.total > 0 || current.category !== "processing" ||
        Object.entries(current).some(([key, value]) => key !== "category" && key !== "sort" && value);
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
    const learning = entry.learning || {};
    if (controls[learning.control]) meta.push(controls[learning.control]);
    else if (entry.uses_keyboard) meta.push("Tastatur");
    if (entry.author_alias) meta.push("von " + entry.author_alias);
    if (learning.trail) {
      const trail = element("button", `${learning.trail} · Schritt ${learning.step}`, "gallery-text-button");
      trail.type = "button";
      trail.addEventListener("click", () => choose("trail", learning.trail));
      body.append(trail);
    }
    body.append(element("p", meta.join(" · "), "muted"), element("h2", entry.title));
    if (entry.short_description) body.append(element("p", entry.short_description));
    const topics = element("div", "", "gallery-topics");
    for (const topic of entry.tags) {
      if (!Array.from(fields.topic.options).some(option => option.value === topic)) continue;
      const chip = element("button", topicLabel(topic));
      chip.type = "button";
      chip.addEventListener("click", () => choose("topic", topic));
      topics.append(chip);
    }
    if (topics.childElementCount) body.append(topics);
    if (learning.challenges && entry.player_url) {
      body.append(link(entry.player_url + "#challenges", "3 Aufgaben zum Weiterprogrammieren", entry.title, "gallery-tasks-link"));
    }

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
  for (const field of Object.values(fields).filter(field => field.tagName === "SELECT")) {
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
    updateUrl(true);
    load(true);
    $("g-heading").scrollIntoView({block:"start"});
    fields.q.focus({preventScroll:true});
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
