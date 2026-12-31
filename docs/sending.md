# Sending

How a mail gets from an idea to a mailbox, and what can stop it on the way.

## The way of a mail

1. A campaign, a flow or a signup puts a mail into the table `messages`. The key `mail_key` is unique per contact, so
   planning the same mail twice changes nothing.
2. The worker takes the next mail that is due and checks it again: test mode, consent, blocked address, weekly limit,
   state of the campaign or flow, sending window.
3. The mail is rendered in the language of the contact. What was sent stays readable in `mail_versions`, also after the
   mail is edited.
4. The mail is marked as `sending`, this is saved, and only then it is handed to the provider.

| State | Meaning |
|---|---|
| `queued` | Waits for its time |
| `sending` | Is being handed over right now |
| `sent` | The provider accepted it |
| `skipped` | Was not allowed to leave, `detail` says why |
| `failed` | The provider refused it, or the mail contains a mistake |
| `unclear` | The connection broke at the last moment. Never sent again, because it may have arrived |

A temporary refusal is repeated after 15 minutes, 1 hour and 4 hours. If the provider cannot be reached, everything
waits and nothing is lost.

## Limits

`sending.max_per_hour` and `sending.max_per_day` protect the reputation of a new sender. `max_per_contact_and_week`
protects the readers. Flow mails also keep to `window_start` and `window_end`.

If more than 5 % of the mails of a day bounce or more than 0.3 % are reported as spam, all sending stops until a person
switches it on again. This needs at least 200 mails on that day.

## Consent

Marketing mails only go to contacts with the state `subscribed` whose address is not blocked. With
`consent.require_double_opt_in` the signup also has to be confirmed. The check runs again for every single mail.

## Content of a mail

A mail is a list of blocks per language: `heading`, `text`, `image`, `button`, `products`, `coupon`, `columns`,
`divider`, `spacer`, `social`, `html`. Variables look like `{{ first_name | default("there") }}`. Empty values count as
missing. Available are `first_name`, `last_name`, `email`, `language`, `country`, `properties`, `shop`, `event`, `order`,
`checkout`, `coupon`, `year`, `today` and `unsubscribe_url`.

`{{ coupon.WELCOME }}` takes a code from the pool `WELCOME`. A contact always gets the same one.

## Revenue

An order counts for the last mail that the customer clicked before it, at most `tracking.attribution_days` days
earlier. Refunds are deducted. Clicks of security scanners are ignored.
