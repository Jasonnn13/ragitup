// Shows the chosen look before it is saved.
const look = document.querySelector("#look");
const preview = document.querySelector("#preview");
let wait;

function update() {
  // Such as a link that is only half written.
  if (!look.checkValidity()) return;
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
