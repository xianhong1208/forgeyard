// Runs before the first paint: the mode (day/night), the language and the hero option, so nothing flashes.
// The choices are kept in this browser; until one is made the page follows the system and the browser language.
(function () {
  var root = document.documentElement;
  function stored(key) { try { return localStorage.getItem(key); } catch (e) { return null; } }
  var mode = stored("forgeyard.mode");
  if (mode !== "light" && mode !== "dark") {
    mode = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  root.setAttribute("data-mode", mode);
  var lang = stored("forgeyard.site.lang");
  if (lang !== "en" && lang !== "zh-TW") {
    var langs = navigator.languages || [navigator.language || "en"];
    lang = /^zh/i.test(langs[0] || "") ? "zh-TW" : "en";
  }
  root.setAttribute("lang", lang);
  // Preview only (#700): ?hero=1|2 picks the hero option.
  var hero = (location.search.match(/[?&]hero=([12])\b/) || [])[1] || stored("forgeyard.site.hero") || "1";
  root.setAttribute("data-hero", hero === "2" ? "2" : "1");
})();
