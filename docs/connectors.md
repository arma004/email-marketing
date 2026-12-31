# Connectors

The tool knows no shop system. A connector translates the data of one into the classes in [`connectors/__init__.py`](../src/email_marketing/connectors/__init__.py): customers with their consent, products, orders, checkouts and events. Which one is used, and its options, is set in `settings.toml`:

```toml
[connector]
type = "sample"

[connector.options]
customers = 50
```

## Sample

An invented shop for tests and for trying the tool out. All addresses end in `example.com`. The option `customers` sets the size, and the same size always gives the same data.

## Adding a shop system

1. Create a module in `src/email_marketing/connectors` with a class that inherits from `Connector` and a function `create(options)`.
2. Override what the shop can deliver. Whatever is missing stays empty.
3. Add the name and the module to `CONNECTORS`.

Rules for every connector:

- **Consent is never guessed.** If the shop knows of none, `consent` stays `None`. An order is not a consent.
- **Errors stop the run.** Raise a `ConnectorError` instead of returning part of the data. The next run then starts from the old time again.
- **No personal data in error messages**, and no credentials.
- Times need a time zone.
