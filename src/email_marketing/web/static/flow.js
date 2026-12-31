// Editor for flows: a trigger, and steps below each other. Splits hold two more lists of steps.
"use strict";

const flow = data.definition;
flow.trigger ||= { type: "event", event: "signup_confirmed" };
flow.steps ||= [];
flow.repeat ||= { mode: "once" };
const place = document.getElementById("flow");
const events = data.events.map((name) => [name, words[name] || name]);
const COMPARE = [["equals", _("is")], ["not_equals", _("is not")], ["contains", _("contains")], ["not_contains", _("does not contain")], ["more", _("more than")], ["at_least", _("at least")], ["less", _("less than")], ["at_most", _("at most")]];
const number = (value, change, least) => make("input", { type: "number", min: least ?? 0, value, oninput: (event) => { change(Number(event.target.value)); touch(); } });
const field = (text, input) => make("label", {}, text, input);
const redraw = () => { touch(); draw(); };
const newId = () => "s" + Array.from(crypto.getRandomValues(new Uint8Array(5)), (part) => part.toString(16).padStart(2, "0")).join("");

const NEW = {
  mail: () => ({ mail_id: data.mails[0]?.id }),
  wait: () => ({ amount: 1, unit: "days" }),
  split: () => ({ definition: { match: "all", groups: [{ match: "any", rules: [{ type: "orders", operator: "at_least", value: 1 }] }] }, yes: [], no: [] }),
  property: () => ({ name: "", value: "" }),
  list: () => ({ action: "add", list_id: data.lists[0]?.id }),
};
const NAMES = { mail: _("Send a mail"), wait: _("Wait"), split: _("Split"), property: _("Set a property"), list: _("Change a list") };

function conditions(owner) {
  owner.conditions ||= [];
  const box = make("div");
  owner.conditions.forEach((condition, index) => box.append(make("div", { class: "rule" },
    make("input", { value: condition.property, placeholder: _("Detail of the event"), "aria-label": _("Detail of the event"), oninput: (event) => { condition.property = event.target.value; touch(); } }),
    choice(COMPARE, condition.operator, (value) => { condition.operator = value; touch(); }, _("Comparison")),
    make("input", { value: condition.value ?? "", "aria-label": _("Value"), oninput: (event) => { condition.value = event.target.value; touch(); } }),
    make("button", { type: "button", class: "plain", onclick: () => { owner.conditions.splice(index, 1); redraw(); } }, _("Remove")))));
  box.append(make("button", { type: "button", class: "plain", onclick: () => { owner.conditions.push({ property: "", operator: "equals", value: "" }); redraw(); } }, _("Only if a detail of the event matches")));
  return box;
}

const BODY = {
  mail(step) {
    const mails = data.mails.map((mail) => [mail.id, mail.name]);
    if (!mails.length) return [make("p", {}, _("There are no mails yet."), " ", make("a", { href: "/admin/mails" }, _("Create mail")))];
    const parts = [make("div", { class: "row" },
      field(_("Mail"), choice(mails, step.mail_id, (value) => { step.mail_id = Number(value); redraw(); })),
      field(_("Version B for a test"), choice([["", _("No test")], ...mails], step.mail_b_id ?? "", (value) => { if (value) step.mail_b_id = Number(value); else delete step.mail_b_id; touch(); })),
      step.mail_id ? make("a", { href: `/admin/mails/${step.mail_id}` }, _("Edit and preview")) : null)];
    parts.push(make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(step.ignore_limit), onchange: (event) => { step.ignore_limit = event.target.checked; touch(); } }), _("Send even if the weekly limit is reached")));
    const report = data.report[step.id];
    if (report) parts.push(make("p", { class: "numbersline" }, _("{sent} sent, {clicks} clicked, {revenue} revenue", report)));
    return parts;
  },
  wait(step) {
    const days = [_("Mo"), _("Tu"), _("We"), _("Th"), _("Fr"), _("Sa"), _("Su")];
    return [make("div", { class: "row" },
      field(_("Duration"), number(step.amount, (value) => { step.amount = value; })),
      field(_("Unit"), choice([["minutes", _("Minutes")], ["hours", _("Hours")], ["days", _("Days")]], step.unit, (value) => { step.unit = value; touch(); })),
      field(_("Then until (optional)"), make("input", { type: "time", value: step.at || "", oninput: (event) => { if (event.target.value) step.at = event.target.value; else delete step.at; touch(); } }))),
    make("details", { open: Boolean(step.weekdays?.length) }, make("summary", {}, _("Only on certain days")), make("div", { class: "row" }, ...days.map((day, index) => make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(step.weekdays?.includes(index)), onchange: (event) => {
      const chosen = new Set(step.weekdays || []);
      if (event.target.checked) chosen.add(index); else chosen.delete(index);
      if (chosen.size) step.weekdays = [...chosen].sort(); else delete step.weekdays;
      touch();
    } }), day))))];
  },
  split(step) {
    const byEvent = Array.isArray(step.conditions);
    const kind = field(_("Decide by"), choice([["contact", _("what is known about the contact")], ["event", _("the event that started the flow")]], byEvent ? "event" : "contact", (value) => {
      if (value === "event") { delete step.definition; step.conditions = [{ property: "", operator: "equals", value: "" }]; } else { delete step.conditions; Object.assign(step, { definition: NEW.split().definition }); }
      redraw();
    }));
    step.yes ||= []; step.no ||= [];
    return [kind, byEvent ? conditions(step) : ruleEditor(step.definition, touch), make("div", { class: "branches" },
      make("div", {}, make("h4", {}, _("If yes")), steps(step.yes)), make("div", {}, make("h4", {}, _("If no")), steps(step.no)))];
  },
  property: (step) => [make("div", { class: "row" },
    field(_("Property"), make("input", { value: step.name, oninput: (event) => { step.name = event.target.value; touch(); } })),
    field(_("Value"), make("input", { value: step.value ?? "", oninput: (event) => { step.value = event.target.value; touch(); } })))],
  list: (step) => data.lists.length ? [make("div", { class: "row" },
    field(_("Action"), choice([["add", _("Add to the list")], ["remove", _("Remove from the list")]], step.action, (value) => { step.action = value; touch(); })),
    field(_("List"), choice(data.lists.map((list) => [list.id, list.name]), step.list_id, (value) => { step.list_id = Number(value); touch(); })))] : [make("p", {}, _("There are no lists yet."))],
};

