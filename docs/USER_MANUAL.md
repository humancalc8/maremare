# Wines & Spirits POS: User Manual

For the shop owner (manager), supervisors, cashiers and receiving clerks. It describes the program as it is now. Where something is **not built yet** or **depends on a
setting**, it says so. How to install it is in `INSTALLATION_MANUAL.md`.

Keyboard keys are written like **F9**. "Password or PIN" means either one: staff can have a short PIN (4 to 8 digits) for quick sign-in at the till.

---

## 1. Who does what

| Person | Can do (by default) | Cannot do |
|---|---|---|
| **Owner (manager)** | Everything. Needs **no approval** for anything. Also uses the Django admin (settings). Sees profit. | Nothing is blocked. Every action is still written to the audit log under their name. |
| **Supervisor** | Authorizes cashiers to open a till. Approves restricted actions (below). Sees all sales and cash-ups. Closes a till for a cashier who left. Reprints receipts and can open the cash drawer. Sales reports. | Cannot reopen a closed shift, record expenses, see profit, or decide on unused M-PESA payments, unless the owner adds those rights to the role. |
| **Cashier** | Sells (cash and M-PESA), holds and retrieves sales, asks for refunds, sees their own sales, closes their own till. | Cannot remove a scanned item, void a sale, change a price, give a big discount, approve a refund, or reach the manager screens, without a supervisor. |
| **Receiving clerk** | Receives stock from suppliers; sees products and stock. | Cannot change prices or see money screens. |

**Restricted actions** (they need a supervisor or the owner): open the POS for a cashier · remove a scanned item · void a sale · change a price during a sale · a discount above the ordinary limit · refund ·
adjust stock · sell more than the stock the system thinks you have · switch on "unrestricted selling". **Reopening a closed shift** is for the owner (or someone given that right).

The owner can change what each role may do (Django admin > Accounts > Roles). Nobody can approve their own request.

---

## 2. Signing in

**Manager area** (owner, supervisor): open `/app/manager/` on your shop's address, type your username and password or PIN.
**Stock receiving:** `/app/receiving/`. On a Windows PC with the installed program, use the **Manager** or **Stock Receiving** desktop shortcut.

**Till (cashier screen):** open `/app/pos/?till=1` (or `?till=2` for the second till), or use the **POS (Cashier)** shortcut. There are three short steps:

1. **Authorize POS**: a supervisor (or the owner) types their username and password or PIN for this till.
2. **Log in**: the cashier types their username and password or PIN.
3. **Open shift**: the cashier types the **opening cash float** (the money already in the drawer), then **Open shift**.

Notes:

- By default a supervisor must authorize **every** till opening. The owner can change this in **Shop settings > POS opening policy**: (a) supervisor authorizes every login; (b) supervisor authorizes, but the same cashier may log back in while their shift is still open; (c) cashiers open a shift themselves, with no supervisor. Whatever the choice, each till has only one open shift at a time.
- After the supervisor authorizes, the cashier has a few minutes (5 by default) to log in.
- **Signed out after 30 idle minutes** and **locked for 5 minutes after 5 wrong passwords** (these are the defaults; the owner can change them in Django admin > Server settings).
- **Lock the till** with **Ctrl+Alt+L**: it signs the cashier out and puts a Windows PC to sleep. The shift and the sale in progress stay open. After waking, the cashier signs in again.
- **Alt+T** switches the screen between light and dark.

---

## 3. Cashier guide

### 3.1 Keys at the till (press **F1** any time to see them)

| Key | What it does |
|---|---|
| **F1** | Shortcut guide |
| **F2** | Search a product by name |
| **F3** | Go to the scan box (scan or type a code) |
| **F4** | Change the quantity of the chosen line |
| **F5** / **F6** | Hold this sale / retrieve a held sale |
| **F7** | Discount on the chosen line |
| **F8** | Choose how the customer pays |
| **F9** | Complete the sale with cash |
| **F10** | Print the receipt |
| **F11** | Shift summary (and closing the shift) |
| **F12** | Supervisor authorization |
| **Up / Down** | Choose a line in the sale |
| **Delete** | Remove the chosen line (needs a supervisor) |
| **Alt+C** | Customer name |
| **Alt+R** | Refunds |
| **Esc** | Close a window. It **never** approves or skips anything |
| **3\*** then scan | Sell 3 of a product: type `3*`, then scan or type the code |

The owner can change these keys (Shop settings > POS shortcuts). If a change is invalid the standard keys are used, so the till can never be locked out.

### 3.2 Making a sale

