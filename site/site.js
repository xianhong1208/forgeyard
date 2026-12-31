// Forgeyard's project website: language, day/night, copy buttons and (preview only) the hero option.
// No libraries, no requests: everything the page needs is in this folder.
(function () {
  "use strict";
  var root = document.documentElement;
  var I18N = window.FY_SITE_I18N || {};
  var REVEAL_MS = 520;

  function store(key, value) { try { localStorage.setItem(key, value); } catch (e) { /* storage blocked */ } }
  function lang() { return root.getAttribute("lang") === "zh-TW" ? "zh-TW" : "en"; }
  function t(key) { var d = I18N[lang()] || {}; return d[key] !== undefined ? d[key] : (I18N.en || {})[key]; }

  // Text in `backticks` becomes <code>; everything else stays text (no HTML from the dictionary).
  function fill(el, text) {
    while (el.firstChild) el.removeChild(el.firstChild);
    text.split("`").forEach(function (part, i) {
      if (!part) return;
      if (i % 2) { var c = document.createElement("code"); c.textContent = part; el.appendChild(c); }
      else el.appendChild(document.createTextNode(part));
    });
  }

  function applyLang() {
    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      var v = t(el.getAttribute("data-i18n"));
      if (v === undefined) return;
      if (el.tagName === "TITLE") document.title = v; else fill(el, v);
    });
    [["data-i18n-alt", "alt"], ["data-i18n-aria", "aria-label"], ["data-i18n-href", "href"],
     ["data-i18n-content", "content"]].forEach(function (pair) {
      document.querySelectorAll("[" + pair[0] + "]").forEach(function (el) {
        var v = t(el.getAttribute(pair[0]));
        if (v !== undefined) el.setAttribute(pair[1], v);
      });
    });
    document.querySelectorAll("[data-lang]").forEach(function (b) {
      var on = b.getAttribute("data-lang") === lang();
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    applyModeLabel();
  }

  function mode() { return root.getAttribute("data-mode") === "dark" ? "dark" : "light"; }
  function applyModeLabel() {
    var btn = document.getElementById("mode-toggle");
    if (btn) btn.setAttribute("aria-label", t(mode() === "dark" ? "nav.mode.toLight" : "nav.mode.toDark"));
  }
  function setMode(next) {
    root.setAttribute("data-mode", next);
    store("forgeyard.mode", next);
    applyModeLabel();
  }
  // As in the console: the new look spreads out as a circle from the button; at once without View Transitions or
  // when the person asked for less motion.
  function switchMode(event) {
    var next = mode() === "dark" ? "light" : "dark";
    var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (typeof document.startViewTransition !== "function" || reduce) { setMode(next); return; }
    var r = event.currentTarget.getBoundingClientRect();
    var x = r.left + r.width / 2, y = r.top + r.height / 2;
    var radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    var tr = document.startViewTransition(function () { setMode(next); });
    tr.ready.then(function () {
      root.animate({ clipPath: ["circle(0px at " + x + "px " + y + "px)", "circle(" + radius + "px at " + x + "px " + y + "px)"] },
        { duration: REVEAL_MS, easing: "cubic-bezier(0.22, 1, 0.36, 1)", pseudoElement: "::view-transition-new(root)" });
    }).catch(function () { /* skipped: the mode is already applied */ });
  }

  function copy(btn) {
    var src = document.getElementById(btn.getAttribute("data-copy"));
    var text = src ? src.textContent : "";
    var done = function () {
      var label = btn.querySelector("span");
      label.textContent = t("copy.done");
      btn.classList.add("done");
      setTimeout(function () { label.textContent = t("copy.button"); btn.classList.remove("done"); }, 1600);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () { selectText(src); });
    } else {
      selectText(src);
      try { if (document.execCommand("copy")) done(); } catch (e) { /* the text stays selected */ }
    }
  }
  function selectText(el) {
    if (!el) return;
    var range = document.createRange();
    range.selectNodeContents(el);
    var sel = getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  // Preview only (#700): the hero option chip.
  function applyHero() {
    var h = root.getAttribute("data-hero");
    document.querySelectorAll("[data-hero]").forEach(function (b) {
      if (b === root) return;
      var on = b.getAttribute("data-hero") === h;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  document.querySelectorAll("[data-lang]").forEach(function (b) {
    b.addEventListener("click", function () {
      root.setAttribute("lang", b.getAttribute("data-lang"));
      store("forgeyard.site.lang", lang());
      applyLang();
    });
  });
  var toggle = document.getElementById("mode-toggle");
  if (toggle) toggle.addEventListener("click", switchMode);
  document.querySelectorAll("button[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () { copy(b); });
  });
  document.querySelectorAll("button[data-hero]").forEach(function (b) {
    b.addEventListener("click", function () {
      root.setAttribute("data-hero", b.getAttribute("data-hero"));
      store("forgeyard.site.hero", b.getAttribute("data-hero"));
      var url = new URL(location.href);
      url.searchParams.set("hero", b.getAttribute("data-hero"));
      history.replaceState(null, "", url);
      applyHero();
    });
  });
  applyLang();
  applyHero();
})();
