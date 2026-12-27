# Membership for Odoo 20 Community

One QR card per guest for entry, points and Point of Sale payment, with the accounting behind it.

![Reception](docs/reception.png)

## How it works

1. **Reception** adds a guest and takes a deposit. The guest gets a card with a unique QR code.
2. **The entrance** scans the card. Green means enter, red means stop.
3. **The Point of Sale** scans the same card and the guest pays with points.
4. **Reports and accounting** update by themselves.

The QR code never changes. The points behind it do.

### The three wallets

| Wallet | Guest pays | Guest gets | Rule |
|---|---|---|---|
| Black Card | 10,000 | 15,000 points | 3 visits, up to 5,000 points on each |
| Ascend | 500,000 for 1, 3 or 5 years | 50,000 points | Extra doors and POS discounts |
| Regular Wallet | Any amount | 1 taka = 1 point | No limits |

After the third Black Card visit, an Ascend membership is prepared automatically. It starts when the guest pays for it, with 5,000 extra points. Every number can be changed in **Configuration > Plans and Rules**.

| Entrance | Point of Sale | Guest's phone |
|---|---|---|
| ![Entrance](docs/entrance.png) | ![Point of Sale](docs/point-of-sale.png) | ![Guest card](docs/guest-card.png) |

## Accounting

| Event | Debit | Credit |
|---|---|---|
| Black Card deposit | Cash 10,000 + Free Points Given 5,000 | Black Card Points 15,000 |
| Regular deposit | Cash | Regular Wallet |
| Ascend payment | Cash 500,000 | Ascend Points 50,000 + Fees Not Yet Earned 450,000 |
| Closing a POS session | The wallet's points account | POS receivable |
| Each month of membership | Fees Not Yet Earned | Membership Income |
| Points that expire | The wallet's points account | Expired Points Income |

## Code guide

| File | What it does |
|---|---|
| `models/membership_plan.py` | The rules a manager can change |
| `models/membership_member.py` | The guest, balances, visit limits and entry rules |
| `models/membership_move.py` | The points ledger; a balance is the sum of its lines |
| `models/membership_deposit.py` | Takes a payment: points and journal entry in one transaction |
| `models/membership_subscription.py` | Ascend: activation, monthly income, expiry |
| `models/membership_card.py` | Draws the card; the line pattern is calculated from the guest's code |
| `models/pos.py` | Takes points when a POS order is paid, with a row lock against double spending |
| `static/src/backend` | Reception and entrance screens (Owl) |
| `static/src/pos` | Point of Sale scan and payment (Owl) |

## Install

1. Copy the `membership` folder into your Odoo 20 addons path and restart Odoo.
2. Choose a chart of accounts for the company.
3. Install **Membership** from Apps.
4. Open **Configuration > Settings** and press **Run Setup** after adding a new Point of Sale.

## Tests

```bash
odoo -d test_db -i membership --test-tags /membership --stop-after-init
```

They cover visit limits, refunds, double charging, expiry, access rights, and that the accounts always equal the points in the wallets.

## Known limits

- Points belong to one company.
- Paying with points needs an internet connection.
- The member discount is applied by the POS screen and is not checked again by the server.

## Credits

Built with the help of an AI assistant (Claude). Licensed under LGPL-3.
