// Opens the settings pages behind links with data-popup in a pop-up. Without this script, the links
// open the same pages as usual.
const HOME = "/models";
const popup = document.createElement("dialog");
popup.className = "popup";
popup.setAttribute("aria-labelledby", "popup-title");
popup.innerHTML = '<div class="popup-top"><h2 id="popup-title"></h2><button type="button" class="quiet small">Close</button></div><div class="popup-body"></div>';
document.body.append(popup);
const [title, body] = [popup.querySelector("h2"), popup.querySelector(".popup-body")];
let changed = false; // Whether the page behind the pop-up is out of date.

async function show(response) {
  const { pathname } = new URL(response.url);
  if (!pathname.startsWith(`${HOME}/`)) {
    location.assign(response.url); // Finished, or the sign-in has expired.
    return;
  }
  const page = new DOMParser().parseFromString(await response.text(), "text/html");
  const content = page.querySelector(".page");
  if (!content) throw new Error();
  title.textContent = page.querySelector("h1").textContent;
  const back = page.querySelectorAll(".above:has([data-popup])");
  body.replaceChildren(...back, ...content.children);
  if (!popup.open) popup.showModal();
  popup.scrollTop = 0;
  body.querySelector("input:not([type=hidden])")?.focus();
}

document.addEventListener("click", async (event) => {
  const link = event.target.closest("a[data-popup]");
  if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
  event.preventDefault();
  try {
    await show(await fetch(link.href));
  } catch {
    location.assign(link.href);
  }
});

popup.addEventListener("submit", async (event) => {
  event.preventDefault();
  const { target: form, submitter: button } = event;
  if (form.hasAttribute("aria-busy")) return;
  // Not form.action, because a field can have that name.
  const address = button?.getAttribute("formaction") ?? form.getAttribute("action");
  const sent = new URLSearchParams(new FormData(form, button));
  for (const part of [form, button]) part?.setAttribute("aria-busy", "true");
  body.querySelector(":scope > .lost")?.remove();
  try {
    const response = await fetch(address, { method: "POST", body: sent });
    changed ||= response.redirected;
    if (popup.open) await show(response);
    else if (changed) location.assign(HOME);
  } catch {
    const problem = document.createElement("p");
    problem.className = "message problem lost";
    problem.role = "alert";
    problem.textContent = "RagItUp did not answer. Check the connection and try again.";
    body.prepend(problem);
  } finally {
    for (const part of [form, button]) part?.removeAttribute("aria-busy");
  }
});

popup.querySelector("button").addEventListener("click", () => popup.close());
popup.addEventListener("close", () => {
  if (changed) location.assign(HOME);
});
