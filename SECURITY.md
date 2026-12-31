# Security

This tool stores personal data, so reports are very welcome.

## Report a problem

Please do not open a public issue. Use **Security → Report a vulnerability** in this repository. Describe what an attacker needs, what they get, and how to repeat it with the demo data. Please never include data of real people.

## Supported versions

Fixes go into `main`. Update as described in the [installation guide](docs/installation.md).

## Tips for running the tool

- Keep `/admin` closed for the internet and open it through a tunnel, or at least use the second factor
- Run the web server and the worker with an account that can only read the program and write to `media`, `outbox` and `logs`
- Give the tool its own database and its own database user
- Install the updates of the operating system, the proxy and the Python packages
