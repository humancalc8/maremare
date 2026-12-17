# Xprinter XP-Q80B automatic cash-drawer setup

The POS now queues a drawer-kick job automatically after a completed sale that contains a CASH payment. An M-PESA-only sale does not open the cash drawer. The job is sent by the existing Windows receipt-printer worker or the paired till printer agent; the cashier does not need to press the manual drawer button.

## Physical connection

1. Use a printer-driven cash drawer with an RJ11/RJ12 drawer cable.
2. Switch the XP-Q80B off before connecting the drawer cable.
3. Plug the drawer cable into the XP-Q80B socket marked `DK`, `Drawer` or `Cash Drawer` (not the Ethernet/LAN socket).
4. Power the printer and make sure the drawer key/lock is in its normal electronic-operation position.
5. Install the official Xprinter Windows driver and print a Windows test page.

The printer's drawer output is a low-voltage kick output; do not connect the drawer to a telephone line or external mains power.

## Configure the POS

1. Open the POS management area and go to **Receipt settings**.
2. Set the installed Windows printer name exactly as it appears in Windows, for example `XP-Q80B` or `Xprinter XP-Q80B`.
3. Save settings and make sure the receipt-printer worker is running. For a local development install, use the project's existing `print_receipts --loop` worker command. For a paired remote till, keep the local receipt agent running on the till PC.
4. Keep the XP-Q80B connected to the same Windows PC as the printer worker/agent.

## Test the drawer before live sales

From the project virtual environment, run:

```powershell
WinesPOSAdmin.exe printers --drawer-test "XP-Q80B"
```

Replace the name with the exact Windows printer name. This sends an ESC/POS `ESC p` pulse to drawer connector pin 2. The default pulse is 50 ms ON / 500 ms OFF.

If the drawer does not open, check the cable, key lock and Windows printer name first. Some drawer cables use pin 5 instead of pin 2. In that case, set these environment variables for the printer worker/agent and restart it:

```text
WINESPOS_DRAWER_PIN=5
WINESPOS_DRAWER_ON_MS=50
WINESPOS_DRAWER_OFF_MS=500
```

The default is pin 2. Supported pulse timings are even values from 2 to 510 ms. Do not repeatedly send test pulses if the drawer does not respond; check the physical connection and drawer compatibility.

## Automatic sale behavior

- Cash sale: a drawer job is queued after the sale/payment has been committed.
- Split Cash + M-PESA sale: a drawer job is queued because cash was received.
- M-PESA-only sale: no drawer job is queued.
- Manual drawer opening remains permission-controlled and audited.
- A printer/agent outage does not cancel a completed sale; the API response reports that automatic opening could not be queued when no printer route is configured.

A queued job means the POS successfully handed the command to its print queue; it is not proof that the physical drawer latch moved. Confirm operation with the test command and a real hardware test before relying on it at the counter.
