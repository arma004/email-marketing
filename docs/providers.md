# Mail providers

The tool hands every mail to a delivery provider by SMTP. Any provider works for sending. For four of them, reports about
bounces and spam complaints are understood as well.

| Provider | `provider` | How reports are protected | Good to know |
|---|---|---|---|
| Amazon SES | `ses` | Signature of Amazon, own topic | Cheapest by far, EU regions, starts in a sandbox that Amazon has to lift |
| Mailgun | `mailgun` | Signature of Mailgun | EU region has to be chosen when the account is created |
| Postmark | `postmark` | Secret address | Marketing needs an own "broadcast" stream |
| Brevo | `brevo` | Secret address | Company from the EU |

Compare the current prices and data protection contracts on the pages of the providers. You need a contract for data
processing with the one you choose (Art. 28 GDPR).

## Settings

```toml
[mail]
transport = "smtp"
host = "smtp.example.com"
port = 587
security = "starttls"
username = "..."
provider = "ses"
```

The password goes into `.env` as `EMAIL_MARKETING_SMTP_PASSWORD`.

**Switch off the click and open tracking of the provider.** The tool counts clicks itself, and a second rewriting of
links breaks the unsubscribe button of mail programs.

## Reports

Create a long random value with `email-marketing secret` and save it as `EMAIL_MARKETING_WEBHOOK_SECRET`. The address for
the provider is then:

```
https://mail.example.com/hooks/mail/<EMAIL_MARKETING_WEBHOOK_SECRET>
```

- **Amazon SES:** create an SNS topic, let the identity publish bounces and complaints to it, subscribe the address above
  and save the ARN of the topic as `EMAIL_MARKETING_SES_TOPIC_ARN`. The subscription is confirmed on its own.
- **Mailgun:** add webhooks for *permanent failure* and *spam complaints*, and save the signing key as
  `EMAIL_MARKETING_MAILGUN_SIGNING_KEY`.
- **Postmark:** add a webhook for *bounce* and *spam complaint* in the broadcast stream.
- **Brevo:** add a webhook for *hard bounce*, *invalid email* and *spam*.

An address that does not exist, or whose owner reported spam, is blocked for good, also against later imports.
