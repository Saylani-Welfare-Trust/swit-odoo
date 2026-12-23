# Access Right (`bn_access_right`)

Small, central adjustments to access rights of standard Odoo apps, so they
are not scattered across feature modules.

**Depends on:** contacts, base_install_request, hr_attendance, spreadsheet_dashboard, account, hr_expense, stock, point_of_sale, purchase, sale, mrp

## What it changes

| Item | Change |
| --- | --- |
| *Attendances / Officer* group | Moved to the *Human Resources / Attendances* category so it shows with the other HR rights |
| *Employees* root menu | Visible only to *Employees / Officer* and *Employees / Administrator*. Normal users no longer see the HR app |
| App menus | Apps, Contacts, Dashboards, Accounting, Expenses, Inventory (and its Reporting), Manufacturing, Sales, **Point of Sale**, **Purchase** and **Attendances** open only for their own *Menu* group. A role such as *Point of Sale / User* no longer shows the app by itself. Purchase Audit keeps the Purchase menu |
| Master data | Products, product categories, attributes and units of measure are read-only for the app managers; only *Inventory Product* creates or changes them. Contacts, contact tags and bank accounts: only *Contact MDC*. A tag is also a Profile Management profile type, so creating one also needs *Profile Management / Manager* |
| Update from 17.0.1.1.x | Users who saw Point of Sale, Purchase or Attendances get its *Menu* group, so nobody loses an app |

## Flow

```mermaid
flowchart LR
    U([User opens Odoo]) --> G{In Employees Officer<br/>or Administrator?}
    G -->|Yes| H[Employees menu visible]
    G -->|No| N[Employees menu hidden]
```

Add further standard-app access adjustments here.
