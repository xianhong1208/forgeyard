// Day or night before the first paint (src/lib/mode.ts keeps it up to date afterwards): the choice kept in this
// browser, else the system's setting. A plain file, not inline: the page's CSP allows no inline script.
(function () {
  var mode = null;
  try { mode = localStorage.getItem("forgeyard.mode"); } catch (e) { /* storage blocked */ }
  if (mode !== "light" && mode !== "dark") {
    mode = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  document.documentElement.setAttribute("data-mode", mode);
})();
