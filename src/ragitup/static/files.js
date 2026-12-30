// Ticks all files on the page at once. The list can be replaced at any time, so it is read anew.
const all = document.querySelector("#choose-all");
if (all) {
  const files = () => [...document.querySelectorAll("#files [name=file]")];
  all.hidden = false;
  all.addEventListener("change", (event) => {
    for (const file of files()) file.checked = event.target.checked;
  });
  document.addEventListener("change", (event) => {
    if (event.target.name === "file") all.firstElementChild.checked = files().every((file) => file.checked);
  });
}
