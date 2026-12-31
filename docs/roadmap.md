# Roadmap

The steps build on each other. Each one is a [milestone](https://github.com/arma004/email-marketing/milestones), and the issues hold the details and acceptance criteria. All six steps are built. New wishes start as an issue.

## 1. Contacts and consent

Know who may be mailed, and prove it.

- Make every installation configurable ([#25](https://github.com/arma004/email-marketing/issues/25))
- Create the database schema ([#3](https://github.com/arma004/email-marketing/issues/3))
- Define the connector interface for shop systems ([#26](https://github.com/arma004/email-marketing/issues/26))
- Add the Shopify connector ([#4](https://github.com/arma004/email-marketing/issues/4))
- Add a signup form with double opt-in ([#5](https://github.com/arma004/email-marketing/issues/5))
- Add one-click unsubscribe and a suppression list ([#6](https://github.com/arma004/email-marketing/issues/6))
- Export and delete the data of one person ([#7](https://github.com/arma004/email-marketing/issues/7))

## 2. Sending

Get mail delivered safely, without sending anything twice.

- Choose the mail delivery provider ([#8](https://github.com/arma004/email-marketing/issues/8))
- Build the send queue with safety limits ([#9](https://github.com/arma004/email-marketing/issues/9))
- Add mail templates with preview ([#10](https://github.com/arma004/email-marketing/issues/10))
- Process bounces and spam complaints ([#11](https://github.com/arma004/email-marketing/issues/11))
- Write the installation and update guide ([#27](https://github.com/arma004/email-marketing/issues/27))

## 3. Campaigns

Send a newsletter to a chosen group.

- Build segments from contacts and orders ([#12](https://github.com/arma004/email-marketing/issues/12))
- Send and schedule campaigns ([#13](https://github.com/arma004/email-marketing/issues/13))
- Build the web interface ([#14](https://github.com/arma004/email-marketing/issues/14))

## 4. Flows

Send mail automatically when something happens in the shop.

- Receive shop events ([#15](https://github.com/arma004/email-marketing/issues/15))
- Build the flow engine ([#16](https://github.com/arma004/email-marketing/issues/16))
- Add the welcome flow ([#17](https://github.com/arma004/email-marketing/issues/17))
- Add the abandoned checkout flow ([#18](https://github.com/arma004/email-marketing/issues/18))
- Add the after-purchase and win-back flows ([#19](https://github.com/arma004/email-marketing/issues/19))

## 5. Reporting

See what a mail brought in.

- Measure clicks, opens and unsubscribes ([#20](https://github.com/arma004/email-marketing/issues/20))
- Attribute revenue to mails ([#21](https://github.com/arma004/email-marketing/issues/21))
- Add A/B tests ([#22](https://github.com/arma004/email-marketing/issues/22))

## 6. Moving

Take over everything from a previous tool, see the [guide](moving.md).

- Import contacts, consent and suppressions from a previous tool ([#28](https://github.com/arma004/email-marketing/issues/28))
- Import events and mail history from a previous tool ([#29](https://github.com/arma004/email-marketing/issues/29))
- Import templates and campaigns from a previous tool ([#30](https://github.com/arma004/email-marketing/issues/30))
- Import segments and flows from a previous tool ([#31](https://github.com/arma004/email-marketing/issues/31))
- Write the checklist for the switch ([#32](https://github.com/arma004/email-marketing/issues/32))

## Not planned

- SMS and push messages
- Bought or collected address lists
- An own mail server: delivery needs a reputation that a single server does not have
- Several shops in one installation