1. **Scan** each bottle. Any USB or Bluetooth barcode scanner in its normal "keyboard" mode works. The product and price appear beside the scan box, along with its assigned shelf and current system stock count. If a scan is missed, type the code and press **Enter**, or press **F2** and type part of the name.
2. Fix quantities with **F4**; take a line off with **Delete** (a supervisor must approve).
3. Add the customer's name with **Alt+C** if you want it on the receipt (optional).
4. Take payment (3.3, or section 4 for M-PESA), then **F10** to print the receipt.

Spirits sold by the **measure** (a tot, a double tot, a half bottle) are chosen as a *selling unit* of the product. The system keeps track of opened bottles and the millilitres left in them.
**Card and bank-transfer payments are not available yet** ("next update" on the payment screen).

### 3.3 Paying

- **Cash:** press **F9** (or **F8**, then **1**). Type the cash the customer handed over; the screen shows the **change**. Confirm. The sale is complete.
- **M-PESA:** press **F8**, then choose **M-PESA**. See section 4.
- **Part cash, part M-PESA:** choose one method first for its part; what is left comes back to the payment list for the other method.

A customer's **sale number** is printed on the receipt, along with the customer's name (if given), the cashier, and who authorized the till.

### 3.4 Hold, discount, remove, void

- **Hold (F5)** when a customer steps away; **retrieve (F6)** when they return. A till **cannot be closed** while a sale is on hold or in progress.
- **Discount (F7)** on the chosen line: up to the shop's ordinary limit (5% by default) needs nothing more. A bigger discount, or one that takes the price below the product's minimum, needs a supervisor.
- **Remove a line, void a sale, change a price:** the screen asks for a supervisor (see 3.5).
- **Open cash drawer:** a supervisor or owner can choose **More > Open cash drawer**. Confirming sends the standard ESC/POS pin-2 pulse to the configured receipt printer; the request is recorded in the audit log. It does not create a sale or cash movement.

### 3.5 When the screen asks for a supervisor

A supervisor types their own username and password or PIN in the window that opens (**F12** opens it too). That approval is for **that one action only** and lasts a short time (2 minutes by default). The supervisor cannot approve something they
asked for themselves. Do not tell a supervisor your own password, and do not ask for theirs.

### 3.6 Shift summary (F11)

Shows what the till has taken so far: cash and M-PESA apart. The opening float is not takings.

### 3.7 Closing your till (end of shift)

1. Finish or void every sale. Anything on hold must be completed or voided first.
2. Press **F11**, then **C** (or the **Close shift** button).
3. **Count the drawer, notes and coins, including the float.** Type how many of each (1,000, 500, 200, 100, 50, 40, 20, 10, 5, 1). The screen **does not show what the drawer should hold**; you count first and the system compares.
4. Write a **reason** if you know why it does not match (optional), and press **Close shift**.
5. You are signed out. A **cash-up slip** shows what you counted against what was expected. The manager sees the difference under **Cash-ups**.

Count carefully: you cannot change a closed shift. Only the owner can reopen one.

---

## 4. Taking M-PESA payments

Cash sales never need any M-PESA setup. For M-PESA the owner must have set up the shop's payment connection once (Installation Manual, step 14); if not, the screen says
*"M-PESA capture is not set up on this shop yet. Ask the manager."*

Press **F8** and choose **M-PESA**. There are two ways to be paid:

**A. The customer pays your Till or Paybill themselves.** They pay the amount; within a few seconds the payment appears in the list on your screen (the last 90 minutes of payments not yet used). Check the **amount and name**, select it, press **Use selected payment (Enter)**.
- Not there yet? Press **Get latest payments**.
- Search by code: type at least 4 characters of the customer's M-PESA code (for example `ABC23D`) and press **Search M-PESA code**.

**B. Send a request to the customer's phone (STK push).** Type the customer's number (for example `0712 345 678`) and the amount in **whole shillings**, then **Send STK push**. The customer enters their PIN on their phone. When the payment arrives, select and use it as above.

Rules to know:

- **A payment can be used only once**, and only on one sale. The same payment arriving twice is recorded once.
- You **cannot use a payment bigger than what is left to pay**. Ask for the exact amount. If a customer paid too much, tell the manager; handling overpayments is not built yet.
- The customer's name appears when Safaricom provides it; otherwise it shows *"Name not provided"*.
- **Do not hand over goods for an SMS or a screenshot.** Wait for the payment to appear on your screen.
- If you see *"That payment was set aside by the manager and cannot be used here"*, ask the manager.
- If the screen says it **could not check the online server**, payments that came in meanwhile will show up when the connection returns.
- A payment nobody uses never disappears: it waits under **Manager > Reconciliation**, where the owner assigns it to a sale or sets it aside, with a reason.

