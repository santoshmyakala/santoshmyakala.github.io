// Project filter and the light/dark toggle. The page works without JavaScript; this only adds these two.
(function () {
  var root = document.documentElement;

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

  var chips = document.querySelectorAll(".chip");
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      chips.forEach(function (c) { c.classList.toggle("on", c === chip); });
      var f = chip.dataset.filter;
      document.querySelectorAll(".card").forEach(function (card) {
        card.hidden = f !== "all" && card.dataset.cat !== f;
      });
    });
  });
})();
