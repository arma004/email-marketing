# Installation

> The tool is being built. So far it creates its database, it does not send mail.

## Requirements

- Python 3.10 or newer
- MariaDB 10.4 or newer

## Steps

```sh
git clone https://github.com/arma004/email-marketing.git
cd email-marketing
python3 -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
cp settings.example.toml settings.toml
cp .env.example .env
```

Adapt `settings.toml` to your shop and put the password of the database user into `.env`. Git ignores both files.

Create the database and its user, as an administrator of MariaDB:

```sql
CREATE DATABASE email_marketing CHARACTER SET utf8mb4;
CREATE USER 'email_marketing'@'localhost' IDENTIFIED BY 'a long random password';
GRANT ALL PRIVILEGES ON email_marketing.* TO 'email_marketing'@'localhost';
```

Then create the tables and check everything:

```sh
email-marketing migrate
email-marketing check
email-marketing sync
email-marketing stats
```

`sync` copies customers, orders, products and checkouts from the shop. With the example settings this is an invented shop with 50 customers. Later runs only read what changed, `sync --full` reads everything again.

## Settings

Every setting is explained in [settings.example.toml](../settings.example.toml). Unknown names are reported as errors, so a typing mistake never goes unnoticed. Without an own value, the safe one applies: test mode is on and a confirmed signup is required.

Passwords and keys are read from the environment or from `.env` next to `settings.toml`. A variable that already exists in the environment wins.

## Tests

```sh
pip install ruff
ruff check .
python -m unittest discover -s tests
```

Tests that need a database are skipped until you name one. **All its tables are deleted**, so the name has to end in `_test`:

```sh
export TEST_DATABASE_NAME=email_marketing_test TEST_DATABASE_USER=root TEST_DATABASE_PASSWORD=...
```
