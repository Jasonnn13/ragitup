// What every page of the dashboard needs: buttons that show that they work, and a warning before
// changed settings are lost.
let unsaved;

document.addEventListener("input", (event) => {
  const form = event.target.closest("form[data-guard]");
  if (form) unsaved = form;
});

document.addEventListener("submit", (event) => {
  const form = event.target;
  // A script that sends the form itself also shows its progress.
  if (event.defaultPrevented || form.method !== "post" || "download" in form.dataset) return;
  if (form.hasAttribute("aria-busy")) {
    event.preventDefault();
    return;
  }
  if (form === unsaved) unsaved = undefined;
  form.setAttribute("aria-busy", "true");
  event.submitter?.setAttribute("aria-busy", "true");
});

window.addEventListener("beforeunload", (event) => {
  if (unsaved) event.preventDefault();
});

// The browser can show the page again as it was left.
window.addEventListener("pageshow", () => {
  for (const busy of document.querySelectorAll("form[aria-busy], button[aria-busy]")) busy.removeAttribute("aria-busy");
});
