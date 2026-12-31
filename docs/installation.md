# Installation

> The tool is being built. So far it checks its settings, it does not send mail.

## Requirements

- Python 3.10 or newer
- Later also a MariaDB database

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

```sh
email-marketing check
```

## Settings

Every setting is explained in [settings.example.toml](../settings.example.toml). Unknown names are reported as errors, so a typing mistake never goes unnoticed. Without an own value, the safe one applies: test mode is on and a confirmed signup is required.

Passwords and keys are read from the environment or from `.env` next to `settings.toml`. A variable that already exists in the environment wins.

## Tests

```sh
pip install ruff
ruff check .
python -m unittest discover -s tests
```
