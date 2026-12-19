/* /admin_ui/assets/theme.js — day/night switch (sun and moon). Loaded in <head> so the saved theme applies before the page paints.
   The choice is remembered in this browser; with no choice saved, the device setting is followed. */
(function () {
  var KEY = "mm-theme", root = document.documentElement;
  function saved() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }
  function system() { try { return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; } catch (e) { return "light"; } }
  function label(theme) { return theme === "dark" ? "Switch to day mode" : "Switch to night mode"; }
  function apply(theme) {
    root.dataset.theme = theme;
    document.querySelectorAll("[data-theme-toggle]").forEach(function (b) {
      b.setAttribute("aria-label", label(theme)); b.title = label(theme); b.setAttribute("aria-pressed", String(theme === "dark"));
    });
    try { document.dispatchEvent(new CustomEvent("themechange", { detail: theme })); } catch (e) {}
  }
  // The public site and the admin site are different addresses, so each remembers its own choice. Links between
  // them carry the current theme (?theme=dark) so switching sites keeps it.
  try {
    var asked = new URLSearchParams(location.search).get("theme");
    if (asked === "dark" || asked === "light") localStorage.setItem(KEY, asked);
  } catch (e) {}
  apply(saved() || system());
  document.addEventListener("click", function (event) {
    var link = event.target.closest && event.target.closest("a[data-keep-theme]");
    if (!link) return;
    try { var url = new URL(link.href, location.href); url.searchParams.set("theme", root.dataset.theme); link.href = url.toString(); } catch (e) {}
  }, true);
  try { matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () { if (!saved()) apply(system()); }); } catch (e) {}
  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-theme-toggle]");
    if (!button) return;
    var next = root.dataset.theme === "dark" ? "light" : "dark";
    try { localStorage.setItem(KEY, next); } catch (e) {}
    apply(next);
  });
  document.addEventListener("DOMContentLoaded", function () { apply(root.dataset.theme); });
})();
