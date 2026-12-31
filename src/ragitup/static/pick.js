// Search in long lists: a list on the page with data-filter, and the models of a select field.
const LONG = 15;

function narrow(list, text) {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  for (const section of list.children) {
    const items = [...section.querySelectorAll("li")];
    for (const item of items) item.hidden = !words.every((word) => item.textContent.toLowerCase().includes(word));
    section.hidden = items.every((item) => item.hidden);
  }
  list.nextElementSibling.hidden = [...list.children].some((section) => !section.hidden);
}

document.addEventListener("input", (event) => {
  if (event.target.dataset.filter) narrow(document.getElementById(event.target.dataset.filter), event.target.value);
});

function choose(select, name) {
  const dialog = document.createElement("dialog");
  dialog.className = "popup";
  dialog.setAttribute("aria-label", name);
  dialog.innerHTML = '<div class="popup-top"><input type="search" aria-label="Search models" placeholder="Search models" data-filter="models-found"><button type="button" class="quiet small">Close</button></div><div id="models-found" class="popup-body found"></div><p hidden>No model has this name. Try a part of it.</p>';
  const list = dialog.querySelector(".found");
  for (const group of select.querySelectorAll("optgroup")) {
    const section = document.createElement("section");
    const heading = document.createElement("h2");
    const items = document.createElement("ul");
    heading.textContent = group.label;
    items.append(...[...group.children].map((option) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = option.textContent;
      button.value = option.value;
      if (option.selected) button.setAttribute("aria-current", "true");
      item.append(button);
      return item;
    }));
    section.append(heading, items);
    list.append(section);
  }
  dialog.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.closest(".found")) {
      select.value = button.value;
      for (const type of ["input", "change"]) select.dispatchEvent(new Event(type, { bubbles: true }));
    }
    dialog.close();
  });
  // Enter chooses the first model that was found.
  dialog.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.target.type !== "search" || event.isComposing) return;
    event.preventDefault();
    if (event.target.value.trim()) list.querySelector("section:not([hidden]) li:not([hidden]) button")?.click();
  });
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  list.querySelector("[aria-current]")?.scrollIntoView({ block: "center" });
}

function addSearch(root) {
  for (const select of root.querySelectorAll("select[data-models]")) {
    if (select.options.length <= LONG || select.parentElement.matches(".find")) continue;
    const name = select.labels[0].firstChild.textContent.trim();
    const row = document.createElement("span");
    const button = document.createElement("button");
    row.className = "find";
    button.type = "button";
    button.className = "quiet";
    button.textContent = "Search";
    button.setAttribute("aria-label", `Search: ${name}`);
    button.addEventListener("click", () => choose(select, name));
    select.replaceWith(row);
    row.append(select, button);
  }
}

addSearch(document);
document.addEventListener("htmx:after:process", (event) => addSearch(event.target));
