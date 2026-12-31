// Editor for mails: blocks on the left, the finished mail on the right.
"use strict";

const content = data.content;
let language = data.languages.find((name) => content[name]) || Object.keys(content)[0];
const editor = document.getElementById("content-editor");
const frame = document.getElementById("preview");
let timer;
const change = () => { touch(); clearTimeout(timer); timer = setTimeout(preview, 500); };
const redraw = () => { change(); draw(); };

async function preview() {
  const answer = await send("POST", "/admin/preview", { kind: data.kind, content, language });
  if (answer.problem) { status(answer.problem, true); return; }
  frame.src = answer.url;
  document.getElementById("preview-subject").textContent = answer.subject;
  document.getElementById("preview-preheader").textContent = answer.preheader;
}

const VARIABLES = [
  ["", _("Insert variable")], ["{{ first_name | default('') }}", _("First name")], ["{{ last_name | default('') }}", _("Last name")],
  ["{{ email }}", _("Mail address")], ["{{ shop.name }}", _("Name of the shop")], ["{{ order.number }}", _("Order number")],
  ["{{ order.total | money(order.currency) }}", _("Order total")], ["{{ checkout.url }}", _("Link to the checkout")],
  ...data.pools.map((pool) => [`{{ coupon.${pool} }}`, _("Coupon from {pool}", { pool })]),
];

const label = (text, input) => make("label", {}, text, input);
const line = (owner, name, text, more) => label(text, make("input", { value: owner[name] ?? "", oninput: (event) => { owner[name] = event.target.value; change(); }, ...more }));
const size = (owner, name, text, fallback, least, most) => label(text, make("input", { type: "number", min: least, max: most, value: owner[name] ?? fallback, oninput: (event) => { owner[name] = Math.round(Number(event.target.value)) || fallback; change(); } }));
const pick = (owner, name, text, options, after) => label(text, choice(options, owner[name] ?? options[0][0], (value) => { owner[name] = value; if (after) redraw(); else change(); }));
const align = (owner, fallback) => pick(owner, "align", _("Alignment"), fallback === "center" ? [["center", _("Center")], ["left", _("Left")], ["right", _("Right")]] : [["left", _("Left")], ["center", _("Center")], ["right", _("Right")]]);
const tint = (owner, name, text, fallback) => {
  const input = make("input", { type: "color", "aria-label": text, value: owner[name] || fallback, hidden: !owner[name], oninput: () => { owner[name] = input.value; change(); } });
  return make("div", {}, make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(owner[name]), onchange: (event) => { if (event.target.checked) owner[name] = input.value; else delete owner[name]; input.hidden = !event.target.checked; change(); } }), text), input);
};

