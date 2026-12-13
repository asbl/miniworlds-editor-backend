(() => {
  "use strict";
  const section = document.getElementById("challenges");
  const boxes = Array.from(section.querySelectorAll("input"));
  const status = document.getElementById("challenge-status");
  const key = "miniworlds:challenges:" + section.dataset.slug;
  let saved = true;
  function update() {
    const done = boxes.filter(box => box.checked).length;
    status.textContent = `${done} von ${boxes.length} erledigt · ${saved ? "in diesem Browser gespeichert" : "nur bis zum Neuladen"}`;
  }
  try {
    const done = JSON.parse(localStorage.getItem(key) || "[]");
    for (const box of boxes) box.checked = done.includes(box.parentElement.textContent);
  } catch { saved = false; }
  section.addEventListener("change", () => {
    const done = boxes.filter(box => box.checked).map(box => box.parentElement.textContent);
    try { localStorage.setItem(key, JSON.stringify(done)); saved = true; }
    catch { saved = false; }
    update();
  });
  update();
})();
