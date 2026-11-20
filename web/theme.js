/* Color theme: System (follows the computer's light or dark setting, live), Light or Dark.
   Loaded in <head> before the page is drawn, so there is no flash of the wrong theme.
   Sets the Momentum theme class on <html> (mds-theme-stable-lightWebex / darkWebex),
   plus data-theme (light|dark) and data-theme-pref (system|light|dark).
   The choice is remembered in localStorage when the browser allows it. */
(function () {
  var KEY = "webex-snap-theme", root = document.documentElement, pref = "system";
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var CLASS = { light: "mds-theme-stable-lightWebex", dark: "mds-theme-stable-darkWebex" };
  try { var v = localStorage.getItem(KEY); if (v === "light" || v === "dark") pref = v; } catch (e) {}

  function resolved() { return pref === "system" ? (mq && mq.matches ? "dark" : "light") : pref; }
  function apply() {
    var t = resolved();
    root.classList.remove(CLASS.light, CLASS.dark);
    root.classList.add(CLASS[t]);
    root.setAttribute("data-theme", t);
    root.setAttribute("data-theme-pref", pref);
    root.style.colorScheme = t;
    sync();
  }
  function sync() {
    var bs = document.querySelectorAll("#themeSeg [data-theme-opt]");
    for (var i = 0; i < bs.length; i++) {
      var on = bs[i].getAttribute("data-theme-opt") === pref;
      bs[i].setAttribute("aria-checked", on ? "true" : "false");
      bs[i].tabIndex = on ? 0 : -1;
    }
  }
  function set(p) {
    pref = p;
    try { if (p === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, p); } catch (e) {}
    apply();
  }
  window.webexSnapTheme = { get: function () { return pref; }, resolved: resolved, set: set };
  apply();
  if (mq) {
    var onChange = function () { if (pref === "system") apply(); };
    if (mq.addEventListener) mq.addEventListener("change", onChange); else if (mq.addListener) mq.addListener(onChange);
  }
  function bind() {
    var seg = document.getElementById("themeSeg"); if (!seg) return;
    var opts = ["system", "light", "dark"];
    seg.addEventListener("click", function (e) { var b = e.target.closest("[data-theme-opt]"); if (b) set(b.getAttribute("data-theme-opt")); });
    seg.addEventListener("keydown", function (e) {
      var d = (e.key === "ArrowRight" || e.key === "ArrowDown") ? 1 : (e.key === "ArrowLeft" || e.key === "ArrowUp") ? -1 : 0;
      if (!d) return;
      e.preventDefault();
      var n = opts[(opts.indexOf(pref) + d + opts.length) % opts.length];
      set(n);
      var b = seg.querySelector('[data-theme-opt="' + n + '"]'); if (b) b.focus();
    });
    sync();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", bind); else bind();
})();
