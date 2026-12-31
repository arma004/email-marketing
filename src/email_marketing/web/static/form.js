// Signup form for the pages of a shop. It lives in its own shadow tree, so both styles stay apart.
(function () {
  "use strict";
  const form = __FORM__;
  const language = (document.documentElement.lang || navigator.language || "").slice(0, 2).toLowerCase();
  const known = form.texts[language] ? language : Object.keys(form.texts)[0];
  const words = form.texts[known];
  const memory = "signup-form-" + form.id;

  // Only remembers that the visitor closed the form or used it. Nothing is stored before that.
  const remember = (days) => {
    try { localStorage.setItem(memory, String(Date.now() + days * 864e5)); } catch (error) { /* not allowed */ }
  };
  const resting = () => {
    try { return Number(localStorage.getItem(memory)) > Date.now(); } catch (error) { return false; }
  };
  const make = (name, values, ...children) => {
    const element = document.createElement(name);
    for (const [key, value] of Object.entries(values || {})) {
      if (key === "class") element.className = value; else element.setAttribute(key, value);
    }
    element.append(...children);
    return element;
  };

  const style = `
    :host { all: initial; }
    * { box-sizing: border-box; font-family: inherit; }
    .veil { position: fixed; inset: 0; z-index: 2147483000; display: flex; align-items: center;
      justify-content: center; padding: 16px; background: rgba(17, 24, 39, .55); }
    .box { position: relative; width: 100%; max-width: 420px; max-height: 100%; overflow: auto; padding: 30px 28px;
      border-radius: 14px; background: #fff; color: #1f2937; font: 16px/1.5 system-ui, sans-serif; }
    .inline { max-width: 480px; padding: 0; background: none; }
    h2 { margin: 0 24px 8px 0; font-size: 23px; line-height: 1.25; }
    p { margin: 0 0 12px; }
    label { display: block; margin: 12px 0; font-size: 14px; font-weight: 600; }
    input { display: block; width: 100%; margin-top: 5px; padding: 11px 12px; border: 1px solid #9ca3af;
      border-radius: 8px; background: #fff; color: inherit; font-size: 16px; }
    .check { display: flex; gap: 10px; font-size: 13px; font-weight: 400; }
    .check input { flex: none; width: 19px; height: 19px; margin: 1px 0 0; }
    button { cursor: pointer; }
    .send { width: 100%; margin-top: 6px; padding: 13px; border: 0; border-radius: 8px; font-size: 16px;
      font-weight: 600; }
    .send[disabled] { opacity: .6; }
    .close { position: absolute; top: 10px; right: 10px; width: 40px; height: 40px; border: 0; background: none;
      color: #4b5563; font-size: 26px; line-height: 1; }
    :focus-visible { outline: 3px solid #2563eb; outline-offset: 2px; }
    .problem { color: #991b1b; }
    .away { position: absolute; left: -9999px; }
    a { color: inherit; }`;

  const readable = (color) => {
    const [r, g, b] = [1, 3, 5].map((i) => {
      const part = parseInt(color.slice(i, i + 2), 16) / 255;
      return part <= 0.03928 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
    });
    const light = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    return 1.05 / (light + 0.05) >= (light + 0.05) / 0.05 ? "#ffffff" : "#111827";
  };

  function build(place, popup) {
    const host = make("div");
    const root = host.attachShadow({ mode: "open" });
    const sheet = make("style");
    sheet.textContent = style;
    const before = document.activeElement;
    const close = () => { host.remove(); document.removeEventListener("keydown", keys); if (before) before.focus(); };

    const field = (name, label, values) => make("label", {}, label, make("input", { name, ...values }));
    const body = make("form", { novalidate: "" });
    if (words.text) body.append(make("p", {}, words.text));
    if (form.firstName) body.append(field("first_name", words.first_name, { maxlength: "100", autocomplete: "given-name" }));
    body.append(field("email", words.email, { type: "email", required: "", maxlength: "254", autocomplete: "email" }));
    body.append(make("div", { class: "away", "aria-hidden": "true" }, field("website", "Website", { tabindex: "-1", autocomplete: "off" })));
    const consent = make("span", {}, words.consent);
    if (form.privacy) consent.append(" ", make("a", { href: form.privacy, target: "_blank", rel: "noopener" }, words.privacy));
    body.append(make("label", { class: "check" }, make("input", { type: "checkbox", name: "consent" }), consent));
    const problem = make("p", { class: "problem", role: "alert" });
    const send = make("button", { class: "send" }, words.button);
    send.style.background = form.color;
    send.style.color = readable(form.color);
    body.append(problem, send);

    const title = make("h2", { id: "title" }, words.title);
    const box = make("div", { class: popup ? "box" : "box inline" }, title, body);
    if (popup) {
      box.setAttribute("role", "dialog");
      box.setAttribute("aria-modal", "true");
      box.setAttribute("aria-labelledby", "title");
      const cross = make("button", { class: "close", type: "button", "aria-label": words.close }, "×");
      cross.addEventListener("click", () => { remember(30); close(); });
      box.append(cross);
    }

    function keys(event) {
      if (!popup) return;
      if (event.key === "Escape") { remember(30); close(); }
      if (event.key !== "Tab") return;
      // Keeps the keyboard inside of the popup
      const all = [...box.querySelectorAll("input:not([tabindex]), button, a")];
      const now = root.activeElement;
      const end = event.shiftKey ? all[0] : all[all.length - 1];
      if (now === end || !now) { event.preventDefault(); (event.shiftKey ? all[all.length - 1] : all[0]).focus(); }
    }

    body.addEventListener("submit", async (event) => {
      event.preventDefault();
      problem.textContent = "";
      send.disabled = true;
      const data = Object.fromEntries(new FormData(body));
      data.language = known;
      let answer = { state: "later", text: words.later };
      try {
        const response = await fetch(form.url + "/signup/" + form.id, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
          credentials: "omit",
        });
        answer = await response.json();
      } catch (error) { /* no connection, the text above says it */ }
      send.disabled = false;
      if (answer.state === "done") {
        remember(365);
        body.replaceWith(make("p", { role: "status" }, answer.text));
      } else {
        problem.textContent = answer.text;
      }
    });

    root.append(sheet, popup ? make("div", { class: "veil" }, box) : box);
    place.append(host);
    if (popup) { document.addEventListener("keydown", keys); body.querySelector("input").focus(); }
    if (navigator.sendBeacon) navigator.sendBeacon(form.url + "/forms/" + form.id + "/view");
  }

  function start() {
    const places = document.querySelectorAll(`[data-signup-form="${form.id}"]`);
    if (places.length) places.forEach((place) => build(place, false));
    else if (form.style === "popup" && !resting()) setTimeout(() => build(document.body, true), form.delay * 1000);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