---

## 5. Refunds

**Refunds always go through a supervisor.** A cashier cannot approve their own request.

1. **Alt+R**, then **1 (New refund)**. Find the sale by its receipt number.
2. Choose the items and quantities coming back, give a **reason**, and choose how the customer is paid back: **cash** or **M-PESA**. The request is sent for approval.
3. A **supervisor approves or rejects** it: at the till (**F12**) or on **Manager > Refunds**. When approving, the supervisor says, item by item, whether the goods are **fine to sell again**; only those go back into stock.
4. The customer is **paid back**:
   - **Cash:** handed over **at the till** (**Alt+R**, then **2**). The money leaves that shift's drawer figure.
   - **M-PESA:** the manager sends the money from the business M-PESA, then a supervisor **records the M-PESA code** of that payback. One code closes one refund, and the person who asked for the refund cannot record it.
5. The refund stays **linked to the original sale** and appears on its page under **Tills & sales**. If KRA eTIMS is on, a credit note is prepared too.

**Alt+R, then 2** lists refunds waiting for approval or waiting to be paid back.

---

## 6. Supervisor guide

- **Authorize tills** each morning (step 1 of section 2). Authorize only the person standing in front of you.
- **Approve restricted actions** when a cashier asks (section 3.5): check what is being asked, type **your own** details, never lend them.
- **Refunds:** approve or reject on **Manager > Refunds**, deciding what goes back in stock.
- **Cash-ups:** **Manager > Cash-ups** lists shifts with expected, counted and difference (and a CSV for the accountant). If a cashier left without closing, open that shift on the same page and use **Close this shift**: count the drawer yourself and type the notes and coins (this needs the "close another cashier's shift" right, which Supervisors have).
- **Sales and reprints:** **Manager > Tills & sales** shows every sale. Open one to see its detail and reprint a receipt (a reprint is marked **DUPLICATE**).
- **Stock adjustments:** approve with your own username and password or PIN on the adjustment form.
- **Reconciliation:** you can look at it. Deciding what to do with an unused payment is for the owner by default.

---

## 7. First-time setup of the shop (owner)

Do these once, in this order. The system is set up with the owner account, three roles and two tills already.

1. **Shop details.** Django admin (`/admin/`, same owner login) > **Shop settings**: shop name, address, phone, email, **KRA PIN**, currency, **VAT** (leave off until you are VAT registered; the standard rate is 16%), **POS opening policy** (section 2), and **Receiving requires approval** (if ticked, deliveries wait for a supervisor before stock changes).
   - **Costing method** (weighted average or FIFO): choose it now. **It locks after the first sale** and cannot change after that.
2. **Receipt settings:** paper width (80 mm or 58 mm) and, only for a Windows shop-server PC with its own attached printer, the exact printer name. A cash drawer must be connected to an ESC/POS-compatible receipt printer's drawer port. For a VPS-connected printer, use **Printers & scanners** to generate an installer code, pair the printer-host PC, then assign its discovered queue and scanner mode to one or more tills. Each till can be assigned to only one printer agent. Unassigned devices use their local print dialog.
3. **Staff.** **Manager > Staff**: for each person enter username, first and last name, **Staff role** (Cashier, Supervisor, Receiving Clerk), a **password** (at least 8 characters) and optionally a **POS PIN** (4 to 8 digits). Give everyone **their own** account.
4. **Categories & brands** and **Suppliers** (name, contact, phone, email, address, KRA PIN).
5. **Products.** **Manager > Products > add** (section 8.1).
6. **Opening stock.** Record what is on the shelves now with a stock adjustment of type **Opening stock** (8.2), or receive deliveries (8.3).
7. **Print labels** and stick them on shelves (8.4).
8. **Optional:** M-PESA (Installation Manual, step 14), eTIMS (ask your accountant first), barcode lookup.
9. **Try it:** have a supervisor authorize a till, make a cash sale, print the receipt, close the shift, and look at the cash-up. Then do the same with a test M-PESA payment.

---

## 8. Manager guide: everyday work

