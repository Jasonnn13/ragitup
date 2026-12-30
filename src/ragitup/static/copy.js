// Copies the text that a button names.
const copy = async (event) => {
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
};
for (const button of document.querySelectorAll("[data-copy]")) button.addEventListener("click", copy);
