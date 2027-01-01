// Asks several models the same question and shows their answers side by side.
// The server sends one JSON object per line: {model, text}, then {model, html} for each model, or {error}.
// chat.js, which the page loads first, has readLines, chat, problem, the links to sources, and what
// keeps a question until the next sign-in.
const comparison = document.querySelector("#compare");

async function askAll(article, models) {
  const columns = [...article.querySelectorAll(".compared")];
  const started = new Set();
  const response = await fetch(comparison.action, { method: "POST", body: new FormData(comparison) });
  if (response.redirected) {
    signInAgain(comparison, comparison.question.value);
    return;
  }
  if (!response.ok) throw new Error("The question could not be sent. Reload the page and try again.");
  let waiting = models.length;
  for await (const line of readLines(response)) {
    if (line.error) throw new Error(line.error);
    if (line.text) {
      const answer = columns[line.model].querySelector(".passage");
      if (!started.has(line.model)) answer.textContent = "";
      answer.classList.remove("soft");
      started.add(line.model);
      answer.textContent += line.text;
    }
    if (line.html) {
      columns[line.model].outerHTML = line.html;
      waiting -= 1;
    }
  }
  if (waiting) throw new Error("The answers were cut off. Try again.");
}

restoreQuestion(comparison);

comparison?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = comparison.querySelector(".ask button"); // Long lists of models have buttons too.
  const question = comparison.question.value;
  if (!question.trim() || button.disabled) return;
  const models = [...comparison.elements.model].filter((select) => select.value);
  const article = document.querySelector("#waiting").content.firstElementChild.cloneNode(true);
  article.querySelector(".question").textContent = question;
  for (const select of models) {
    const column = document.querySelector("#waiting-model").content.firstElementChild.cloneNode(true);
    column.querySelector("h3").textContent = select.selectedOptions[0].textContent;
    article.querySelector(".answers").append(column);
  }
  chat.prepend(article);
  button.disabled = true;
  problem.hidden = true;
  chat.setAttribute("aria-busy", "true");
  try {
    await askAll(article, models);
    comparison.question.value = "";
  } catch (error) {
    article.remove();
    problem.textContent = error instanceof TypeError ? "The connection to RagItUp was lost. Try again." : error.message;
    problem.hidden = false;
  } finally {
    button.disabled = false;
    chat.removeAttribute("aria-busy");
    comparison.question.focus({ preventScroll: true });
  }
});

async function use(button) {
  problem.hidden = true;
  try {
    const body = new URLSearchParams({ model: button.value });
    const response = await fetch(comparison.dataset.use, { method: "POST", body });
    if (response.status === 400) throw new Error(await response.text());
    if (!response.ok || response.redirected) throw new Error("The model could not be saved. Reload the page and try again.");
    for (const other of chat.querySelectorAll(".compared button")) {
      other.disabled = other.value === button.value;
      other.textContent = other.disabled ? "Used by this assistant" : "Use this model";
    }
  } catch (error) {
    problem.textContent = error instanceof TypeError ? "The connection to RagItUp was lost. Try again." : error.message;
    problem.hidden = false;
  }
}

chat?.addEventListener("click", (event) => {
  const button = event.target.closest(".compared button");
  if (button) use(button);
});
