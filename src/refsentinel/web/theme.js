"use strict";
// Loaded in <head> so the saved theme applies before first paint (inline scripts are blocked by the CSP).
(() => {
  const root = document.documentElement;
  root.classList.add("js");  // lets the CSS hide scroll-reveal content only when the script can show it
  let saved = null;
  try { saved = localStorage.getItem("theme"); } catch { /* storage blocked */ }
  root.dataset.theme = saved === "dark" ? "dark" : "light";

  document.addEventListener("DOMContentLoaded", () => {
    const btn = document.getElementById("theme-toggle");
    if (!btn) return;
    const sync = () => {
      const dark = root.dataset.theme === "dark";
      btn.setAttribute("aria-pressed", String(dark));
      btn.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
    };
    sync();
    btn.addEventListener("click", () => {
      root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
      try { localStorage.setItem("theme", root.dataset.theme); } catch { /* storage blocked */ }
      sync();
    });
  });
})();
