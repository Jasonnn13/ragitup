// Shows the chosen look before it is saved, and copies the snippet.
const look = document.querySelector("#look");
const preview = document.querySelector("#preview");
let wait;

function update() {
  const chosen = new FormData(look);
  chosen.delete("allowed_sites");
  chosen.delete("hourly_limit");
  preview.src = `${preview.dataset.url}?${new URLSearchParams(chosen)}`;
}

look.addEventListener("input", () => {
  clearTimeout(wait);
  wait = setTimeout(update, 300);
});
update();

document.querySelector("[data-copy]")?.addEventListener("click", async (event) => {
  const text = document.querySelector(event.target.dataset.copy);
  const status = event.target.nextElementSibling;
  text.select();
  try {
    await navigator.clipboard.writeText(text.value);
    status.textContent = "Copied.";
  } catch {
    // Browsers allow copying only on https and localhost.
    status.textContent = "Selected. Press Ctrl+C or ⌘C to copy.";
  }
});
