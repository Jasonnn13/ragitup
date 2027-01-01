// Sends a question and shows the answer while it is written.
// The server sends one JSON object per line: {searching} or {text}, then {html, conversation} or {error}.
const chat = document.querySelector("#chat");
const form = document.querySelector("#ask");
const problem = document.querySelector("#chat-problem");
const button = form?.querySelector("button");
const files = form?.elements.files;
const attached = document.querySelector("#attached");
const inDashboard = location.pathname.startsWith("/assistants/");
let running; // Stops the answer that is being written, if there is one.

// The sign-in has ended. The same page opens again after the next one, with the question.
function signInAgain(form, question) {
  sessionStorage.setItem(`unsent ${form.action}`, question);
  location.reload();
}

// A published chat in another website may not be allowed to use the storage, and needs no sign-in.
function restoreQuestion(form) {
  const key = `unsent ${form?.action}`;
  const question = inDashboard && form && sessionStorage.getItem(key);
  if (!question) return;
  sessionStorage.removeItem(key);
  form.question.value = question;
}

async function* readLines(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    const lines = (rest + value).split("\n");
    rest = lines.pop();
    for (const line of lines) yield JSON.parse(line);
  }
}

async function ask(exchange, question) {
  const answer = exchange.querySelector(".answer p");
  const response = await fetch(form.action, { method: "POST", body: new FormData(form), signal: running.signal });
  if (response.redirected) {
    signInAgain(form, question);
    return;
  }
  if (!response.ok) throw new Error("The question could not be sent. Reload the page and try again.");
  let started = false;
  for await (const line of readLines(response)) {
    if (line.error) throw new Error(line.error);
    if (line.searching) answer.textContent = line.searching;
    if (line.text && !("whole" in form.dataset)) {
      if (!started) answer.textContent = "";
      answer.classList.remove("soft");
      started = true;
      answer.textContent += line.text;
    }
    if (line.html) {
      exchange.outerHTML = line.html;
      form.conversation.value = line.conversation;
      if (files) removeFiles();
      // In the dashboard, reloading the page keeps the conversation.
      if (inDashboard && !form.preview) {
        history.replaceState(null, "", `?conversation=${line.conversation}`);
      }
      return;
    }
  }
  throw new Error("The answer was cut off. Try again.");
}

function showFiles() {
  attached.hidden = !files.files.length;
  attached.firstElementChild.textContent = `Attached: ${[...files.files].map((file) => file.name).join(", ")}`;
}

function removeFiles() {
  files.value = "";
  showFiles();
}

// The server checks this again. Here it saves sending large files for nothing.
files?.addEventListener("change", () => {
  const { most, largest } = files.dataset;
  const large = [...files.files].find((file) => file.size > Number(largest));
  problem.hidden = !large && files.files.length <= Number(most);
  if (!problem.hidden) {
    problem.textContent = large ? `${large.name}: the file is larger than ${largest / 1024 ** 2} MB.` : `Attach at most ${most} files to a question.`;
    files.value = "";
  }
  showFiles();
  form.question.focus();
});
attached?.querySelector("button").addEventListener("click", () => {
  removeFiles();
  form.question.focus();
});

form?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = form.question.value;
  if (!question.trim() || running) return;
  const exchange = document.querySelector("#waiting").content.firstElementChild.cloneNode(true);
  exchange.querySelector(".question").textContent = question;
  chat.append(exchange);
  exchange.scrollIntoView({ block: "nearest" });
  const { signal } = (running = new AbortController());
  button.textContent = "Stop";
  button.type = "button"; // So that Enter in the next question does not stop this answer.
  problem.hidden = true;
  chat.setAttribute("aria-busy", "true");
  try {
    const sent = ask(exchange, question);
    form.question.value = "";
    await sent;
  } catch (error) {
    exchange.remove();
    if (signal.aborted) {
      form.question.value ||= question;
      return;
    }
    form.question.value = question;
    problem.textContent = error instanceof TypeError ? "The connection to RagItUp was lost. Try again." : error.message;
    problem.hidden = false;
  } finally {
    running = undefined;
    button.textContent = "Ask";
    button.type = "submit";
    chat.removeAttribute("aria-busy");
    form.scrollIntoView({ block: "nearest" });
    form.question.focus({ preventScroll: true });
  }
});

button?.addEventListener("click", (event) => {
  if (!running) return;
  event.preventDefault(); // The button can be "Ask" again before the click is over.
  running.abort();
});

// A second click on the same thumb takes the rating back.
async function rate(button) {
  const group = button.closest(".rating");
  const rating = button.ariaPressed === "true" ? "0" : button.value;
  const body = new URLSearchParams({ message: group.dataset.message, conversation: form.conversation.value, rating });
  problem.hidden = true;
  try {
    const response = await fetch(`${form.action}/rating`, { method: "POST", body });
    if (!response.ok || response.redirected) throw new Error();
    for (const other of group.children) other.ariaPressed = String(other.value === rating);
  } catch {
    problem.textContent = "The rating could not be saved. Reload the page and try again.";
    problem.hidden = false;
  }
}

// Pointing at a number lights up its source.
for (const [type, lit] of [["mouseover", true], ["mouseout", false], ["focusin", true], ["focusout", false]]) {
  chat.addEventListener(type, (event) => {
    const link = event.target.closest(".cite");
    if (link) document.querySelector(link.hash).classList.toggle("lit", lit);
  });
}

restoreQuestion(form);

// The overview sends its question here.
const sent = inDashboard && sessionStorage.getItem("question");
if (form && sent) {
  sessionStorage.removeItem("question");
  form.question.value = sent;
  form.requestSubmit();
}

chat.addEventListener("click", (event) => {
  const link = event.target.closest(".cite");
  if (link) document.querySelector(link.hash).open = true;
  const thumb = event.target.closest(".rating button");
  if (thumb) rate(thumb);
});
