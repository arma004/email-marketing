"use strict";

let timer;
async function count() {
  const answer = await send("POST", "/admin/segments/count", { definition: data.definition });
  document.getElementById("count").textContent = answer.problem || _("{contacts} contacts, {mailable} of them may be mailed", { contacts: answer.contacts.toLocaleString(document.documentElement.lang), mailable: answer.mailable.toLocaleString(document.documentElement.lang) });
}
document.getElementById("rules").append(ruleEditor(data.definition, () => { touch(); clearTimeout(timer); timer = setTimeout(count, 400); }));
saver(`/admin/segments/${data.id}`, () => ({ definition: data.definition }));
count();
