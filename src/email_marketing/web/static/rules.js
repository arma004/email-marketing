// Editor for the rules of segments. Also used inside of flows.
"use strict";

const TEXT = [["equals", _("is")], ["not_equals", _("is not")], ["contains", _("contains")], ["not_contains", _("does not contain")], ["starts_with", _("starts with")], ["ends_with", _("ends with")], ["known", _("is known")], ["unknown", _("is unknown")]];
const NUMBERS = [["at_least", _("at least")], ["equals", _("exactly")], ["more", _("more than")], ["less", _("less than")], ["at_most", _("at most")]];
const TIMES = [["", _("at any time")], ["within_days", _("in the last days")], ["before_days", _("longer ago than days")]];
const KINDS = {
  orders: [_("Orders"), () => ({ operator: "at_least", value: 1 })],
  consent: [_("Consent"), () => ({ value: "mailable" })],
  mail: [_("Reaction to mails"), () => ({ action: "clicked", operator: "at_least", value: 1, within_days: 90 })],
  event: [_("Event"), () => ({ event: data.events[0], operator: "at_least", value: 1 })],
  field: [_("Contact"), () => ({ field: "language", operator: "equals", value: "de" })],
  property: [_("Property"), () => ({ name: data.properties[0] || "", operator: "known" })],
  list: [_("List"), () => ({ list_id: data.lists[0]?.id, member: true })],
  created: [_("Known since"), () => ({ within_days: 30 })],
  sample: [_("Random part"), () => ({ percent: 50 })],
};
const eventName = (name) => [name, words[name] || name];

