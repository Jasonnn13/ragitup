// Browsers do not send what follows "#", so the link never gets into the log of a server.
const link = new URLSearchParams(location.hash.slice(1));
const incomplete = document.querySelector("#incomplete");

if (incomplete && link.get("token")) {
  const form = document.querySelector("form");
  form.elements.token.value = link.get("token");
  form.elements.username.value = link.get("name");
  form.hidden = false;
  incomplete.hidden = true;
  form.elements.password.focus();
}
