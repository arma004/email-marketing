# Technical decisions

## Decided

**Consent comes first.** The signup, the unsubscribe link and the suppression list are built before the first campaign. In Germany, marketing mail generally needs prior consent, and the sender has to be able to prove it. The narrow exception for existing customers is not used unless the owner decides so.

**Nothing is sent by default.** Test mode is on until it is switched off on purpose. It delivers only to allowed addresses. A wrong mail to a whole list cannot be called back.

**At most once.** Every message has a unique key for contact and mail. If it is unclear whether a mail went out, it is not sent again. A missing newsletter does less harm than the same one five times.

**Marketing and service mails stay apart.** Marketing uses its own sending subdomain, so that spam complaints cannot harm order confirmations.

**The code is public, the data is not.** Credentials live in `.env`, contacts only in the database. Tests use invented people with `example.com` addresses.

**One tool, many shops.** The code knows no certain shop. Differences are settings, and shop systems are connectors behind one interface. Each shop runs its own installation with its own database, so the contacts of two shops can never mix.

**Moving means switching, not running both.** Contacts and suppressions are imported from the previous tool first and again right before the switch. Imported flows start as drafts, so nobody gets the same mail from both systems.

**MIT license.** Anyone may use, change and sell the tool, as long as the copyright notice stays.

**Any provider by SMTP.** Prices and rules of providers change, so the tool is not built around one of them. Amazon SES, Mailgun, Postmark and Brevo are supported including their bounce reports, see [providers](providers.md).

**No open tracking by default.** It needs consent and is unreliable, because some mail programs open every mail themselves. Segments, A/B tests and reports use clicks and orders. It can be switched on.

**No browser framework.** The administration is plain HTML with a little JavaScript. Nothing has to be built, nothing is loaded from other companies, and there are few packages that could bring a security hole along.

**Polling plus notices.** The worker reads changes from the shop every few minutes, so a lost webhook never loses an order. Webhooks only make it faster.
