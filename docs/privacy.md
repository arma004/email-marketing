# Privacy and security

What the tool does on its own, and what stays your job. This is a description of the software, not legal advice.

## Consent

- A signup needs a ticked box and a click in a confirmation mail. Wording, time and source are stored in `consent_log`.
- Opening an unsubscribe or confirmation page changes nothing, because security programs open links on their own. Only
  the button does. Mail programs can use the one-click unsubscribe of RFC 8058.
- Who unsubscribed stays unsubscribed, also if an import claims otherwise. Only a new confirmed signup lifts it.

## Data

| Data | Kept |
|---|---|
| Signups without confirmation | 30 days, `privacy.delete_unconfirmed_days` |
| Clicks, opens and other events | 3 years, `privacy.delete_history_days` |
| Address of the visitor | Never stored, only used in memory against abuse |
| Opens | Not measured, unless `tracking.opens` is switched on |

Everything stays in your database. The pages load nothing from other companies, and the signup form sets no cookie. It
remembers a closed popup in the browser of the visitor.

*Export data* on a contact creates the answer to a request for information (Art. 15 GDPR). *Delete contact* removes the
person, anonymises their orders and keeps only a fingerprint of the address, so that no import brings them back
(Art. 17 GDPR).

## Protection

- Passwords are stored with scrypt, the key of the second factor is encrypted, sessions are stored as fingerprints.
- After too many wrong passwords, logins are blocked for 15 minutes.
- Every change needs a token of the own page, and requests from other websites are refused.
- Links in mails are signed. Changed ones lead nowhere, so the tool cannot be abused to forward to other websites.
- Mail templates run in a sandbox without access to the program.
- A strict content policy forbids foreign and inline scripts, and previews are shown without any scripts.
- Pictures are checked by their content and get random names.
- Every change is written into a log, without data of contacts.

## Your job

- Name the tool, the measuring of clicks and the mail provider in your privacy policy.
- Sign a contract for data processing with the provider and with whoever runs your server.
- Keep the server up to date, `.env` readable only for the user of the program, and backups encrypted.
