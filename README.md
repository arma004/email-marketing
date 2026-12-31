# Email Marketing

Self-hosted email marketing for any online shop: contacts, segments, campaigns and automated flows. The feature set is inspired by Klaviyo.

![Overview of the administration](docs/images/overview.png)

| | |
|---|---|
| [🚀 Installation](docs/installation.md) | From the sample shop to the first real mail |
| [📖 Usage guide](docs/usage.md) | Mails, segments, campaigns, flows and forms |
| [📬 Sending](docs/sending.md) | The way of a mail, limits and safety |
| [✉️ Mail providers](docs/providers.md) | Settings and bounce reports |
| [🔒 Privacy and security](docs/privacy.md) | What is stored, for how long, and how it is protected |
| [🚚 Move from Klaviyo](docs/klaviyo.md) | Import and checklist for the switch |
| [🔌 Connectors](docs/connectors.md) | How a shop system is attached |
| [⌨️ API and commands](docs/api.md) | Command line, events from other programs, monitoring |
| [🗄️ Database](docs/database.md) | Tables, and the rule for who may be mailed |
| [🧠 Technical decisions](docs/decisions.md) | What was decided, and why |
| [🗺️ Roadmap](docs/roadmap.md) | Six steps, from the first contact to the move from Klaviyo |

## Description

Tools like Klaviyo charge by the number of contacts, so a growing list costs more even when it is rarely mailed. This project keeps contacts, consent and mail history in the shop's own database and pays a delivery provider only for mails that are sent.

The tool is not tied to a certain shop. Everything that differs between shops, such as name, sender, design, languages and limits, is a setting of the installation. Shop systems are attached through connectors, and Shopify is the first one.

What it does:

- welcome new subscribers after a confirmed signup
- remind people of an abandoned checkout
- ask for a review at the right time after a purchase
- send a newsletter to a chosen group, for example everyone who bought a certain product
- show how much revenue each mail brought in
- take over contacts, consent, history, templates, segments and flows from an existing Klaviyo account

Order confirmations and other service mails stay outside this project. They must arrive even when marketing is stopped.

## Quick start

With Python 3.10 or newer and MariaDB 10.4 or newer, and a database as described in [installation](docs/installation.md):

```sh
pip install -e .
cp settings.example.toml settings.toml && cp .env.example .env   # then fill in the database
email-marketing secret                    # copy it into .env as EMAIL_MARKETING_SECRET_KEY
email-marketing migrate && email-marketing sync && email-marketing demo
email-marketing user you@example.com      # prints your invitation link
email-marketing web
```

This uses an invented shop, and no mail leaves your computer.

![Editor for mails with preview](docs/images/mail.png)

## Technologies used

Python with Flask, Jinja and Waitress, MariaDB, plain HTML and JavaScript. Shopify Admin API for the first connector, SMTP for sending.

## Project structure

```
src/email_marketing/
├── connectors/     shop systems: sample shop, Shopify
├── klaviyo/        import of an existing account
├── migrations/     the tables
├── web/            pages for readers and the administration
├── segments.py     rules into SQL
├── campaigns.py    newsletters and A/B tests
├── flows.py        automated series
├── queue.py        the last check before a mail leaves
└── worker.py       runs everything in the background
tests/
docs/
```

## Contributing

1. Open an issue first, or pick one from the [milestones](https://github.com/arma004/email-marketing/milestones).
2. Create a branch from `main`: `<type>-#<issue-id>`, for example `feature-#3-database-schema`.
3. Write commits as `<type>-#<issue-id>: <summary>`, for example `feature-#3: add contact table`.
4. Name files with underscores (`send_queue.py`), and git names such as branches and labels with hyphens.
5. Add an entry to the [CHANGELOG](CHANGELOG.md) and open a pull request.

This repository is public and holds the general tool only. Settings, texts and flows of a certain shop stay with its installation. Never commit credentials, mail addresses or any other customer data, not even in tests.

## License

[MIT](LICENSE)
