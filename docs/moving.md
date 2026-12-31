# Moving from a previous tool

The import copies an account into this tool. It only reads, so nothing changes over there, and it can be repeated as
often as you like. Everything that sends mail arrives switched off.

## What comes along

| In the old tool | Here |
|---|---|
| Profiles | Contacts with name, language, country, city, all custom properties and the date of the first contact |
| Consent | State, time, method and double opt-in, stored as proof in the consent log |
| Unsubscribed, bounced, complained, suppressed | Suppression list. The original reason decides if a new signup can lift the block |
| Lists | Lists with the date when each contact joined |
| Events | History with the original time and a plain name, *Viewed Product* becomes `viewed_product`. It counts for segments and never starts a flow |
| Templates, mails of campaigns and flows | HTML mails with their own copies of the pictures |
| Sent campaigns | Archive with audience, mail and the number of people who received, opened and clicked |
| Segments | Segments, as far as a rule exists |
| Flows | Drafts with trigger, filters, waits, splits, A/B tests and mails |

Left out on purpose: street, phone number, position and IP address, whole orders inside of events, SMS and push
messages, predictions, archived flows, and results such as revenue. The full export below keeps them.

Whatever has no counterpart is listed on the page of the mail, segment or flow. A condition that cannot be translated
is replaced by one that nobody fulfils, so a group can get too small but never too large.

## Before you start

1. Finish the [installation](installation.md) with the real shop, and keep `sending.test_mode` on.
2. Set `web.public_url` to the final address, because it becomes part of the pictures in the mails.
3. Run `email-marketing sync --full`, so that orders and checkouts are there.
4. Create an API key in the old tool that can only read:

   | Source | Where | Rights |
   |---|---|---|
   | `klaviyo` | *Settings › API keys*, private key, *Custom key* | **Read access** to campaigns, events, flows, lists, metrics, profiles, segments and templates, nothing else |

5. Write it into `.env` as `EMAIL_MARKETING_IMPORT_KEY`. Never send it by mail or chat.

## Import

```sh
email-marketing import SOURCE --dry-run                # tries everything, saves nothing
email-marketing import SOURCE --export old_account    # imports, and keeps every answer as a file
```

`SOURCE` is the first column of the table above. Another source is a new folder in `src/email_marketing/importers`.

The report compares both sides: profiles, blocked addresses, members of each list, and how many people may be mailed.
Differences come with their reason. It contains no personal data.

- `--only people lists` imports some parts. The parts are people, lists, segments, mails, flows, campaigns and events.
- After an interruption, start the command again. Events go on where they stopped.
- A later run updates contacts, consent, lists and events. Mails, segments, flows and campaigns that exist already are
  left alone, because you may have edited them. Delete one here to get it again.
- The folder of `--export` holds personal data. Keep it encrypted, away from the web server, and delete it when the
  legal reasons to keep it are gone.

Events that only the old tool collected, such as `viewed_product`, need a new sender: your website or another program can
report them under the same name, see [API](api.md). Events of the shop work without that.

If the report says that contacts never confirmed their address, the old tool used single opt-in for them. They get no mail
while `consent.require_double_opt_in` is on. Whether you may still write to them is a legal question for your country.

## Checklist for the switch

Do one flow at a time, starting with the smallest. That way, nobody gets a mail twice, and a mistake stays small.

**Prepare**

- [ ] The sending domain is verified and the page *Settings* shows no problem ([providers](providers.md)).
- [ ] The report of the import has no unexplained difference.
- [ ] Every mail that you want to use is checked: remarks, preview, a test mail to yourself on a phone.
- [ ] Every segment has about the size that the old tool shows.
- [ ] Every flow is compared with the outline of the original on its page.
- [ ] Coupon codes are filled in where a mail needs them.

**Switch**

- [ ] Replace the signup forms of the shop by forms of this tool, and switch off the ones in the old tool.
- [ ] Run the import once more for the latest changes: `email-marketing import SOURCE --only people lists events`.
- [ ] Turn off `sending.test_mode` and restart the worker.
- [ ] For each flow: set it to *Draft* in the old tool first, then switch it on here. Contacts who are in the middle of the
      old flow do not get the rest of it.
- [ ] Send the first campaign to a small, active segment and raise the size over two to four weeks. A new sender has to
      earn its reputation ([sending](sending.md)).

**Afterwards**

- [ ] For four weeks, import people every few days. Old mails still contain the unsubscribe link of the old tool, and
      whoever uses it must be blocked here as well.
- [ ] Stop the connection between shop and the old tool only after that.
- [ ] Make a last import with `--export`, open one of the files, and store the folder safely.
- [ ] Delete the API key in the old tool and in `.env`, then close the account.

## The way back

Until the account is closed, nothing is lost: pause the flows here, set `sending.test_mode` to true, and switch the
flows in the old tool on again. New signups and withdrawals from the meantime reach the old tool only through the shop. With
Shopify, set `sync.write_consent` for that, see [connectors](connectors.md). Otherwise, enter withdrawals by hand
before the old tool sends again.
