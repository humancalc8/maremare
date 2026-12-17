# K8 Retail POS — General Shop Edition

This edition adapts the supplied K8 POS for a mixed general-merchandise shop.

## Design
- Graphite management navigation with clean light surfaces and a restrained lime accent.
- Dark graphite cashier header with high-contrast checkout controls.
- Existing light/dark theme switch is retained.
- Existing routes, templates, permissions and business workflows are preserved.

## Product setup
Create product categories that match the shop, for example:
- Groceries & beverages
- Household & cleaning
- Personal care & cosmetics
- Electronics & accessories
- Clothing & footwear
- Wines & spirits
- Stationery & general merchandise

Products can use the existing SKU/barcode, base-unit, cost, selling-price, wholesale-price,
category, brand, supplier, shelf and stock fields. Use sensible base units such as piece,
pack, box, kg, litre, bottle or can. Bottle measures remain available for shops that need them;
they are not required for ordinary products.

## Existing operational controls retained
- Till and cashier shifts, role/permission controls and supervisor authorization.
- Barcode/product lookup and checkout, held sales, receipts, refunds and void controls.
- Goods receiving and stock movements with immutable movement history.
- Batch/lot cost tracking and expiry dates where applicable.
- Sales, cash-up, reconciliation, expenses and profit reporting.
- Stock adjustments and approval/audit trails.
- Backups, sync tools, printer configuration and K8 Intelligence integration.

## Important deployment note
This is a UI and general-retail presentation adaptation, not a replacement of the underlying
accounting or stock-control engine. Existing bottle/measure workflows remain for compatibility.
Before using it for live trading, run the installation manual and UAT checklist, configure the
shop profile, tax/payment settings, users, permissions, tills, printers and backup destination,
then test a receiving, sale, refund, stock adjustment and cash-up.

## Local start (Windows PowerShell)
```powershell
cd "C:\path\to\K8_General_Retail_POS"
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser
python manage.py runserver
```

Use the existing installation and deployment manuals in `docs/` for production deployment.

## XP-Q80B automatic cash drawer

Cash-containing checkouts now enqueue an automatic ESC/POS drawer pulse after the sale has been committed. Split-tender sales trigger the drawer only when a CASH payment part exists; M-PESA-only sales do not. The existing receipt-printer worker/paired till agent sends the pulse. See `docs/XP_Q80B_AUTO_DRAWER_SETUP.md` for physical setup, configuration, and a hardware test command.
