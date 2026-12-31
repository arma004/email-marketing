# Installation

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
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES ON email_marketing.* TO 'email_marketing'@'localhost';
```

Then create the tables and check everything:

```sh
email-marketing secret      # copy the output into .env as EMAIL_MARKETING_SECRET_KEY
email-marketing migrate
email-marketing check
email-marketing sync
email-marketing stats
```

`sync` copies customers, orders, products and checkouts from the shop. With the example settings this is an invented shop with 50 customers. Later runs only read what changed, `sync --full` reads everything again.

Try the sample shop before you connect a real one. `demo` invents three months of campaigns, flows and results:

```sh
email-marketing demo
email-marketing user you@example.com      # prints a link, choose your password there
email-marketing web                       # http://localhost:8025/admin
email-marketing worker                    # in a second terminal
```

With `transport = "file"` every mail is written into the folder `outbox` instead of being sent.

## Settings

Every setting is explained in [settings.example.toml](../settings.example.toml). Unknown names are reported as errors, so a typing mistake never goes unnoticed. Without an own value, the safe one applies: test mode is on and a confirmed signup is required.

Passwords and keys are read from the environment or from `.env` next to `settings.toml`. A variable that already exists in the environment wins.

## Going live

Two programs have to run all the time: `web` shows the pages, `worker` reads the shop, moves contacts through the flows
and sends. Start the worker only once per database, a second one refuses to work.

On Linux, one systemd unit per program does it (`email-marketing-worker.service` looks the same with `worker`):

```ini
[Unit]
Description=Email marketing, web pages
After=network.target mariadb.service

[Service]
User=email-marketing
WorkingDirectory=/opt/email-marketing
ExecStart=/opt/email-marketing/.venv/bin/email-marketing web
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

On Windows, create two tasks that start with the computer, run whether a user is logged on or not, and are repeated
every few minutes without starting a second instance.

### Address and encryption

Readers need to reach the unsubscribe page, so real mails are refused until `web.public_url` begins with `https://`.
Put a web server in front, keep `host = "127.0.0.1"` and set `behind_proxy = true`. With Caddy:

```
mail.example.com {
    @closed path /admin /admin/*
    respond @closed 404
    reverse_proxy 127.0.0.1:8025
}
```

The two lines with `@closed` keep the administration off the internet. It is then reached through a tunnel, for example
`ssh -L 8025:127.0.0.1:8025 server` and `http://localhost:8025/admin`. Leave them out if you want to open it for
everybody, but then switch on the second factor for every login.

### Checklist before the first real mail

1. Choose a [provider](providers.md), set `[mail]` and put the password into `.env`.
2. Create the DNS records that the provider shows (SPF, DKIM) and one for DMARC. Use an own subdomain for marketing, so
   that order confirmations keep their reputation.
3. Set up the bounce reports of the provider, see [providers](providers.md).
4. Open **Settings → Ready to send?** in the administration and check that everything is fine.
5. Send tests while `test_mode` is still on. Then switch it off with low limits, for example 50 per hour, and raise them
   over some weeks. New senders who start with thousands of mails end up in the spam folder.

### Backup and updates

Save the database, `settings.toml`, `.env` and the folder `media` every day, in a place outside of the server. Without
`EMAIL_MARKETING_SECRET_KEY`, unsubscribe links in old mails stop working and logins need a new second factor.

```sh
git pull
pip install -e .
email-marketing migrate
# then restart both programs
```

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
