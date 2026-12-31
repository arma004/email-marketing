# Email Marketing

Self-hosted email marketing for any online shop: contacts, segments, campaigns and automated flows. The feature set is inspired by Klaviyo.

> **Status: under construction.** The foundation is being built, no mail is sent yet. The [roadmap](docs/roadmap.md) shows what comes next.

| | |
|---|---|
| [🗺️ Roadmap](docs/roadmap.md) | Six steps, from the first contact to the move from Klaviyo |
| [🚀 Installation](docs/installation.md) | Requirements, setup and settings |
| [🔌 Connectors](docs/connectors.md) | How a shop system is attached |
| [🗄️ Database](docs/database.md) | Tables, and the rule for who may be mailed |
| [🧠 Technical decisions](docs/decisions.md) | What is decided, what is still open, and why |

## Description

Tools like Klaviyo charge by the number of contacts, so a growing list costs more even when it is rarely mailed. This project keeps contacts, consent and mail history in the shop's own database and pays a delivery provider only for mails that are sent.

The tool is not tied to a certain shop. Everything that differs between shops, such as name, sender, design, languages and limits, is a setting of the installation. Shop systems are attached through connectors, and Shopify is the first one.

What it is meant to do:

- welcome new subscribers after a confirmed signup
- remind people of an abandoned checkout
- ask for a review at the right time after a purchase
- send a newsletter to a chosen group, for example everyone who bought a certain product
- show how much revenue each mail brought in
- take over contacts, consent, history, templates, segments and flows from an existing Klaviyo account

Order confirmations and other service mails stay outside this project. They must arrive even when marketing is stopped.

## Planned technologies

Python, MariaDB, the Shopify Admin API for the first connector and a mail delivery provider that is [still to be chosen](https://github.com/arma004/email-marketing/issues/8).

## Contributing

1. Open an issue first, or pick one from the [milestones](https://github.com/arma004/email-marketing/milestones).
2. Create a branch from `main`: `<type>-#<issue-id>`, for example `feature-#3-database-schema`.
3. Write commits as `<type>-#<issue-id>: <summary>`, for example `feature-#3: add contact table`.
4. Name files with underscores (`send_queue.py`), and git names such as branches and labels with hyphens.
5. Add an entry to the [CHANGELOG](CHANGELOG.md) and open a pull request.

This repository is public and holds the general tool only. Settings, texts and flows of a certain shop stay with its installation. Never commit credentials, mail addresses or any other customer data, not even in tests.

## License

[MIT](LICENSE)
