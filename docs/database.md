# Database

MariaDB 10.4 or newer. All times are stored in UTC. The schema is created and updated with `email-marketing migrate`, from the numbered files in [`src/email_marketing/migrations`](../src/email_marketing/migrations).

| Table | Content |
|---|---|
| `contacts` | One row per mail address, with the current consent |
| `contact_sources` | Under which id a shop or an import knows the contact |
| `consent_log` | Every signup and withdrawal with time, source and wording. Rows are only added, never changed |
| `suppressions` | Addresses that never receive marketing mail again, stored as a hash |
| `products` | Title, link, picture and price, for mails that show products |
| `orders`, `order_items` | Purchases, the base for segments and revenue |
| `checkouts` | Started purchases, with the link back to the checkout |
| `events` | Anything else that happened to a contact. `imported` marks events that must not start a flow |
| `messages` | One row per contact and mail. The pair is unique, so no mail can be created twice |
| `sync_state` | Up to which time each kind of data was read from a shop |
| `schema_migrations` | Which migrations were applied |

## Who may receive marketing mail

One rule in `contacts.py` decides this for the whole tool. All three points have to be true:

1. The latest known consent is a signup.
2. The signup was confirmed by mail, unless `consent.require_double_opt_in` is switched off.
3. The address is not on the suppression list.

Consent can arrive from several sources and in any order. The latest change wins. If two changes have the same time, the withdrawal wins. A signup without a known time counts only if nothing else is known about the contact, a withdrawal without a time always counts.

The suppression list holds only the SHA-256 hash of an address. It keeps working after the contact was deleted, and after the same address comes in again with a new import.

## New migrations

Add a file with the next number and never change one that was released. MariaDB cannot roll back a `CREATE TABLE`, so every statement has to be safe to run twice, for example with `IF NOT EXISTS`. A semicolon may only stand at the end of a statement.
