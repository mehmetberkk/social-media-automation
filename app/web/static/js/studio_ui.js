(function () {
  "use strict";

  const THEME_KEY = "studio-theme";
  const root = document.documentElement;

  function applyTheme(theme) {
    const next = theme === "light" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    try {
      window.localStorage.setItem(THEME_KEY, next);
    } catch (_err) {
      /* localStorage erişimi kısıtlı ortamlarda sessizce geç */
    }
    const buttons = document.querySelectorAll("[data-theme-toggle]");
    buttons.forEach((btn) => {
      const isLight = next === "light";
      btn.setAttribute("aria-pressed", String(isLight));
      btn.setAttribute(
        "title",
        isLight ? "Koyu temaya geç" : "Açık temaya geç"
      );
      const sun = btn.querySelector("[data-icon-sun]");
      const moon = btn.querySelector("[data-icon-moon]");
      if (sun && moon) {
        sun.style.display = isLight ? "none" : "block";
        moon.style.display = isLight ? "block" : "none";
      }
    });
  }

  function initThemeToggle() {
    const current = root.getAttribute("data-theme") || "dark";
    applyTheme(current);
    document.addEventListener("click", (event) => {
      const toggle = event.target.closest("[data-theme-toggle]");
      if (!toggle) {
        return;
      }
      const active = root.getAttribute("data-theme") === "light" ? "light" : "dark";
      applyTheme(active === "light" ? "dark" : "light");
    });
  }

  function initSidebarDrawer() {
    document.addEventListener("click", (event) => {
      const toggle = event.target.closest("[data-sidebar-toggle]");
      if (toggle) {
        document.body.classList.toggle("sidebar-open");
        return;
      }
      if (event.target.closest("[data-sidebar-backdrop]")) {
        document.body.classList.remove("sidebar-open");
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        document.body.classList.remove("sidebar-open");
      }
    });
  }

  function initConceptCards() {
    document.addEventListener("change", (event) => {
      const radio = event.target.closest("input[type='radio'][data-concept-radio]");
      if (!radio) {
        return;
      }
      document.querySelectorAll(".concept-card").forEach((card) => {
        card.classList.remove("is-selected");
      });
      const parent = radio.closest(".concept-card");
      if (parent) {
        parent.classList.add("is-selected");
      }
      const hiddenSelect = document.getElementById("concept-select");
      if (hiddenSelect && hiddenSelect.value !== radio.value) {
        hiddenSelect.value = radio.value;
        hiddenSelect.dispatchEvent(new Event("change", { bubbles: true }));
      }
    });

    document.addEventListener("change", (event) => {
      const select = event.target.closest("#concept-select");
      if (!select) {
        return;
      }
      document.querySelectorAll(".concept-card").forEach((card) => {
        const radio = card.querySelector("input[type='radio'][data-concept-radio]");
        const matched = Boolean(radio && radio.value === select.value);
        card.classList.toggle("is-selected", matched);
        if (radio) {
          radio.checked = matched;
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    initThemeToggle();
    initSidebarDrawer();
    initConceptCards();
  });
})();
