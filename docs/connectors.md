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

## Shopify

```toml
[connector]
type = "shopify"

[connector.options]
domain = "example.myshopify.com"
```

`api_version` is optional. The connector only reads and never changes anything in the shop.

Create an app for your shop in the Shopify Dev Dashboard, install it and put its credentials into `.env`:

```
EMAIL_MARKETING_SHOPIFY_CLIENT_ID=
EMAIL_MARKETING_SHOPIFY_CLIENT_SECRET=
```

A custom app that was created earlier in the Shopify admin has a fixed token instead. It goes into `EMAIL_MARKETING_SHOPIFY_TOKEN` and then the other two are not needed.

The app needs the access scopes `read_customers`, `read_orders` and `read_products`. Without `read_all_orders`, Shopify only hands out the orders of the last 60 days.

How consent is taken over:

| Shopify | Here |
|---|---|
| `SUBSCRIBED` | Signup, confirmed only if Shopify says `CONFIRMED_OPT_IN` |
| `PENDING` | Signup that still has to be confirmed |
| `UNSUBSCRIBED` | Withdrawal |
| `NOT_SUBSCRIBED` | Nothing, there is no consent |
| `INVALID` | Address goes to the suppression list |

An unknown state stops the import. Test orders are left out.

Optional: webhooks make new orders and checkouts arrive within seconds. In the app, subscribe the topics `orders/create`, `orders/updated`, `checkouts/create`, `checkouts/update` and `customers/update` to `https://mail.example.com/hooks/shop`. They are signed with the client secret.

With `sync.write_consent = true`, signups and withdrawals are written back to Shopify. This also needs the scope `write_customers`.

## Adding a shop system

1. Create a module in `src/email_marketing/connectors` with a class that inherits from `Connector` and a function `create(options)`.
2. Override what the shop can deliver. Whatever is missing stays empty.
3. Add the name and the module to `CONNECTORS`.

Rules for every connector:

- **Consent is never guessed.** If the shop knows of none, `consent` stays `None`. An order is not a consent.
- **Errors stop the run.** Raise a `ConnectorError` instead of returning part of the data. The next run then starts from the old time again.
- **No personal data in error messages**, and no credentials.
- Times need a time zone.
