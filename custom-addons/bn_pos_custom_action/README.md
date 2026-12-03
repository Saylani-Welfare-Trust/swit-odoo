# POS Custom Action (`bn_pos_custom_action`)

Adds one **Actions** button to the Point of Sale product screen. It opens a
popup that other modules fill with their own buttons (Donation Box,
Welfare, Microfinance, Medical Equipment, Direct Deposit, Advance
Donation ...). Write the POS integration once here, and every feature
module reuses it.

**Depends on:** `point_of_sale`, `bn_analytic_account_customization`

## What it provides

| Piece | Purpose |
| --- | --- |
| `ActionButton` / `ActionScreen` (OWL) | The **Actions** button and its popup. Feature modules patch `ActionScreen` to add buttons |
| `ProvisionalPopup` | Shared popup for provisional orders: donor and amount. Each program adds its own rows and confirm (Home Service: address, service charges; Direct Deposit: reference, bank, request no.; Medical Equipment / Microfinance: request no.) |
| `ReceivingPopup` | Shared popup to settle a record by its number; each program looks up its own record (Home Service, Medical Equipment, Qurbani, Microfinance, Welfare, Sadqa e Jariya) |
| `Order` patch | Sends `source_document`, `receive_voucher`, `pos_order_seq` and `extra_data` (one key per program) to the server |
| `pos.order` fields | Same fields stored on the order |
| `pos.session.analytic_account_id` | Session branch, taken from the cashier's employee analytic account |
| Company > Product Configuration page | Empty page; each program adds the product it uses (Home Service, Medical Equipment, Welfare, Donation Box, Microfinance, Qurbani) |
| Program hooks | `ProvisionalPopup.confirmProgram` / `hasProgramBody` and `ReceivingPopup.confirmProgram` / `addExtraOrderData` / `_closeConfirmed`: each program handles its own `action_type` in its own module; nothing of a program is coded here |
| `pos.config` counter | Counter of the DN #; the receipt number is given by the server per Branch and counter, restarting every year |
| Refund / reprint overrides | Templates of the standard buttons adjusted |

## Process flow

```mermaid
flowchart TD
    A([Cashier on Product Screen]) -->|Actions| B[ActionScreen popup]
    B --> C{Buttons shown by user group}
    C -->|bn_donation_box / bn_rider_shift| DB[Donation Box]
    C -->|other feature modules| OT[Welfare · Microfinance · Medical ·<br/>Direct Deposit · Advance Donation]
    DB --> O[Order lines + order.extra_data]
    OT --> O
    O --> P[Payment Screen]
    P --> N[Receipt number = POS counter<br/>restarts each year]
    N --> S[Order sent to server with<br/>custom fields and extra_data]
```

Each button is shown only to users in that feature's POS group. The
groups are checked with `user.hasGroup(...)` when the button loads. If a
feature module is not installed, its button stays hidden.

## Configuration

- *Point of Sale > Configuration > Settings*: **Counter** (starting receipt
  number for the POS).
- *Settings > Companies*: fill in the product names used by each POS
  feature.
