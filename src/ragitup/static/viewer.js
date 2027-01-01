// Shows a file beside its passages, and marks the passage that was clicked in it.
const MARGIN = 800; // Pages this close to the visible part are drawn too. In pixels.
const SHORTEST = 12; // Fewer letters in common can be found anywhere.

const file = document.getElementById("file");
const pane = file.closest(".pane");
const note = document.getElementById("file-note");
const marks = globalThis.Highlight ? new Highlight() : null;
if (marks) CSS.highlights.set("passage", marks);

// Readers of files disagree about spaces, ligatures and the signs of headings, so these are ignored.
function squashed(text) {
  return text.normalize("NFKC").toLowerCase().replace(/[\s\u00ad\u200b#]/gu, "");
}

function sameLength(text, at, passage, from) {
  let length = 0;
  while (from + length < passage.length && text[at + length] === passage[from + length]) length += 1;
  return length;
}

// Return where a passage is in a squashed text, as a list of starts and ends.
function places(text, passage) {
  const whole = squashed(passage);
  const start = whole ? text.indexOf(whole) : -1;
  if (start >= 0) return [[start, start + whole.length]];
  // Lines can be in another order, and a passage can go on over the next page.
  const found = [];
  let begin = 0; // Where the word begins in the squashed passage.
  let done = 0;
  for (const word of passage.split(/\s+/u)) {
    const from = begin;
    begin += squashed(word).length;
    const key = whole.slice(from, from + SHORTEST);
    if (from < done || key.length < SHORTEST) continue;
    let [best, longest] = [-1, 0];
    for (let at = text.indexOf(key); at >= 0; at = text.indexOf(key, at + 1)) {
      const length = sameLength(text, at, whole, from);
      const taken = found.some(([first, last]) => at < last && first < at + length);
      if (length > longest && !taken) [best, longest] = [at, length];
    }
    if (longest) found.push([best, best + longest]);
    done = Math.max(done, from + longest);
  }
  // Much shorter ones are common words in other places.
  const most = Math.max(...found.map(([first, last]) => last - first));
  return found.filter(([first, last]) => last - first > most / 4);
}

function size(found) {
  return found.reduce((sum, [start, end]) => sum + end - start, 0);
}

// Mark the passage inside an element. Return the first marked range.
function mark(root, passage) {
  for (const range of marks ?? []) if (root.contains(range.startContainer)) marks.delete(range);
  let text = "";
  const origin = []; // The text node and the place in it, for each letter of the squashed text.
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    let at = 0;
    for (const letter of node.data) {
      const part = squashed(letter);
      text += part;
      for (let n = 0; n < part.length; n += 1) origin.push([node, at, at + letter.length]);
      at += letter.length;
    }
  }
  const ranges = places(text, passage).map(([start, end]) => {
    const range = new Range();
    range.setStart(origin[start][0], origin[start][1]);
    range.setEnd(origin[end - 1][0], origin[end - 1][2]);
    marks?.add(range);
    return range;
  });
  return ranges.sort((a, b) => a.compareBoundaryPoints(Range.START_TO_START, b))[0];
}

// Scroll only the file, never the page around it.
function reveal(target) {
  const top = target.getBoundingClientRect().top - pane.getBoundingClientRect().top;
  pane.scrollTo({ top: pane.scrollTop + top - pane.clientHeight / 4 });
}

// Each viewer returns a function that shows a passage, and tells whether it was found.
async function openText() {
  const response = await fetch(file.dataset.view);
  if (response.redirected) location.reload(); // The sign-in has ended.
  if (!response.ok) throw new Error(response.status);
  file.innerHTML = await response.text();
  return (passage) => {
    const first = mark(file, passage);
    if (first) reveal(first);
    return Boolean(first);
  };
}

async function openPdf() {
  const pdfjs = await import("/static/pdfjs/pdf.min.mjs");
  pdfjs.GlobalWorkerOptions.workerSrc = "/static/pdfjs/pdf.worker.min.mjs";
  const pdf = await pdfjs.getDocument({
    url: file.dataset.pdf,
    disableRange: true, // The app fetches the whole file from the storage for each request.
    useWasm: false, // The security rules of the app do not allow it. Scripts do the same, slower.
    wasmUrl: "/static/pdfjs/",
    standardFontDataUrl: "/static/pdfjs/",
  }).promise;
  const first = (await pdf.getPage(1)).getViewport({ scale: 1 });
  const sheets = Array.from({ length: pdf.numPages }, (_, n) => {
    const sheet = document.createElement("div");
    sheet.className = "sheet";
    sheet.dataset.page = `Page ${n + 1} of ${pdf.numPages}`;
    sheet.style.aspectRatio = first.width / first.height;
    return sheet;
  });
  file.replaceChildren(...sheets);

  const drawn = new Map(); // The pages that are drawn, or are being drawn.
  let wanted = ""; // The passage that is marked.
  let on = new Set(); // The pages that it is on.
  let asked; // The passage that was clicked last.

  async function draw(sheet) {
    const page = await pdf.getPage(sheets.indexOf(sheet) + 1);
    const plain = page.getViewport({ scale: 1 });
    sheet.style.aspectRatio = plain.width / plain.height;
    const viewport = page.getViewport({ scale: sheet.clientWidth / plain.width });
    const sharp = Math.min(devicePixelRatio || 1, 2);
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(viewport.width * sharp);
    canvas.height = Math.floor(viewport.height * sharp);
    const text = document.createElement("div");
    text.className = "textLayer";
    text.style.setProperty("--total-scale-factor", viewport.scale * viewport.userUnit);
    sheet.replaceChildren(canvas, text);
    await Promise.all([
      page.render({ canvas, viewport, transform: [sharp, 0, 0, sharp, 0, 0] }).promise,
      new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: text, viewport }).render(),
    ]);
    if (on.has(sheet)) mark(text, wanted);
    return text;
  }

  function drawOnce(sheet) {
    if (!drawn.has(sheet)) drawn.set(sheet, draw(sheet));
    return drawn.get(sheet);
  }

  const observer = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting) drawOnce(target).catch(() => target.replaceChildren("This page cannot be shown."));
      else if (drawn.delete(target)) target.replaceChildren(); // Long files would fill the memory.
    }
  }, { root: pane, rootMargin: `${MARGIN}px 0px` });
  for (const sheet of sheets) observer.observe(sheet);

  let width = file.clientWidth;
  let timer;
  new ResizeObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (file.clientWidth === width) return;
      width = file.clientWidth;
      drawn.clear();
      for (const sheet of sheets) {
        sheet.replaceChildren();
        observer.unobserve(sheet);
        observer.observe(sheet);
      }
    }, 200);
  }).observe(file);

  let texts; // The squashed text of each page.
  async function textOf(number) {
    const { items } = await (await pdf.getPage(number)).getTextContent();
    return squashed(items.map((item) => item.str ?? "").join(""));
  }

  return async (passage) => {
    on.clear();
    asked = passage;
    texts ??= Promise.all(sheets.map((_, n) => textOf(n + 1)));
    const sizes = (await texts).map((text) => size(places(text, passage)));
    if (asked !== passage) return true; // Another one was clicked meanwhile.
    const most = Math.max(...sizes);
    // A few words in common are no proof.
    if (most < Math.min(squashed(passage).length, 60) / 2) return false;
    let page = sizes.indexOf(most);
    let end = page + 1;
    // Only a passage that is not complete on this page goes on beside it.
    const least = most < squashed(passage).length * 0.95 ? most / 4 : Infinity;
    while (sizes[page - 1] > least) page -= 1;
    while (sizes[end] > least) end += 1;
    wanted = passage;
    on = new Set(sheets.slice(page, end));
    for (const [sheet, text] of drawn) if (on.has(sheet)) text.then((layer) => mark(layer, passage), () => {});
    reveal(sheets[page]);
    const text = await drawOnce(sheets[page]);
    const first = asked === passage && mark(text, passage);
    if (first) reveal(first);
    return true;
  };
}

