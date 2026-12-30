// For the chat outside the dashboard: its colors, and closing it inside a website.
const page = document.documentElement;
const colors = {
  color: "--button", textColor: "--on-button", background: "--page", ink: "--ink",
  header: "--band", onHeader: "--on-band", footer: "--foot", onFooter: "--on-foot",
};
for (const [name, property] of Object.entries(colors)) {
  if (page.dataset[name]) page.style.setProperty(property, page.dataset[name]);
}

// After the # so that the name does not end up in the logs of the server.
document.querySelector("#ask input[name=user]").value = new URLSearchParams(location.hash.slice(1)).get("user") ?? "";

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
