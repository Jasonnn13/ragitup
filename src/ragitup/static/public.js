// For the chat outside the dashboard: its color, and closing it inside a website.
const page = document.documentElement;
page.style.setProperty("--button", page.dataset.color);
page.style.setProperty("--on-button", page.dataset.textColor);

if (document.body.classList.contains("embedded")) {
  // The messages contain nothing private, so any website may receive them.
  const tell = (event) => parent.postMessage({ ragitup: event }, "*");
  document.querySelector("#close").addEventListener("click", () => tell("close"));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") tell("close");
  });
  window.addEventListener("focus", () => document.querySelector("#ask input[name=question]").focus());
  tell("ready");
}
