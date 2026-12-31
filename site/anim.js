// The two animations of the project website: the hero's request story and the architecture picture's steps.
// Each runs on its own clock, which stops while it is off screen or the tab is hidden. With reduced motion (or
// without JavaScript) the markup stays a still picture: nothing here moves it.
(function () {
  "use strict";
  var root = document.documentElement;
  var reduce = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

  function clamp01(x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
  function ease(x) { x = clamp01(x); return x < 0.5 ? 2 * x * x : 1 - Math.pow(-2 * x + 2, 2) / 2; }
  // The point a fraction f along a polyline [[x, y], ...].
  function along(points, f) {
    var lens = [], total = 0, i;
    for (i = 1; i < points.length; i++) {
      var l = Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]);
      lens.push(l); total += l;
    }
    var d = clamp01(f) * total;
    for (i = 0; i < lens.length; i++) {
      if (d <= lens[i] || i === lens.length - 1) {
        var k = lens[i] ? d / lens[i] : 0;
        return [points[i][0] + (points[i + 1][0] - points[i][0]) * k, points[i][1] + (points[i + 1][1] - points[i][1]) * k];
      }
      d -= lens[i];
    }
    return points[points.length - 1];
  }
  function place(dot, p) {
    if (!p) { dot.classList.remove("on"); return; }
    dot.setAttribute("cx", p[0].toFixed(1));
    dot.setAttribute("cy", p[1].toFixed(1));
    dot.classList.add("on");
  }

  // A clock that runs only while its element is on screen, the tab is visible, motion is allowed and nobody paused it.
  function clock(el, render) {
    var t = 0, last = null, onScreen = false, paused = false, raf = 0;
    function running() { return onScreen && !document.hidden && !paused && !reduce.matches; }
    function frame(now) {
      raf = 0;
      if (!running()) { last = null; return; }
      if (last !== null) t += Math.min(now - last, 100) / 1000;
      last = now;
      render(t, true);
      raf = requestAnimationFrame(frame);
    }
    function kick() { if (running() && !raf) raf = requestAnimationFrame(frame); if (!running()) last = null; }
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (entries) { onScreen = entries[entries.length - 1].isIntersecting; kick(); },
        { threshold: 0.15 }).observe(el);
    } else { onScreen = true; }
    document.addEventListener("visibilitychange", kick);
    if (reduce.addEventListener) reduce.addEventListener("change", function () { if (reduce.matches) render(-1, false); kick(); });
    return {
      seek: function (s) { t = s; render(t, false); },
      pause: function (p) { paused = p; kick(); },
      paused: function () { return paused; },
      kick: kick,
    };
  }

  // ------------------------------------------------------------------ hero: one API, many machines
  var stage = document.getElementById("hero-stage");
  if (stage) (function () {
    var STEP = 3.2;
    var CALLS = [
      'client.chat.completions.create(model="qwen3-8b", …)',
      'client.embeddings.create(model="bge-m3", …)',
      'client.audio.transcriptions.create(model="whisper-small", …)',
    ];
    var typed = stage.querySelector(".st-typed");
    var svg = stage.querySelector(".stage-wires");
    var wires = svg.querySelector(".wires");
    var req = svg.querySelector(".st-req"), res = svg.querySelector(".st-res");
    var app = stage.querySelector(".st-app"), gw = stage.querySelector(".st-gw");
    var machines = [].slice.call(stage.querySelectorAll("[data-m]"));
    var rows = [].slice.call(stage.querySelectorAll("[data-r]"));
    var pts = null;

    function box(el) {
      var s = stage.getBoundingClientRect(), r = el.getBoundingClientRect();
      return { x: r.left - s.left + r.width / 2, y: r.top - s.top + r.height / 2, hw: r.width / 2, hh: r.height / 2 };
    }
    // The anchor where a wire leaves box a towards box b: the middle of the facing side (side by side at 1440 px,
    // stacked at 390 px), so a wire never crosses another card.
    var stacked = false;
    function edge(a, b) {
      if (!stacked) return [a.x + (b.x > a.x ? a.hw : -a.hw), a.y];
      return [a.x, a.y + (b.y > a.y ? a.hh : -a.hh)];
    }
    // The wires run between the cards and follow the layout.
    function measure() {
      svg.setAttribute("viewBox", "0 0 " + stage.clientWidth + " " + stage.clientHeight);
      var A = box(app), G = box(gw);
      stacked = G.y - G.hh >= A.y + A.hh - 1;   // the phone layout: the gateway below the app
      pts = { appOut: edge(A, G), gwIn: edge(G, A), m: machines.map(function (el) {
        var M = box(el);
        return { gwOut: edge(G, M), mIn: edge(M, G) };
      }) };
      var d = "M" + pts.appOut.join(" ") + "L" + pts.gwIn.join(" ");
      pts.m.forEach(function (m) { d += "M" + m.gwOut.join(" ") + "L" + m.mIn.join(" "); });
      wires.innerHTML = "";
      var path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", d);
      path.setAttribute("class", "st-wire");
      wires.appendChild(path);
    }

    function render(t, moving) {
      if (!pts) measure();
      if (t < 0 || !moving && reduce.matches) {   // the still picture
        stage.classList.remove("playing");
        typed.textContent = CALLS[0].replace(/\./g, ".\u200b");
        place(req, null); place(res, null);
        machines.forEach(function (m) { m.classList.remove("busy"); });
        gw.classList.remove("busy");
        rows.forEach(function (r) { r.classList.remove("fresh"); });
        return;
      }
      stage.classList.add("playing");
      var n = Math.floor(t / STEP) % CALLS.length, u = t % STEP;
      var call = CALLS[n];   // (a zero-width space after each dot lets a long call wrap between names)
      typed.textContent = call.slice(0, Math.round(call.length * clamp01(u / 0.8))).replace(/\./g, ".\u200b");
      var m = pts.m[n];
      if (u >= 0.8 && u < 1.3) place(req, along([pts.appOut, pts.gwIn], ease((u - 0.8) / 0.5)));
      else if (u >= 1.55 && u < 2.05) place(req, along([m.gwOut, m.mIn], ease((u - 1.55) / 0.5)));
      else place(req, null);
      if (u >= 2.55 && u < 2.85) place(res, along([m.mIn, m.gwOut], ease((u - 2.55) / 0.3)));
      else if (u >= 2.9 && u < 3.2) place(res, along([pts.gwIn, pts.appOut], ease((u - 2.9) / 0.3)));
      else place(res, null);
      gw.classList.toggle("busy", (u >= 1.25 && u < 1.6) || (u >= 2.8 && u < 2.95));
      machines.forEach(function (el, i) { el.classList.toggle("busy", i === n && u >= 2.0 && u < 2.75); });
      rows.forEach(function (r, i) { r.classList.toggle("fresh", i === n && u >= 3.0 || i === (n + 2) % 3 && u < 0.5 && t > STEP); });
    }

    var c = clock(stage, render);
    window.addEventListener("resize", function () { measure(); });
    render(-1, false);
    c.kick();
  })();

  // ------------------------------------------------------------------ architecture: four steps and the heartbeats
  var play = document.getElementById("arch-play");
  if (play) (function () {
    var STEP = 2.6, BEAT = 3.0;
    var wide = document.querySelector(".arch-wide"), tall = document.querySelector(".arch-tall");
    var figure = play.closest(".arch");
    var buttons = [].slice.call(play.querySelectorAll("[data-step]"));
    var toggle = document.getElementById("arch-toggle");
    // Routes in each picture's own coordinates (its viewBox).
    var R = {
      wide: {
        toGw: [[204, 215], [296, 215], [318, 140]],
        toM: [[[550, 140], [574, 160], [756, 90]], [[550, 140], [574, 215], [756, 220]], [[550, 140], [574, 270], [756, 350]]],
        toCloud: [[550, 140], [560, 150], [560, 390], [430, 390], [430, 410]],
        beat: [[[756, 90], [574, 160]], [[756, 220], [574, 215]], [[756, 350], [574, 270]]],
      },
      tall: {
        toGw: [[180, 88], [180, 196]],
        toM: [70, 180, 290].map(function (x) { return [[320, 208], [330, 208], [330, 432], [x, 432], [x, 452]]; }),
        toCloud: [[320, 208], [330, 208], [330, 432], [350, 432], [350, 620], [322, 620]],
        beat: [70, 180, 290].map(function (x) { return [[x, 450], [x, 394]]; }),
      },
    };
    var pics = [[wide, R.wide], [tall, R.tall]].filter(function (p) { return p[0]; }).map(function (p) {
      var svg = p[0];
      return {
        r: p[1],
        k: function (name) { return [].slice.call(svg.querySelectorAll('[data-k="' + name + '"]')); },
        req: svg.querySelector(".a-dot-req"), res: svg.querySelector(".a-dot-res"),
        beats: [].slice.call(svg.querySelectorAll("[data-beat]")),
        all: [].slice.call(svg.querySelectorAll("[data-k]")),
      };
    });

    function render(t, moving) {
      var still = t < 0;
      var step = still ? -1 : Math.floor(t / STEP) % 4, u = still ? 0 : t % STEP;
      var mi = still ? 0 : Math.floor(t / (4 * STEP)) % 3;        // which machine answers this round
      figure.classList.toggle("playing", !still);
      buttons.forEach(function (b, i) {
        b.classList.toggle("on", i === step);
        b.setAttribute("aria-current", i === step ? "step" : "false");
      });
      pics.forEach(function (p) {
        var on = {};
        var r = p.r, f = moving ? u / 1.6 : 1;
        place(p.req, null); place(p.res, null);
        if (step === 0) { place(p.req, along(r.toGw, ease(f))); on.programs = u < 0.8 || !moving; if (f >= 0.85) on.gateway = true; }
        if (step === 1) { on.gateway = on.sched = true; place(p.req, along(r.toM[mi], ease(f))); if (f >= 0.85) on["m" + mi] = true; }
        if (step === 2) {
          on["m" + mi] = true;
          // machine -> the gateway's edge, then out of its other edge back to the program (hidden inside the gateway)
          var g = moving ? u / 1.9 : 1;
          if (g < 0.5) place(p.res, along(r.toM[mi].slice().reverse(), ease(g / 0.45)));
          else if (g >= 0.55) place(p.res, along(r.toGw.slice().reverse(), ease((g - 0.55) / 0.45)));
          if (!moving || u >= 1.7) on.programs = true;
        }
        if (step === 3) { on.gateway = true; place(p.req, along(r.toCloud, ease(f))); if (f >= 0.85) on.cloud = true; }
        p.all.forEach(function (el) { el.classList.toggle("on", !!on[el.getAttribute("data-k")]); });
        // heartbeats: each agent says it is there every few seconds, offset by a second
        p.beats.forEach(function (dot, i) {
          var b = still ? -1 : (t + i) % BEAT;
          if (moving && b >= 0 && b < 0.7) place(dot, along(r.beat[i], b / 0.7)); else place(dot, null);
          p.k("b" + i).forEach(function (el) { el.classList.toggle("beat", moving && b >= 0 && b < 0.5); });
        });
      });
    }

    var c = clock(figure, render);
    function label() {
      var key = c.paused() ? "how.play" : "how.pause";
      var d = (window.FY_SITE_I18N || {})[root.getAttribute("lang") === "zh-TW" ? "zh-TW" : "en"] || {};
      toggle.setAttribute("data-i18n-aria", key);
      if (d[key]) toggle.setAttribute("aria-label", d[key]);
      toggle.classList.toggle("paused", c.paused());
    }
    buttons.forEach(function (b) {
      b.addEventListener("click", function () {
        var i = +b.getAttribute("data-step");
        c.pause(true);
        c.seek(i * STEP);
        label();
      });
    });
    toggle.addEventListener("click", function () { c.pause(!c.paused()); label(); });
    document.querySelectorAll("[data-lang]").forEach(function (b) { b.addEventListener("click", label); });
    render(-1, false);
    label();
    c.kick();
  })();
})();