function steps(list) {
  const root = make("ol", { class: "steps" });
  list.forEach((step, index) => {
    const move = (by, text, label) => make("button", { type: "button", class: "plain", disabled: !list[index + by], "aria-label": label, title: label, onclick: () => { list.splice(index + by, 0, list.splice(index, 1)[0]); redraw(); } }, text);
    const remove = () => { if (step.type !== "split" || confirm(_("Remove the split with all steps inside of it?"))) { list.splice(index, 1); redraw(); } };
    root.append(make("li", {}, make("div", { class: "step" },
      make("div", {}, make("strong", {}, NAMES[step.type]), move(-1, "↑", _("Move up")), move(1, "↓", _("Move down")), make("button", { type: "button", class: "plain", onclick: remove }, _("Remove"))),
      ...BODY[step.type](step))));
  });
  const adder = make("div", { class: "adder" }, ...Object.entries(NAMES).map(([kind, text]) => make("button", { type: "button", class: "second", onclick: () => { list.push({ id: newId(), type: kind, ...NEW[kind]() }); redraw(); } }, "+ " + text)));
  return make("div", {}, root, data.canSave ? adder : null);
}

function trigger() {
  const start = flow.trigger;
  const kinds = [["event", _("something happens")], ["segment", _("a contact enters a segment")], ["date", _("a date of the contact comes")]];
  const parts = [field(_("Starts when"), choice(kinds, start.type, (value) => {
    flow.trigger = { event: { type: "event", event: "signup_confirmed" }, segment: { type: "segment", segment_id: data.segments[0]?.id }, date: { type: "date", property: data.properties[0] || "birthday", days: 0 } }[value];
    redraw();
  }))];
  if (start.type === "event") parts.push(field(_("Event"), choice(events, start.event, (value) => { start.event = value; touch(); })));
  if (start.type === "segment") {
    parts.push(data.segments.length ? field(_("Segment"), choice(data.segments.map((segment) => [segment.id, segment.name]), start.segment_id, (value) => { start.segment_id = Number(value); touch(); })) : make("p", {}, _("There are no segments yet.")));
    parts.push(make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(start.include_existing), onchange: (event) => { start.include_existing = event.target.checked; touch(); } }), _("Also start for everybody who is already in it")));
  }
  if (start.type === "date") {
    parts.push(field(_("Property with the date"), make("input", { value: start.property, oninput: (event) => { start.property = event.target.value; touch(); } })));
    parts.push(field(_("Days after it (negative: before)"), number(start.days || 0, (value) => { start.days = value; }, -365)));
  }
  const again = field(_("Again for the same contact"), choice([["once", _("never")], ["days", _("after some days")], ["always", _("every time")]], flow.repeat.mode, (value) => { flow.repeat = value === "days" ? { mode: "days", days: 30 } : { mode: value }; redraw(); }));
  const box = make("section", {}, make("h2", {}, _("Start")), make("div", { class: "row" }, ...parts, again, flow.repeat.mode === "days" ? field(_("Days"), number(flow.repeat.days, (value) => { flow.repeat.days = value; }, 1)) : null));
  if (start.type === "event") box.append(conditions(start));
  box.append(make("details", { open: Boolean(flow.audience) }, make("summary", {}, _("Only for certain contacts")), make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(flow.audience), onchange: (event) => { if (event.target.checked) flow.audience = { match: "all", groups: [] }; else delete flow.audience; redraw(); } }), _("Limit the flow. Checked at the start and before every step.")), flow.audience ? ruleEditor(flow.audience, touch) : null));
  box.append(make("details", { open: Boolean(flow.exit?.length) }, make("summary", {}, _("Ends early when")), make("div", { class: "exits" }, ...events.map(([name, text]) => make("label", { class: "check" }, make("input", { type: "checkbox", checked: Boolean(flow.exit?.includes(name)), onchange: (event) => { const chosen = new Set(flow.exit || []); if (event.target.checked) chosen.add(name); else chosen.delete(name); flow.exit = [...chosen]; touch(); } }), text)))));
  return box;
}

function draw() { place.replaceChildren(trigger(), make("h2", {}, _("Steps")), steps(flow.steps)); }
draw();
saver(`/admin/flows/${data.id}`, () => ({ definition: flow }));
