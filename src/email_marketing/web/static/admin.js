// Shared by all pages of the administration.
"use strict";

const words = JSON.parse(document.getElementById("words").textContent);
const data = JSON.parse((document.getElementById("data") || { textContent: "{}" }).textContent);

/** The text in the language of the user. */
function _(text, values) {
  text = words[text] || text;
  for (const [name, value] of Object.entries(values || {})) text = text.replace(`{${name}}`, value);
  return text;
}

/** Creates an element. Texts are always inserted as text, never as HTML. */
function make(name, values, ...children) {
  const element = document.createElement(name);
  for (const [key, value] of Object.entries(values || {})) {
    if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
    else if (key === "class") element.className = value;
    else if (key in element && key !== "list" && key !== "form") element[key] = value;
    else element.setAttribute(key, value);
  }
  element.append(...children.filter((child) => child !== null && child !== undefined));
  return element;
}

function choice(options, value, change, label) {
  const field = make("select", { onchange: () => change(field.value) });
  for (const [key, text] of options) field.append(make("option", { value: key }, text));
  if (value !== undefined && value !== null && ![...field.options].some((o) => o.value === String(value))) {
    field.append(make("option", { value }, String(value)));
  }
  field.value = value === undefined || value === null ? options[0][0] : value;
  if (label) field.setAttribute("aria-label", label);
  return field;
}

async function send(method, url, content) {
  const form = content instanceof FormData;
  const headers = { "X-CSRF-Token": document.querySelector("meta[name=csrf]").content };
  if (!form) headers["Content-Type"] = "application/json";
  try {
    const response = await fetch(url, { method, headers, body: form ? content : JSON.stringify(content) });
    if (response.headers.get("Content-Type")?.startsWith("application/json")) return await response.json();
    return { problem: response.status === 401 ? _("Please log in again") : response.status === 413 ? _("The file is too large") : _("That did not work") };
  } catch (error) {
    return { problem: _("No connection to the server.") };
  }
}

function status(text, bad) {
  const place = document.getElementById("status");
  if (!place) return;
  place.textContent = text;
  place.classList.toggle("bad", Boolean(bad));
}

let changed = false;
function touch() {
  changed = true;
  status(_("Not saved yet."));
}

/** Connects the save button of an editor page. get returns what is sent. */
function saver(url, get) {
  const button = document.getElementById("save");
  if (!button) return;
  if (!data.canSave) { button.hidden = true; return; }
  const save = async () => {
    button.disabled = true;
    const answer = await send("PUT", url, { name: document.getElementById("name").value, ...get() });
    button.disabled = false;
    if (answer.saved) changed = false;
    if (answer.problem) status((answer.saved ? _("Saved, but there is a mistake") + ": " : "") + answer.problem, true);
    else status(_("Saved."));
  };
  button.addEventListener("click", save);
  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "s") { event.preventDefault(); save(); }
  });
  document.getElementById("name").addEventListener("input", touch);
}

window.addEventListener("beforeunload", (event) => { if (changed) event.preventDefault(); });

document.querySelectorAll("form[data-watch]").forEach((form) => {
  form.addEventListener("input", () => { changed = true; });
  form.addEventListener("submit", () => { changed = false; });
});
document.querySelectorAll("form[data-ask]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (changed) { event.preventDefault(); alert(_("Please save your changes first.")); return; }
    if (!confirm(form.dataset.ask)) event.preventDefault();
  });
});
document.querySelector(".menu")?.addEventListener("click", (event) => {
  const open = document.querySelector("body > header").classList.toggle("open");
  event.target.setAttribute("aria-expanded", String(open));
});
