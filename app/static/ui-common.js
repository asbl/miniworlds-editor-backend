/* miniworlds backend — gemeinsame UI-Helfer für alle Seiten.
   CSP: nur externe Dateien. Keine Frameworks, kein DOM-Bau aus untrusted Daten ohne esc(). */
(function () {
  "use strict";

  const REQUEST_TIMEOUT_MS = 15000;
  const statusTimers = new WeakMap();
  const statusDefaults = new WeakMap();

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fmtDate(value) { return value ? new Date(value).toLocaleString("de-DE") : "—"; }

  /* Immer werfen, wenn der Server nicht ok antwortet. Der Body wird einmal gelesen;
     Caller können sich auf `error.status` und `error.body` verlassen. */
  async function request(path, options) {
    const opts = Object.assign({}, options || {});
    const method = String(opts.method || "GET").toUpperCase();
    opts.headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});

    // sessionStorage ist tab-lokal, das Session-Cookie nicht: vor schreibenden
    // Aufrufen immer den aktuellen CSRF-Token holen.
    if (method !== "GET") {
      try {
        const session = await fetch("/api/auth/session", { credentials: "same-origin", cache: "no-store" });
        if (session.ok) sessionStorage.setItem("csrf", (await session.json()).csrf);
      } catch (_) { /* Der eigentliche Aufruf zeigt den Fehler. */ }
    }
    if (sessionStorage.getItem("csrf")) opts.headers["X-CSRF-Token"] = sessionStorage.getItem("csrf");
    if (sessionStorage.getItem("stoken") && (path.indexOf("/api/play") === 0 || path === "/api/auth/claim")) {
      opts.headers["Authorization"] = "Bearer " + sessionStorage.getItem("stoken");
    }

    const externalSignal = opts.signal;
    const timeoutMs = opts.timeoutMs || REQUEST_TIMEOUT_MS;
    delete opts.timeoutMs;
    delete opts.signal;
    let controller = null, timer = 0;
    if (typeof AbortController !== "undefined") {
      controller = new AbortController();
      opts.signal = controller.signal;
      timer = setTimeout(() => controller.abort(), timeoutMs);
      if (externalSignal) {
        if (externalSignal.aborted) controller.abort();
        else externalSignal.addEventListener("abort", () => controller.abort(), { once: true });
      }
    } else if (externalSignal) {
      opts.signal = externalSignal;
    }

    try {
      const response = await fetch(path, opts);
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        const error = new Error(typeof body.detail === "string" ? body.detail : "Die Aktion ist fehlgeschlagen (" + response.status + ").");
        error.status = response.status;
        error.body = body;
        throw error;
      }
      return body;
    } catch (error) {
      if (error && error.name === "AbortError" && !(externalSignal && externalSignal.aborted)) {
        const timeout = new Error("Die Anfrage hat zu lange gedauert. Bitte erneut versuchen.");
        timeout.status = 0;
        throw timeout;
      }
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  /* Einheitliche Statusmeldung: Fehler werden als alert/assertive angekündigt,
     Erfolge als status/polite. Der Timer räumt auch die Fehlerklasse wieder auf. */
  function status(element, text, isError) {
    if (!element) return;
    if (!statusDefaults.has(element)) {
      statusDefaults.set(element, {
        role: element.getAttribute("role") || "status",
        live: element.getAttribute("aria-live") || "polite",
      });
    }
    const original = statusDefaults.get(element);
    element.setAttribute("role", isError ? "alert" : original.role);
    element.setAttribute("aria-live", isError ? "assertive" : original.live);
    element.textContent = text;
    element.classList.toggle("error", !!isError);
    clearTimeout(statusTimers.get(element));
    statusTimers.set(element, setTimeout(() => {
      element.textContent = "";
      element.classList.remove("error");
      element.setAttribute("role", original.role);
      element.setAttribute("aria-live", original.live);
    }, isError ? 12000 : 6000));
  }

  /* Button während eines Requests sperren — verhindert Doppel-Submits. */
  async function pending(button, task) {
    if (!button || button.disabled) return task();
    const label = button.textContent;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    button.textContent = label.trim() ? label + " …" : label;
    try {
      return await task();
    } finally {
      if (button.isConnected) {
        button.textContent = label;
        button.removeAttribute("aria-busy");
        button.disabled = false;
      }
    }
  }

  /* Event-Handler mit pending-Sperre und zentraler Fehlermeldung. */
  function guarded(fn, statusElement) {
    return async event => {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      const target = event && event.currentTarget;
      const trigger = target && target.tagName === "BUTTON" ? target
        : target && target.querySelector ? target.querySelector('button[type="submit"], button:not([type=button])') : null;
      try {
        await pending(trigger, () => fn(event));
      } catch (error) {
        if (statusElement) status(statusElement, (error && error.message) || "Aktion fehlgeschlagen.", true);
        else throw error;
      }
    };
  }

  /* Fokus über Rerender hinweg erhalten: Elemente tragen ein data-focus-key. */
  function focusKey() {
    const active = document.activeElement;
    return active && active.dataset ? active.dataset.focusKey || "" : "";
  }

  function restoreFocus(key) {
    if (!key) return;
    const target = document.querySelector('[data-focus-key="' + key.replace(/"/g, '\\"') + '"]');
    if (target && !target.disabled && typeof target.focus === "function") target.focus({ preventScroll: true });
  }

  window.addEventListener("unhandledrejection", event => {
    const reason = event.reason;
    const message = reason instanceof Error ? reason.message : String(reason);
    const box = document.getElementById("dashboard-status") || document.getElementById("app-status");
    if (box) status(box, "Unerwarteter Fehler: " + message, true);
    console.error("Unhandled rejection:", reason);
  });

  window.miniworldsUI = { esc, fmtDate, request, status, pending, guarded, focusKey, restoreFocus };
})();