### 8.1 Products
**Manager > Products.** For each product: **name, brand, category, SKU** (leave blank to generate one; it can be scanned), **base unit**, **buying cost** and **selling price** (and optionally wholesale price and a **minimum selling price** below which a cashier cannot go without approval), **bottle capacity in ml** (for spirits sold by measure), **tax class**, **re-order level**, **supplier**, **shelf**, a picture, and **active** (untick to stop selling it).
- **Barcodes:** open the product and add the barcode (scan it into the box). A product can have several.
- **Packs:** add a carton or case (name, units per pack, selling price). Scanning a carton barcode sells or receives the right number of bottles.
- **Selling units:** for measures (Tot, Double Tot, Half Bottle).
- **Quick price edits:** users with product and price permissions can select **Edit** beside a listed selling price, save it in place, and continue without opening the product.
- **Bulk actions:** select individual products or **Select this page**. Your selection is kept while paging or filtering; use **Clear selection** when starting a different job. The toolbar offers permitted actions for setting buying or selling prices, setting a gross margin or fixed profit per unit, changing selling prices by a percentage or amount, updating stock, assigning shelves, and changing product status. Bulk operations succeed or fail together.
- A gross margin uses the buying cost and calculates `selling price = buying cost / (1 - margin)`. Products with a zero or missing buying cost are listed as a blocking error; set their buying price before retrying. Prices are rounded to cents.
- Bulk stock updates are recorded as normal stock adjustments and appear in stock history. A supervisor approval may be required for each selected product, as on a single-product adjustment. Delete means deactivate: sales, stock, and audit history are retained.
- If the shop turns on online barcode lookup, an unknown scanned barcode can create an **inactive** product for you to review, price and activate. See `HARDWARE_SCANNER.md`.

### 8.2 Stock
**Manager > Stock** lists every product with its stock and the **stock value at cost**.
- **Adjust stock** (open a product): choose **what happened** (Opening stock, Adjustment, Damaged, Expired, Returned to supplier), the quantity **in single units**, a reason and a reference. Damaged, expired and returned **remove** stock; opening stock **adds**. A supervisor's username and password or PIN is needed on the form (the owner needs none).
- **Stock history** shows every movement for the product, forever.
- **Bottles and measures:** shows sealed, opened and empty bottles and the millilitres left. **Record wastage** (spilled, tasting) in ml, taken from opened bottles first.

