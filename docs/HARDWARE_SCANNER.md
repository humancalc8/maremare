# Barcode scanners and the lock shortcut

## Plugging in a scanner
Any USB or Bluetooth scanner that acts as a keyboard ("keyboard wedge", the factory default) works with no
setup and no driver. It types the code and presses Enter.

When enrolling a Windows Till PC, the installer lets you choose **USB scanner and camera**, **USB scanner only**,
**camera scanner only**, or **no scanner**. The online POS applies that setting to the assigned till. USB keyboard
scanners are not enumerated as named devices by the browser; they keep typing into the focused scan field. Camera
scanning is optional and requires browser camera permission over HTTPS.

* The POS keeps the cursor in the scan box. If it wandered (after a click or a closed window), the first
  character of a scan moves it back, so a scan is never lost.
* A scanner set to end with **Tab** instead of Enter also works.
* Invisible characters (Enter, Tab, STX/ETX wrappers) and an AIM prefix such as `]E0` are removed before
  the lookup.
* A 12-digit UPC-A label finds the product filed as the EAN-13 starting with 0, and the other way round.
* `3*code` still sells three of a product. Scan a quantity-times prefix by typing `3*` first, then scan.

To test: open the sales screen, scan any product label. If the product appears, the scanner is working.
If the scanner types nothing at all, check it is in "USB HID keyboard" mode (see the scanner's manual).

On camera-capable devices, manager product search, stock search, receiving, shelf assignment, product barcode
entry and label selection also offer a **Camera** button beside the scan field. Camera access requires HTTPS
(or localhost) and browser permission. On label selection, the camera can stay open to scan multiple codes.

## Product search and unknown barcodes
POS search results show the product's manufacturer barcode when one is registered, otherwise its shop SKU.
When an unknown UPC/EAN/GTIN barcode is scanned, the POS can look it up in online catalogues. Your own
catalogue is always checked first. Sources are asked in this order and the first match wins:

1. Open Food Facts (food and drink)
2. Open Products Facts (general goods)
3. UPCitemdb (general products; the free tier allows roughly 100 lookups a day)
4. Barcode Lookup (general products; requires an API key and may incur charges)

If a match is found for an unknown barcode, the name, brand, image (when a source supplies one) and scanned
barcode are saved locally as an **inactive** product. A manager must review it, set the shop's selling price,
activate it and receive stock before it can be sold. During stock receiving, a known local product that has no
image can also be enriched from an exact public GTIN match. The shop's name and approved selling price are never
overwritten by public catalogue data. Each barcode lookup is cached for six hours. Internal shop codes and
barcodes with a bad check digit are never sent out. If the shop server is offline, the lookup stops instead of
waiting through the whole provider chain. Kenyan and local labels may be missing from global catalogues, so the
shop catalogue remains the source of truth.

GS1 QR/DataMatrix labels may contain more than a product identifier. The receiver extracts GTIN (AI 01),
expiry date (AI 17), batch (AI 10) and serial (AI 21) when encoded. The expiry date is attached to the receiving
batch/stock lot. An ordinary serial number alone is not generally searchable in a public product database; it
must already be registered against the local product, or be accompanied by a GS1 GTIN.

**When nothing is found:** a manager or owner sees an "Add this product" link next to the message. It opens the new
product form with the barcode already filled in, so only the name and price need typing. A cashier is told to ask a manager.

## Import one Barcode List search

If you are authorized to reuse the source data, the server administrator can preview and import one search query from
[Barcode List](https://barcode-list.com/). On the Windows shop-server PC, open PowerShell as Administrator and first
preview the results:

```powershell
& 'C:\Program Files\WinesPOS\WinesPOSAdmin.exe' manage import_barcode_list --query 'EVER WINES'
```

Review the names and barcodes shown. To save the new rows, rerun with the active manager username and `--apply`:

```powershell
& 'C:\Program Files\WinesPOS\WinesPOSAdmin.exe' manage import_barcode_list --query 'EVER WINES' --apply --username 'owner' --fetch-images
```

The command fetches only that search page, waits at least ten seconds before its request to honor the site's crawler
delay, keeps only result names containing `WINES` by default, skips invalid GTINs and barcodes already in the POS,
and records an audit event. `--fetch-images` additionally tries the configured barcode lookup providers and saves
verified product photos through the POS image pipeline; it is opt-in because configured paid providers may incur
charges. Existing imported products without photos are also eligible for enrichment. Use `--name-contains TEXT` to
change the result-name filter. New products remain inactive with zero price and stock; review them in Manager >
Products, then set prices and receive stock before activation.
The source does not provide a complete catalog listing through its public sitemap, so this command imports only the
results for the query you specify; it is not a full-catalog export.

**Turning it on** (needs internet on the shop server; saved products keep scanning offline): read the
[Open Food Facts API documentation](https://openfoodfacts.github.io/openfoodfacts-server/api/), review its reuse
terms and submit its [API usage form](https://docs.google.com/forms/d/e/1FAIpQLSdIE3D8qvjC_zRJw1W8OmuHhsWJ_NSckiiniAHlfaVwUZCziQ/viewform).
For Barcode Lookup, obtain an API key from your Barcode Lookup account. Save it in Django admin >
**Payment, tax, and lookup integration settings** using Database source, or set `BARCODE_LOOKUP_API_KEY` in the
environment and select Environment source. This key is only needed when using Barcode Lookup; the free sources
continue to work without it. To enable the final Grok web-search fallback, set `XAI_API_KEY` in the shop
environment using an xAI API key. Grok is only queried after the configured product databases report no match;
the barcode is sent to xAI, and its result is accepted only when it cites a web source and returns the exact
barcode. Both paid services may incur charges. Database values are encrypted using `INTEGRATION_SETTINGS_KEY`.
Then set `OPEN_FOOD_FACTS_ENABLED=true` in the shop environment and restart the server. That one switch controls
every online source. To skip a source or change the order, edit `EXTERNAL_LOOKUP_PROVIDERS` (default
`openfoodfacts,openproductsfacts,upcitemdb`). Optional paid providers such as Barcode Lookup or the separate
xAI Grok web-search fallback are not called unless explicitly added to that setting and configured with their
own credentials. A provider that is rate-limited is skipped and the next enabled source is tried.

## Lock and sleep
`Ctrl+Alt+L` (or the Lock & sleep button) locks the till, signs the cashier out and puts the computer to sleep.
The sale in progress and shift stay open. On waking, the cashier returns to the cashier login screen and signs
back into that same till without another supervisor authorization.

For a new shift, a supervisor authorizes a specific cashier for a specific till before that cashier signs in.
The manager can change the general POS opening policy in Django admin >
**Shop settings** > **POS opening policy**:

* **Supervisor authorizes every POS login** (default): each new cashier opening needs supervisor authorization;
  resuming a locked shift after sleep does not.
* **Supervisor authorizes; the same cashier may log back in while their shift is open**: supervisors authorize
  new shifts; the cashier can resume their own open shift.
* **Cashier may log in and open a shift without a supervisor**: cashiers sign in with their own credentials.
  Their login is recorded as the authorizer, and each till still allows only one open shift at a time.

Sleep works on Windows only. Windows decides between sleep and hibernate: if the computer hibernates instead,
turn hibernation off with `powercfg /hibernate off` in an administrator command prompt.