/** A small text editor. The server removes everything that does not belong into a mail. */
function rich(owner, name) {
  const area = make("div", { class: "rich", contentEditable: "true", role: "textbox", "aria-multiline": "true", "aria-label": _("Text") });
  // The sandbox of this parser runs no scripts. Only known elements and links are taken over.
  const KEEP = new Set(["A", "B", "STRONG", "I", "EM", "U", "BR", "P", "UL", "OL", "LI", "H2", "H3"]);
  const copy = (from, to) => from.childNodes.forEach((node) => {
    if (node.nodeType === Node.TEXT_NODE) { to.append(node.textContent); return; }
    if (node.nodeType !== Node.ELEMENT_NODE || ["SCRIPT", "STYLE"].includes(node.tagName)) return;
    const next = KEEP.has(node.tagName) ? document.createElement(node.tagName) : node.tagName === "DIV" ? document.createElement("p") : to;
    if (node.tagName === "A") next.setAttribute("href", node.getAttribute("href") || "");
    copy(node, next);
    if (next !== to) to.append(next);
  });
  copy(new DOMParser().parseFromString(owner[name] || "", "text/html").body, area);
  const read = () => { const clean = document.createElement("div"); copy(area, clean); owner[name] = clean.innerHTML; change(); };
  area.addEventListener("input", read);
  area.addEventListener("focus", () => document.execCommand("defaultParagraphSeparator", false, "p"));
  area.addEventListener("paste", (event) => { event.preventDefault(); document.execCommand("insertText", false, event.clipboardData.getData("text/plain")); });
  const tool = (text, title, command) => make("button", { type: "button", title, "aria-label": title, onmousedown: (event) => event.preventDefault(), onclick: () => { command(); read(); } }, text);
  const run = (command, value) => () => { area.focus(); document.execCommand(command, false, value); };
  const link = () => { const url = prompt(_("Address of the link"), "https://"); if (url && /^(https?:|mailto:|tel:|\{\{)/i.test(url)) run("createLink", url)(); };
  let place = null;
  area.addEventListener("blur", () => { const selection = getSelection(); if (selection.rangeCount && area.contains(selection.anchorNode)) place = selection.getRangeAt(0).cloneRange(); });
  const variables = choice(VARIABLES, "", (value) => {
    if (!value) return;
    area.focus();
    if (place) { const selection = getSelection(); selection.removeAllRanges(); selection.addRange(place); }
    document.execCommand("insertText", false, value);
    variables.value = "";
    read();
  }, _("Insert variable"));
  return make("div", {}, make("div", { class: "toolbar" }, tool("B", _("Bold"), run("bold")), tool("I", _("Italic"), run("italic")), tool("•", _("List"), run("insertUnorderedList")), tool(_("Link"), _("Link"), link), tool("×", _("Remove format"), () => { run("removeFormat")(); run("unlink")(); }), variables), area);
}

function picture(owner) {
  const url = line(owner, "url", _("Address of the picture"), { type: "url", placeholder: "https://" });
  const file = make("input", { type: "file", accept: "image/png,image/jpeg,image/gif,image/webp", onchange: async () => {
    if (!file.files[0]) return;
    const form = new FormData();
    form.append("file", file.files[0]);
    const answer = await send("POST", "/admin/upload", form);
    if (answer.problem) { status(answer.problem, true); return; }
    owner.url = answer.url;
    redraw();
  } });
  return [url, label(_("Or upload one"), file)];
}

const BLOCKS = {
  heading: { name: _("Heading"), make: () => ({ text: "" }), fields: (b) => [line(b, "text", _("Text")), make("div", { class: "half" }, size(b, "size", _("Size"), 28, 16, 48), align(b)), tint(b, "color", _("Own colour"), "#111827")] },
  text: { name: _("Text"), make: () => ({ text: "" }), fields: (b) => [rich(b, "text"), make("div", { class: "half" }, size(b, "size", _("Size"), 16, 12, 24), align(b)), tint(b, "background", _("Background"), "#f3f4f6")] },
  image: { name: _("Picture"), make: () => ({ url: "", alt: "" }), fields: (b) => [...picture(b), line(b, "alt", _("Description for people who do not see it")), line(b, "link", _("Link (optional)"), { placeholder: "https://" }), make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(b.full), onchange: (event) => { b.full = event.target.checked; change(); } }), _("Full width"))] },
  button: { name: _("Button"), make: () => ({ text: "", url: "" }), fields: (b) => [line(b, "text", _("Text")), line(b, "url", _("Address"), { placeholder: "https://" }), make("div", { class: "half" }, align(b, "center"), tint(b, "color", _("Own colour"), "#111827"))] },
  products: { name: _("Products"), make: () => ({ source: "bestsellers", count: 2 }), fields: (b) => [
    pick(b, "source", _("Which products?"), [["bestsellers", _("Bestsellers of the last 90 days")], ["recommended", _("Bestsellers that the contact does not have yet")], ["chosen", _("Chosen by hand")], ["checkout", _("From the abandoned checkout")], ["order", _("From the order")]], true),
    b.source === "chosen" ? label(_("Products, hold Ctrl for several"), make("select", { multiple: true, size: 8, onchange: (event) => { b.ids = [...event.target.selectedOptions].map((o) => o.value); change(); } }, ...data.products.map((product) => make("option", { value: product.id, selected: (b.ids || []).includes(product.id) }, product.title)))) : null,
    make("div", { class: "half" }, size(b, "count", _("At most"), 3, 1, 12), line(b, "button", _("Button (optional)")))] },
  coupon: { name: _("Coupon"), make: () => ({ code: data.pools[0] ? `{{ coupon.${data.pools[0]} }}` : "" }), fields: (b) => [line(b, "code", _("Code, or a pool such as {{ coupon.WELCOME10 }}")), line(b, "note", _("Small print"))] },
  columns: { name: _("Two columns"), make: () => ({ left: [], right: [] }), fields: (b) => [make("h4", {}, _("Left")), list(b.left ||= [], true), make("h4", {}, _("Right")), list(b.right ||= [], true)] },
  divider: { name: _("Line"), make: () => ({}), fields: () => [] },
  spacer: { name: _("Space"), make: () => ({ height: 24 }), fields: (b) => [size(b, "height", _("Height"), 24, 4, 120)] },
  social: { name: _("Social media"), make: () => ({ links: [{ name: "Instagram", url: "" }] }), fields: (b) => [...b.links.map((link, index) => make("div", { class: "half" }, line(link, "name", _("Name")), line(link, "url", _("Address"), { placeholder: "https://" }), make("button", { type: "button", class: "plain", onclick: () => { b.links.splice(index, 1); redraw(); } }, _("Remove")))), make("button", { type: "button", class: "plain", onclick: () => { b.links.push({ name: "", url: "" }); redraw(); } }, _("Add a link"))] },
  html: { name: _("Own HTML"), make: () => ({ html: "" }), fields: (b) => [label("HTML", make("textarea", { rows: 8, value: b.html || "", oninput: (event) => { b.html = event.target.value; change(); } }))] },
};

