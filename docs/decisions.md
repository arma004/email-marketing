# Technical decisions

## Decided

**Consent comes first.** The signup, the unsubscribe link and the suppression list are built before the first campaign. In Germany, marketing mail generally needs prior consent, and the sender has to be able to prove it. The narrow exception for existing customers is not used unless the owner decides so.

**Nothing is sent by default.** Test mode is on until it is switched off on purpose. It delivers only to allowed addresses. A wrong mail to a whole list cannot be called back.

**At most once.** Every message has a unique key for contact and mail. If it is unclear whether a mail went out, it is not sent again. A missing newsletter does less harm than the same one five times.

**Marketing and service mails stay apart.** Marketing uses its own sending subdomain, so that spam complaints cannot harm order confirmations.

**The code is public, the data is not.** Credentials live in `.env`, contacts only in the database. Tests use invented people with `example.com` addresses.

## Open

| Question | Issue |
|---|---|
| Which license? | [#2](https://github.com/arma004/email-marketing/issues/2) |
| Which delivery provider? | [#8](https://github.com/arma004/email-marketing/issues/8) |
| Is open tracking used at all? It needs consent and is unreliable, because some mail programs open every mail themselves. | [#20](https://github.com/arma004/email-marketing/issues/20) |
