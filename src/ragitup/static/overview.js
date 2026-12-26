// Opens the test chat of the chosen assistant, which asks the question there.
// The question is not part of the address, because addresses end up in the access log.
document.querySelector("#ask-any").addEventListener("submit", (event) => {
  event.preventDefault();
  const { assistant, question } = event.target;
  if (!question.value.trim()) return;
  sessionStorage.setItem("question", question.value);
  location.href = `/assistants/${assistant.value}`;
});
