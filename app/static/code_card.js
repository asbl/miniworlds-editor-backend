(() => {
  const code = location.hash.slice(1);
  if (!/^[A-Z0-9]{1,128}$/.test(code)) return;
  history.replaceState(null, "", location.pathname + location.search);
  const input = document.getElementById("card-code");
  input.value = code;
  document.getElementById("card-details").hidden = false;
  document.getElementById("copy-card-code").addEventListener("click", async () => {
    const status = document.getElementById("copy-card-status");
    try {
      await navigator.clipboard.writeText(code);
      status.textContent = "Code kopiert.";
    } catch {
      input.select();
      status.textContent = "Kopiere den markierten Code.";
    }
  });
})();
