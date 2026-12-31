// Uploads files as soon as they are chosen or dropped. The button is for browsers without scripts.
const upload = document.querySelector("#add-files");
if (upload) {
  const { files } = upload.elements;
  const status = upload.querySelector("[role=status]");
  upload.querySelector("button").hidden = true;
  files.classList.add("at-once");
  files.addEventListener("change", () => {
    if (!files.files.length) return;
    const size = [...files.files].reduce((sum, file) => sum + file.size, 0);
    const tooLarge = size > Number(upload.dataset.most) * 1024 ** 2;
    status.className = tooLarge ? "message problem" : "message";
    status.textContent = tooLarge
      ? `These files are too large together. Add up to ${upload.dataset.most} MB at once.`
      : `Uploading ${files.files.length === 1 ? files.files[0].name : `${files.files.length} files`}. Keep this page open.`;
    status.hidden = false;
    if (tooLarge) files.value = "";
    else upload.requestSubmit();
  });
  // The browser can show the page again as it was left.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    files.value = "";
    status.hidden = true;
  });
}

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
