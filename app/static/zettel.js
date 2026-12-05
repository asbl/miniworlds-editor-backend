(() => {
  "use strict";
  const button = document.getElementById("print-sheet");
  if (button) button.addEventListener("click", () => window.print());
})();
