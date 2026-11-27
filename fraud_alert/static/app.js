document.addEventListener("click", (event) => {
  const toggle = event.target.closest("[data-password-toggle]");
  if (toggle) {
    const input = document.getElementById(toggle.dataset.passwordToggle);
    if (!input) {
      return;
    }

    const shouldShow = input.type === "password";
    input.type = shouldShow ? "text" : "password";
    toggle.textContent = shouldShow ? "Hide" : "Show";
    toggle.setAttribute("aria-pressed", String(shouldShow));
    return;
  }

  const sidebarToggle = event.target.closest("[data-sidebar-toggle]");
  if (sidebarToggle) {
    const isOpen = document.body.classList.toggle("sidebar-open");
    sidebarToggle.setAttribute("aria-expanded", String(isOpen));
    document.querySelectorAll("[data-sidebar-close]").forEach((item) => {
      item.hidden = !isOpen;
    });
    return;
  }

  if (event.target.closest("[data-sidebar-close]")) {
    document.body.classList.remove("sidebar-open");
    document.querySelectorAll("[data-sidebar-toggle]").forEach((item) => {
      item.setAttribute("aria-expanded", "false");
    });
    document.querySelectorAll("[data-sidebar-close]").forEach((item) => {
      item.hidden = true;
    });
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") {
    return;
  }
  document.body.classList.remove("sidebar-open");
  document.querySelectorAll("[data-sidebar-toggle]").forEach((item) => {
    item.setAttribute("aria-expanded", "false");
  });
  document.querySelectorAll("[data-sidebar-close]").forEach((item) => {
    item.hidden = true;
  });
});
