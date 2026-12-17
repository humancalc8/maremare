# Mali-Mali requirements integration notes

This update is based on the two Mali-Mali POS specifications supplied with the project.

## Implemented in this update

- Automatic cash-drawer kick job after a completed sale containing a CASH payment.
- Split Cash + M-PESA checkout opens the drawer only when the cash portion is greater than zero (represented by a CASH payment row).
- M-PESA-only checkout does not open the cash drawer.
- Drawer jobs use the existing print queue, Windows receipt worker or paired local till printer agent.
- Automatic drawer-kick request is written to the audit log.
- XP-Q80B ESC/POS pulse defaults to drawer connector pin 2, 50 ms ON / 500 ms OFF; pin 5 and pulse timing can be configured.
- A printer drawer test command and hardware setup guide are included.

## Existing project features retained

The supplied project already contained cashier/manager permissions, held carts, supervisor-approved voids and price/discount exceptions, official M-PESA transaction matching, split payments, receiving approval, stock movement history, cash-up, expenses, reconciliation, printer-agent support and receipt printing. Those systems have been retained.

## Not yet complete from the full specifications

The full two-document scope is larger than the automatic drawer update. The following still require dedicated implementation and acceptance testing before they can be described as complete: the four stock tracking modes (`EXACT_PIECE`, `VARIANT_SIZE`, `BOX_PLUS_OPEN`, `PRICE_POOL`); mobile blind shelf audits and scheduled micro-audits; opening/closing randomized three-item counts; shelf/jar QR audit routing; day-one quick-add onboarding; internal barcode label printing for every new tracking mode; damage photo evidence; reseller/layaway/customer Deni workflows; wholesale cost-hike alerts; and automated owner WhatsApp/SMS summaries. Existing generic stock receiving and adjustment functions are not a substitute for these category-specific workflows.

## Deployment caution

The drawer pulse is queued, not proof of a physical drawer opening. Confirm that the XP-Q80B has a compatible printer-driven drawer connected to its DK port and perform the hardware test in `docs/XP_Q80B_AUTO_DRAWER_SETUP.md`. Django automated tests could not be run in the build environment; Python compilation checks passed. Run the project's test suite and a real XP-Q80B + drawer test on the shop PC before live trading.