function openPicture() {
  const picture = file.querySelector("img");
  return new Promise((resolve, reject) => {
    const check = () => (picture.naturalWidth ? resolve(null) : reject(new Error("No picture")));
    if (picture.complete) check();
    else for (const type of ["load", "error"]) picture.addEventListener(type, check);
  });
}

note.textContent = "Opening the file…";
const opening = file.dataset.pdf ? openPdf() : file.dataset.view ? openText() : openPicture();
opening.then(
  () => { note.textContent = ""; },
  () => {
    file.replaceChildren();
    note.textContent = "This file cannot be shown here. Download it to see it.";
  },
);

async function show(entry) {
  const find = await opening.catch(() => null);
  if (!find) return;
  for (const other of document.querySelectorAll("li.shown")) other.classList.remove("shown");
  entry.classList.add("shown");
  marks?.clear();
  note.textContent = "Looking for the passage…";
  const found = await find(entry.querySelector(".passage").textContent);
  if (!entry.classList.contains("shown")) return; // Another one was clicked meanwhile.
  note.textContent = found ? "" : "This passage is not in the file word for word. It may come from a scan or a picture, or someone changed it.";
  // On a phone, the file is above the passages.
  if (pane.getBoundingClientRect().bottom < 0 || !found) pane.scrollIntoView({ block: "nearest" });
}

for (const button of document.querySelectorAll("[data-show]")) {
  const entry = button.closest("li");
  button.hidden = false;
  button.addEventListener("click", () => show(entry));
  entry.querySelector(".passage").addEventListener("click", () => {
    if (getSelection().isCollapsed) show(entry); // Else someone is copying a part of it.
  });
}

// A link to one passage, or the way back after changing it.
const linked = /^#passage-\d+$/.test(location.hash) ? document.querySelector(location.hash) : null;
if (linked?.querySelector("[data-show]")) show(linked);
