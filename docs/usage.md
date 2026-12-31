# Usage

What the administration can do, in the order in which you usually need it. It speaks English and German, every person
chooses the language under *Your account*.

## Logins

`email-marketing user you@example.com` prints an invitation link. It works once, within 48 hours. The same command resets
a forgotten password. Further people are invited under *Settings*.

| Role | May |
|---|---|
| `viewer` | See everything, change nothing |
| `editor` | Also write mails, send campaigns, switch flows on and stop all sending |
| `admin` | Also continue stopped sending, export and delete contacts, invite people |

Switch on the second factor under *Your account*. Any authenticator app works.

## Mails

A mail consists of blocks and can hold several languages. Every reader gets their own language, or the default one if it
is missing. The preview on the right shows an invented contact and your real products. *Send a test* sends the saved
version to you. While the test mode is on, your address has to be in `test_recipients`.

Unsubscribe link, postal address and the reason for the mail are added at the bottom automatically.

## Segments and lists

A **segment** is a set of rules, for example "bought coffee, but nothing in the last 90 days". It is worked out anew each
time it is used. Inside of a group, rules are joined with *or* or *and*. The number at the top changes while you edit.

A **list** only grows when somebody is added, by a signup form or a flow. Being on a list is no consent. Who may be mailed
is always checked separately.

## Campaigns

1. Choose who gets it and who does not.
2. Choose the mail, and a second one if you want to test two versions.
3. Release it. The number of recipients is shown before, and if it grows a lot until you confirm, nothing is sent.

For a test, both versions go to a part of the recipients. After the waiting time the better one goes to the rest. The
report says whether the difference is more than chance.

## Flows

A flow starts with an event, when a contact enters a segment, or on a date such as a birthday. After that come steps:
send a mail, wait, split, set a property, change a list. Five ready-made ones are included and start as drafts.

- Only things that happen after switching on start a flow. Old orders do not.
- *Ends early when* takes contacts out, for example once they ordered.
- *Pause* lets contacts wait where they are. *Stop* takes everybody out.
- You can change a live flow. Contacts continue at the step after the one they are at.

## Signup forms

A form is a popup or stands inside of a page. *Put it into the shop* shows the line for the theme, and every form also has
an own page. A signup counts after the click in the confirmation mail. The exact wording is stored as a proof.

## Coupons

Create single-use codes in the shop and paste them into a pool. `{{ coupon.WELCOME10 }}` in a mail then takes one per
contact, and a contact always gets the same one. If the pool is empty, the mail is not sent instead of leaving with a
hole. The overview of pools shows how many are left.

## Stop everything

*Settings → Stop all sending* works at once. The tool also stops itself when too many mails bounce or are reported as
spam. Only an administrator can continue.