function list(blocks, inner) {
  const root = make("div");
  blocks.forEach((block, index) => {
    const kind = BLOCKS[block.type];
    const move = (by, text, title) => make("button", { type: "button", class: "plain", title, "aria-label": title, disabled: !blocks[index + by], onclick: () => { blocks.splice(index + by, 0, blocks.splice(index, 1)[0]); redraw(); } }, text);
    const fields = kind ? kind.fields(block) : [];
    root.append(make("div", { class: "block" },
      make("div", {}, make("strong", {}, kind ? kind.name : block.type), move(-1, "↑", _("Move up")), move(1, "↓", _("Move down")),
        make("button", { type: "button", class: "plain", onclick: () => { blocks.splice(index + 1, 0, structuredClone(block)); redraw(); } }, _("Copy")),
        make("button", { type: "button", class: "plain", onclick: () => { blocks.splice(index, 1); redraw(); } }, _("Remove"))),
      fields.length ? make("div", { class: "fields" }, ...fields) : null));
  });
  root.append(make("div", { class: "adder" }, ...Object.entries(BLOCKS).filter(([key]) => !inner || !["columns", "products"].includes(key)).map(([key, kind]) => make("button", { type: "button", class: "second", onclick: () => { blocks.push({ type: key, ...kind.make() }); redraw(); } }, "+ " + kind.name))));
  return root;
}

const NAMES = { en: _("English"), de: _("German") };
function draw() {
  const names = [...new Set([...data.languages, ...Object.keys(content)])];
  document.getElementById("languages").replaceChildren(...names.map((name) => make("button", { type: "button", "aria-pressed": String(name === language), onclick: () => {
    if (!content[name]) {
      if (!confirm(_("This language is missing. Start with a copy of the current one?"))) return;
      content[name] = structuredClone(content[language]);
      touch();
    }
    language = name; draw(); preview();
  } }, (NAMES[name] || name) + (content[name] ? "" : " +"))),
  names.length > 1 && Object.keys(content).length > 1 ? make("button", { type: "button", onclick: () => { if (!confirm(_("Remove this language from the mail?"))) return; delete content[language]; language = Object.keys(content)[0]; redraw(); } }, _("Remove language")) : "");
  const part = content[language];
  const parts = [line(part, "subject", _("Subject")), line(part, "preheader", _("Preview text"))];
  if (data.kind === "html") {
    parts.push(label("HTML", make("textarea", { rows: 26, value: part.html || "", spellcheck: false, oninput: (event) => { part.html = event.target.value; change(); } })));
    parts.push(label(_("Plain text, made from the HTML if empty"), make("textarea", { rows: 6, value: part.text || "", oninput: (event) => { part.text = event.target.value; change(); } })));
  } else parts.push(list(part.blocks ||= []));
  editor.replaceChildren(...parts);
}

document.querySelectorAll("#devices button").forEach((button) => button.addEventListener("click", () => {
  frame.style.width = button.dataset.width;
  document.querySelectorAll("#devices button").forEach((other) => other.setAttribute("aria-pressed", String(other === button)));
}));
document.getElementById("test").addEventListener("click", async () => {
  if (changed) { status(_("Please save your changes first."), true); return; }
  const email = prompt(_("Send the test to:"), document.querySelector(".person a").textContent);
  if (!email) return;
  const answer = await send("POST", `/admin/mails/${data.id}/test`, { email, language });
  status(answer.problem || answer.text, Boolean(answer.problem));
});
if (!data.canSave) document.getElementById("test").hidden = true;
draw();
preview();
saver(`/admin/mails/${data.id}`, () => ({ content }));