function ruleEditor(definition, notify) {
  const root = make("div");
  if (!definition.match) definition.match = "all";
  if (!definition.groups) definition.groups = [];
  const update = () => { draw(); notify(); };

  const input = (rule, name, type, label) => make("input", {
    type, value: rule[name] ?? "", "aria-label": label,
    oninput: (event) => { rule[name] = type === "number" ? Number(event.target.value) : event.target.value; notify(); },
  });
  const pick = (rule, name, options, label, redraw) => choice(options, rule[name], (value) => { rule[name] = value; if (redraw) update(); else notify(); }, label);
  const time = (rule) => {
    const now = "within_days" in rule ? "within_days" : "before_days" in rule ? "before_days" : "";
    const select = choice(TIMES, now, (value) => {
      const days = rule.within_days ?? rule.before_days ?? 30;
      delete rule.within_days; delete rule.before_days;
      if (value) rule[value] = days;
      update();
    }, _("Period"));
    return now ? [select, input(rule, now, "number", _("Days"))] : [select];
  };
  const amount = (rule) => [pick(rule, "operator", NUMBERS, _("Comparison")), input(rule, "value", "number", _("Number"))];
  const compare = (rule, operator, value) => {
    const parts = [pick(rule, operator, TEXT.concat([["in", _("is one of")], ["not_in", _("is none of")], ["more", _("more than")], ["less", _("less than")]].filter(([key]) => key === rule[operator] || (rule.type === "property" && ["more", "less"].includes(key)))), _("Comparison"), true)];
    if (["in", "not_in"].includes(rule[operator])) {
      parts.push(make("input", { value: (rule[value] || []).join(", "), "aria-label": _("Value"), oninput: (event) => { rule[value] = event.target.value.split(",").map((part) => part.trim()).filter(Boolean); notify(); } }));
    } else if (!["known", "unknown"].includes(rule[operator])) {
      const number = ["more", "less", "at_least", "at_most"].includes(rule[operator]);
      if (number && typeof rule[value] !== "number") rule[value] = Number(rule[value]) || 0;
      parts.push(input(rule, value, number ? "number" : "text", _("Value")));
    }
    return parts;
  };

  const FIELDS = {
    orders: (rule) => [pick(rule, "measure", [["count", _("Number of orders")], ["sum", _("Revenue")], ["average", _("Average order")]], _("Measure")), ...amount(rule), ...time(rule), make("input", { placeholder: _("Product contains (optional)"), "aria-label": _("Product contains (optional)"), value: rule.product || "", oninput: (event) => { if (event.target.value) rule.product = event.target.value; else delete rule.product; notify(); } })],
    consent: (rule) => [pick(rule, "value", [["mailable", _("May be mailed")], ["subscribed", _("subscribed")], ["pending", _("pending")], ["unsubscribed", _("unsubscribed")], ["none", _("none")]], _("Consent"), true), ...(["mailable", "none"].includes(rule.value) ? [] : time(rule))],
    mail: (rule) => [pick(rule, "action", [["clicked", _("clicked")], ["received", _("received")], ["opened", _("opened")]], _("Action")), ...amount(rule), ...time(rule)],
    event: (rule) => [pick(rule, "event", data.events.map(eventName), _("Event")), ...amount(rule), ...time(rule)],
    field: (rule) => [pick(rule, "field", [["email", _("Mail address")], ["first_name", _("First name")], ["last_name", _("Last name")], ["language", _("Language")], ["country", _("Country")]], _("Field")), ...compare(rule, "operator", "value")],
    property: (rule) => [data.properties.length ? pick(rule, "name", data.properties.map((name) => [name, name]), _("Property")) : input(rule, "name", "text", _("Property")), ...compare(rule, "operator", "value")],
    list: (rule) => [choice([["true", _("is on")], ["false", _("is not on")]], String(rule.member !== false), (value) => { rule.member = value === "true"; notify(); }, _("Membership")), data.lists.length ? choice(data.lists.map((list) => [list.id, list.name]), rule.list_id, (value) => { rule.list_id = Number(value); notify(); }, _("List")) : _("There are no lists yet.")],
    created: time,
    sample: (rule) => [input(rule, "percent", "number", _("Percent")), "%"],
  };

  function draw() {
    root.replaceChildren();
    if (definition.groups.length > 1) root.append(make("div", { class: "row" }, make("label", {}, _("A contact has to match"), choice([["all", _("all groups")], ["any", _("one of the groups")]], definition.match, (value) => { definition.match = value; update(); }))));
    definition.groups.forEach((group, index) => {
      if (index) root.append(make("p", { class: "join" }, definition.match === "all" ? _("and") : _("or")));
      if (!group.match) group.match = "any";
      const box = make("div", { class: "group" });
      group.rules.forEach((rule, position) => {
        const kind = choice(Object.entries(KINDS).map(([key, [text]]) => [key, text]), rule.type, (value) => { group.rules[position] = { type: value, ...KINDS[value][1]() }; update(); }, _("Kind of rule"));
        const remove = make("button", { type: "button", class: "plain", onclick: () => { group.rules.splice(position, 1); if (!group.rules.length) definition.groups.splice(index, 1); update(); } }, _("Remove"));
        box.append(make("div", { class: "rule" }, position ? make("span", { class: "join" }, group.match === "all" ? _("and") : _("or")) : null, kind, ...FIELDS[rule.type](rule), remove));
      });
      const add = (word, match) => make("button", { type: "button", class: "plain", onclick: () => { group.match = match; group.rules.push({ type: "orders", ...KINDS.orders[1]() }); update(); } }, word);
      const options = group.rules.length > 1 ? [add(group.match === "all" ? _("+ and") : _("+ or"), group.match)] : [add(_("+ or"), "any"), add(_("+ and"), "all")];
      box.append(make("div", {}, ...options));
      root.append(box);
    });
    root.append(make("button", { type: "button", class: "second", onclick: () => { definition.groups.push({ match: "any", rules: [{ type: "orders", ...KINDS.orders[1]() }] }); update(); } }, definition.groups.length ? _("Add another group") : _("Add a rule")));
  }
  draw();
  return root;
}
