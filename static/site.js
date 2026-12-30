// Theme toggle, project filter and the motion touches. The page is complete without JavaScript;
// everything here is an enhancement and respects prefers-reduced-motion.
(function () {
  var root = document.documentElement;
  var still = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Diagrams follow the theme: with an explicit choice, point every <picture> at the matching file.
  function syncDiagrams() {
    var t = root.dataset.theme;
    document.querySelectorAll("picture[data-light]").forEach(function (pic) {
      var src = pic.querySelector("source"), img = pic.querySelector("img");
      if (!t) { if (src) src.media = "(prefers-color-scheme: dark)"; img.src = pic.dataset.light; return; }
      if (src) src.media = "not all";
      img.src = t === "dark" && src ? pic.dataset.dark : pic.dataset.light;
    });
  }
  function current() {
    return root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  }
  document.querySelector(".theme").addEventListener("click", function () {
    root.dataset.theme = current() === "dark" ? "light" : "dark";
    try { localStorage.setItem("theme", root.dataset.theme); } catch (_) {}
    syncDiagrams();
  });
  syncDiagrams();

  // Project filter.
  var chips = document.querySelectorAll(".chip");
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      chips.forEach(function (c) { c.classList.toggle("on", c === chip); });
      var f = chip.dataset.filter;
      var section = document.getElementById("projects");
      if (section) section.classList.toggle("filtered", f !== "overview");
      if (f === "overview") return;
      document.querySelectorAll(".card").forEach(function (card) {
        card.hidden = f !== "all" && card.dataset.cat !== f;
        if (!card.hidden) card.classList.add("in");
      });
    });
  });

  // "What I do" cards jump to the projects with that filter applied.
  document.querySelectorAll("[data-goto]").forEach(function (a) {
    a.addEventListener("click", function () {
      var chip = document.querySelector('.chip[data-filter="' + a.dataset.goto + '"]');
      if (chip) chip.click();
      if (a.classList.contains("arch-go")) {
        var bar = document.querySelector("#projects .chips"), nav = document.querySelector(".nav");
        if (bar) window.scrollTo({ top: bar.getBoundingClientRect().top + window.scrollY - (nav ? nav.offsetHeight : 0) - 12, behavior: "smooth" });
      }
    });
  });

  // Reveal sections as they scroll into view.

  // Day to day chart: the step-by-step runner starts when the chart scrolls into view; paused for reduced motion.
  var jsvgs = document.querySelectorAll(".jsvg"), jfig = document.querySelector(".journey");
  if (still) jsvgs.forEach(function (s) { if (s.pauseAnimations) { s.pauseAnimations(); s.setCurrentTime(0); } });
  else if (jfig && "IntersectionObserver" in window) {
    var jo = new IntersectionObserver(function (en) {
      if (!en[0].isIntersecting) return;
      jsvgs.forEach(function (s) { if (s.setCurrentTime) s.setCurrentTime(0); });
      jo.disconnect();
    }, { threshold: 0.15 });
    jo.observe(jfig);
  }
  var reveals = document.querySelectorAll(".reveal");
  if (still || !("IntersectionObserver" in window)) {
    reveals.forEach(function (el) { el.classList.add("in"); });
  } else {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); } });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
    reveals.forEach(function (el) { io.observe(el); });
  }

  // Count the hero numbers up once.
  if (!still) {
    document.querySelectorAll(".stats b").forEach(function (b) {
      var m = b.textContent.match(/^(\d+)(.*)$/);
      if (!m) return;
      var end = +m[1], rest = m[2], t0 = null, dur = 1400;
      // "18/18": count only the first number.
      b.textContent = "0" + rest;
      function step(ts) {
        if (t0 === null) t0 = ts;
        var k = Math.min(1, (ts - t0) / dur), eased = 1 - Math.pow(1 - k, 3);
        b.textContent = Math.round(end * eased) + rest;
        if (k < 1) requestAnimationFrame(step);
      }
      setTimeout(function () { requestAnimationFrame(step); }, 300);
    });
  }

  // Type the roles from the headline, one after another.
  var roles = document.querySelector(".roles");
  if (roles && !still && roles.dataset.roles) {
    var list = roles.dataset.roles.split(" ;; "), i = 0, n = 0, del = false;
    roles.classList.add("typing");
    (function tick() {
      var word = list[i];
      n += del ? -1 : 1;
      roles.textContent = word.slice(0, n);
      var wait = del ? 35 : 75;
      if (!del && n === word.length) { del = true; wait = 1800; }
      else if (del && n === 0) { del = false; i = (i + 1) % list.length; wait = 300; }
      setTimeout(tick, wait);
    })();
  }

  // Soft spotlight that follows the pointer on project cards.
  document.querySelectorAll(".card").forEach(function (card) {
    card.addEventListener("pointermove", function (ev) {
      var r = card.getBoundingClientRect();
      card.style.setProperty("--mx", (ev.clientX - r.left) + "px");
      card.style.setProperty("--my", (ev.clientY - r.top) + "px");
    });
  });

  // Scroll progress bar and the active section in the nav.
  var bar = document.querySelector(".progress");
  var totop = document.querySelector(".totop");
  var links = document.querySelectorAll(".nav nav a");
  var targets = Array.prototype.map.call(links, function (a) { return document.querySelector(a.getAttribute("href")); });
  var ticking = false;
  function onScroll() {
    var h = document.documentElement;
    var p = h.scrollTop / Math.max(1, h.scrollHeight - h.clientHeight);
    if (bar) bar.style.transform = "scaleX(" + p + ")";
    if (totop) totop.classList.toggle("show", h.scrollTop > 900);
    var y = window.scrollY + 140, active = -1;
    targets.forEach(function (t, k) { if (t && t.offsetTop <= y) active = k; });
    links.forEach(function (a, k) { a.classList.toggle("active", k === active); });
    ticking = false;
  }
  window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
  onScroll();
})();

// Contact form: send with fetch so the visitor stays on the page; without JS it posts normally.
document.querySelectorAll('form.cform').forEach(function (form) {
  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var btn = form.querySelector('button[type=submit]'), status = form.querySelector('.cstatus');
    btn.disabled = true; status.className = 'cstatus'; status.textContent = 'Sending…';
    fetch(form.action, { method: 'POST', body: new FormData(form), headers: { Accept: 'application/json' } })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function () {
        form.classList.add('sent'); status.className = 'cstatus ok';
        status.textContent = "Thanks, your message is on its way. I'll get back to you by email.";
      })
      .catch(function () {
        btn.disabled = false; status.className = 'cstatus err';
        status.textContent = "Sorry, that didn't send. Please try again, or message me on LinkedIn.";
      });
  });
});