### 8.3 Receiving stock
**Manager > Receiving** (or the **Stock Receiving** screen for the clerk): start a delivery, optionally choose the **supplier**, **delivery note**, **invoice** number. Then for each line: **scan the code, or type the product name**, the **pack** (blank = single bottles), **Received OK**, **Damaged**, **Missing**, and the **cost per pack from the invoice** (blank uses the product's expected cost). Finish and print the **Goods Received Note**. If your shop requires approval, a supervisor or the owner approves before the stock is added. Only what was received **OK** is added to stock.

### 8.4 Shelves and labels
**Manager > Shelves** (code, name) and assign products to shelves. **Manager > Labels** prints shelf, barcode and QR labels for the products you choose: scan one at the till to test it.

### 8.5 Sales
**Manager > Tills & sales**: all sales, who sold them, which supervisor authorized the till, the customer, the payments. Open a sale to reprint it or see its refunds.

---

## 9. Money screens

### 9.1 Cash-ups
**Manager > Cash-ups**: for a date range, each shift with **opened, till, cashier, expected, counted, difference**, plus totals over and short, shifts still open, and a **CSV download** for the accountant. Open a shift for its detail and a printable slip.
- **Expected cash = opening float + cash sales − cash refunds handed back − cash paid out of the drawer.** M-PESA, card and bank money are **never** in the drawer and are shown beside the count, not added to it.
- **Reopen a closed shift** (owner only, with a reason, and only while that till has no open shift): the earlier count stays on record as history, and the shift must be counted again when it is closed. The cashier can sign in and carry on meanwhile.
- Do a **spot check:** now and then count a drawer yourself and compare.

### 9.2 Reconciliation (M-PESA)
**Manager > Reconciliation** lists payments Safaricom confirmed that **no sale used**. For each one the owner **assigns it to a sale** or **sets it aside**, with a written reason; every decision is audited, and a decision can be reversed. **Pull now** fetches the latest payments if the shop uses the online relay. Review it every day.

### 9.3 Refunds
**Manager > Refunds**: approve or reject waiting requests. Payback is finished at the till (section 5).

### 9.4 Expenses
**Manager > Expenses** (owner by default): **date, category, amount, what it was for, paid to, receipt/invoice/M-PESA code, paid from**:
- **Cash taken from a till drawer** (you also choose which drawer: this lowers that shift's expected cash),
- **Cash from the safe or office**, **M-PESA (business account)**, or **Bank**.
An expense is **never edited or deleted**. If it is wrong, **void it** (with a reason) and enter it again.

### 9.5 Reports
**Manager > Reports** has three tabs:
- **Sales reports** and **Charts**: what sold, when, and by whom (for supervisors and the owner).
- **Profit & reports** (owner by default), for a period you choose:
  - **Net sales** = sales without VAT, minus refunds.
  - **Cost of goods** = what the stock you actually **sold** cost. It is fixed on each sale, so later price changes do not alter the past.
  - **Gross profit** = net sales − cost of goods.
  - **Net profit** = gross profit − stock losses − expenses − till cash shortages (+ overages).
  - Stock you **bought** is shown separately: it is cash spent on stock still on the shelf, not a cost of this period.
  - There are views **by product** (including measures and millilitres) and **by day**, and expenses **by category**.
Compare one day with your accountant's figures before you rely on it.

---

## 10. Settings and backups

**Django admin** (`/admin/`, the owner) holds the settings:
**Shop settings** · **Receipt settings** · **Server settings** (sign-out time, lock-out, approval time, discount limit, number of tills, backups, sync) · **Payment, tax and lookup integration settings** (M-PESA, eTIMS, barcode lookup; secrets are stored encrypted).

**Manager > Backups:** shows the newest backup; it goes **red** when it is older than 26 hours. **Back up now** and **Check it** are there too. Backups are automatic every night at 23:00. **A backup nobody has checked is only a hope: use Check it now and then.** Keep a copy on a **different** disk or computer.

**Manager > Server sync** is for shops that run a shop PC *and* an online server. If the shop uses only the online server, you can ignore it.

Restoring a backup is a technical job (not on a screen): see the Installation Manual, step 17.

---

## 11. Routines

**Every morning (supervisor/owner):** authorize the tills; check **Manager > Reconciliation** (unused M-PESA payments) and **Refunds** (waiting).
**During the day:** supervisors answer approval requests promptly; nobody shares a login.
**Every evening:** each cashier completes or voids held sales, closes the till (3.7). The owner or supervisor looks at **Cash-ups** (any difference? why?) and the day's **Sales report**.
**Weekly:** do a **stock count** of a few fast sellers against the screen (adjust with a reason if wrong); check **Backups** is green; take the second backup copy off-site.
**Monthly:** review **Profit & reports** with your accountant; review staff accounts (remove people who left); check the audit of stock adjustments and refunds.

---

## 12. Troubleshooting (for users)

| Problem | What to do |
|---|---|
| Scanner types nothing | Click the scan box, scan again. Check the scanner is in "USB keyboard" mode (see its booklet). Type the code instead. |
| Product not found when scanning | Type the code or press **F2** and search by name. A manager can add it: **Products > add**. |
| "Cannot reach the server" | Check the internet (or the shop network). On a VPS setup, **no sales can be made until it returns**; keep the sale details on paper and enter them afterwards as instructed by your manager. |
| Approval did not work | The approval lasts only a short time and covers one action: ask the supervisor to approve again, typing their own details. |
| M-PESA payment not showing | **Get latest payments**; search by the code; wait a minute and try again; tell the manager (it will be under **Reconciliation** if no sale uses it). |
| Receipt will not print | Check the printer is on, is the default printer, and has paper. Press **F10** again. A manager can reprint from **Tills & sales**. |
| Forgot a password | Ask the owner to reset it (Django admin > Accounts > staff list). The owner's own password is reset by whoever looks after the server. |
| The till says my shift is closed | You closed it. A new shift needs a supervisor's authorization. If it was closed by mistake, the owner can reopen it (9.1). |

---

## 13. Glossary

**Float:** cash you put in the drawer at the start so you can give change. It is not a sale.
**Cash-up:** counting the drawer at the end of the shift and comparing it with what the system expects.
**Variance / difference:** counted minus expected. Over = more cash than expected; short = less.
**Hold:** park a sale to finish later. **Void:** cancel a sale (needs approval).
**STK push:** the M-PESA payment request that appears on the customer's phone.
**Till / Paybill:** the number customers pay M-PESA to.
**Reconciliation:** matching Safaricom's confirmed payments to sales; handling those no sale used.
**SKU:** the shop's own product code. **Tax class B:** the standard VAT class (16%), used only when VAT is switched on.
**eTIMS:** KRA's tax-invoice system. It is **off** until the owner switches it on with the accountant.
**Audit log:** the permanent record of who did what and when. It cannot be edited.

---

## Cashier quick card (print and stick at the till)

1. Supervisor authorizes the till, you log in, type the float, **Open shift**.
2. **Scan** the bottles. **F2** search · **F4** quantity · **Alt+C** customer name.
3. Cash: **F9**, type cash given, check the **change**. M-PESA: **F8 → M-PESA** → pick the payment (never hand over goods for a screenshot).
4. **F10** receipt.
5. Remove line / void / big discount / refund: **supervisor** types **their own** password.
6. End of day: **F11 → C**, count notes and coins, **Close shift**.
