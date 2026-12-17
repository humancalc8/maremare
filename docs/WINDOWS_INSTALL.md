# Windows installation

The Windows installer and its PowerShell setup scripts require validation on a clean Windows 11 PC before use in a shop.

## What you need
| | |
|---|---|
| Build PC (once) | Windows 10/11 64-bit, **Python 3.12 or newer (64-bit)**, **Inno Setup 6**. Optional: the PostgreSQL 16 Windows installer (EDB, `postgresql-16.x-windows-x64.exe`) copied to `packaging\prereqs\` |
| Shop PCs | Windows 10/11 64-bit. The server PC needs ~2 GB free. The server PC also needs **PostgreSQL 16**: install it first, or place its installer in `packaging\prereqs\` before building (otherwise setup stops with *"PostgreSQL is not installed"*; see INSTALLATION_MANUAL.md, Part C). Till PCs need nothing else |

## 1. Build the installer (on the build PC)
```
powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Version 1.0.0
```
This runs the tests (stops if any fail; `-SkipTests` skips them), collects the screens' static files, packs the program with
PyInstaller (`dist\WinesPOS\`) and builds `dist\installer\WinesPOS-Setup-1.0.0.exe`.
*Known:* 18 tests in the code you gave me fail for reasons unrelated to installing (see `PHASE6_NOTES.md`), so use `-SkipTests` until those are decided, or the build stops.

## 2. Install the server PC (the one that holds the data)
The installer requires administrator approval to create its protected settings, scheduled tasks, and (on a server PC) firewall rule. If needed, launch the most recently modified matching installer in Downloads from PowerShell:

```powershell
$downloads = Join-Path $env:USERPROFILE 'Downloads'
$installer = Get-ChildItem -LiteralPath $downloads -Filter 'WinesPOS-Setup-*.exe' -File |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if (-not $installer) { throw "No WinesPOS installer was found in $downloads" }
Write-Host "Launching $($installer.Name)"
Start-Process -FilePath $installer.FullName -Verb RunAs -Wait
```

Windows will show UAC. Choose **Yes**, or provide credentials for a local administrator. A standard user cannot silently authorize elevation; contact the PC owner/IT administrator if no admin account is available.

Then answer:
1. **Shop server PC**.
2. Shop name, manager login name, and (only if a second till will connect) this PC's shop-network address, e.g. `192.168.1.10`. Give the PC a fixed address in the router first.
3. A manager password (10+ characters). **PostgreSQL password:** leave empty if the installer should install PostgreSQL itself (a bundled installer is needed); otherwise type your existing `postgres` password.

It then: writes the settings file `C:\ProgramData\WinesPOS\config\winespos.env` (readable only by Administrators and SYSTEM),
creates the database, creates the tables, creates the manager, starts the **WinesPOS Server** task (starts at boot, restarts if it stops), and, if a printer is configured, the **WinesPOS Printer** task,
schedules **WinesPOS Backup** every night at 23:00, and, if you gave an address, opens port 8000 to the shop network only.
The shortcuts read only `winespos-client.env`, which contains the server URL and is readable by standard users. Database credentials, Django secrets, the sync token, and the PostgreSQL administrator password remain in protected files; the desktop client never reads those secrets.
A single **POS (Cashier)** shortcut is created on the desktop and Start menu, and setup offers to open POS when installation finishes. From POS, use **Management** or (if your role permits) **Stock Receiving** to switch workspaces; Manager also has an **Open POS** navigation link.

Where things live: program `C:\Program Files\WinesPOS` (replaced on update) · data `C:\ProgramData\WinesPOS\data` (`media`, `backups`) · logs `C:\ProgramData\WinesPOS\logs` (`install.log`, `server.log`). **Never delete ProgramData\WinesPOS: it is the shop.**

## 3. Install the second till
Run the same installer on that PC and choose **Till PC**. Enter the address of the live POS server:

- Local server in the shop: `http://192.168.1.10:8000`. The till and server connect through the same router using Wi-Fi or Ethernet; a direct cable between them is not required.
- Online server: `https://pos.yourdomain.com`. The till connects over the internet, so the shop needs working internet access.

The till PC gets only the **POS** shortcut and no database. All tills use the one database on the server (never separate databases). For cloud-first operation, install each Windows till as **Till PC**; the Linux VPS is the server.

## 4. Check it
On each PC, as administrator:
```
powershell -ExecutionPolicy Bypass -File "C:\Program Files\WinesPOS\scripts\verify_install.ps1"
```
It prints PASS/FAIL for: shortcuts exist and start the right window, settings file is private, the server, configured printer and backup tasks exist, the server answers, and the shop health check (`selfcheck`) is clean. Then do `UAT_CHECKLIST.md`.

### Fresh install vs. online-shop restoration

- Leave the online-server fields empty for a fresh shop. Setup creates the administrator and till after migrations.
- Enter both the online server address and token only when that server's live POS database should replace this PC's active shop data. The installer asks for confirmation, requests a fresh snapshot from the server's active database, then restores into a separate staging database, applies compatible migrations, checks the receipt-printer schema and database constraints, and switches only after validation. It makes a pre-restore backup and retains the previous database and media. Restored shop settings, users and tills become active; first-shop setup is skipped. This is not the same as restoring the newest backup uploaded to the sync inbox.
- If the backup is unavailable/incompatible, a migration or schema check fails, or the database switch/rollback fails, setup stops and reports the cause. It does not fall back to a fresh shop or drop the retained database.
- An in-place repair/update without online restore keeps the existing database and applies migrations normally. Stop and resolve any migration or database error before starting the server.

## 5. Printers
By default receipts use the current device's print dialog. The server-side **WinesPOS Printer** task is for a Windows **Shop server PC** with a printer attached to that same server. It does not run on a **Till PC** connected to a VPS.

On a Windows Shop server PC, sign in as a manager and open **POS > Settings** to refresh the installed printer list and change the server's receipt printer after installation. This page discovers queues on the Windows host. For a printer attached to a separate VPS-connected till, use **Manager > Printers & scanners** instead.

To share one printer connected to a Windows PC across multiple VPS tills, use the local receipt agent:
1. In the online POS, open **Manager > Printers & scanners** and generate a one-time pairing code.
2. Install/update WinesPOS on the printer-host PC as **Till PC**. Enter the VPS `https://` address and the code, then choose the detected printer queue/type and scanner mode. The installer stores a protected device token and starts **WinesPOS Printer Agent** at boot.
3. Return to **Printers & scanners** and assign that connected device to one or more tills, then save. A till can be assigned to only one printer agent. Its queue list is discovered on Windows and reported securely; the browser cannot enumerate a remote PC's printers.
4. On the printer-host PC, install the Windows printer driver for all users and set the receipt roll width (58 mm or 80 mm) and margins to 0. The agent runs as SYSTEM; USB or network printers are preferable to Bluetooth devices paired only to an individual user's Windows profile.
5. Keep the printer-host PC on and connected. Receipts for all assigned tills queue through HTTPS; when the host is offline, jobs wait and print after it reconnects. Agent activity is recorded in `C:\ProgramData\WinesPOS\config\receipt-printer-agent.log`.
6. Leave **Manager > Receipt settings > Printer name** blank on the VPS. That field and `WINESPOS_RECEIPT_PRINTER` are only for a printer attached to the Windows POS server itself. Change the assigned tills, printer, or scanner in **Printers & scanners** whenever the setup changes.

The installer offers USB keyboard scanner (with optional camera), USB-only, camera-only, and no-scanner modes. USB keyboard scanners do not need a driver; their product-code input keeps working as usual. Camera scanning requires a camera-capable browser and an HTTPS page. To pair a PC later, generate a fresh code and run the installer again.

If you do not install the agent, leave the VPS printer name blank and print from each device's own dialog to a printer that device can access. Setting a printer name on the VPS without a running agent will queue jobs that nothing can print.

## 6. Update
Build a new installer with a higher `-Version` and run it on the server first, then the tills. Settings, data and backups stay; the tables are updated automatically. **Make a backup first** (Manager > Backups).

## 7. Uninstall
Settings > Apps > Wines & Spirits POS. It removes the program, the tasks and the firewall rule and **keeps the data**. To erase the shop completely, delete `C:\ProgramData\WinesPOS` yourself.

## Problems
| Symptom | Look at |
|---|---|
| Installer says the PC could not be set up or reports permission denied | Run elevated as above, then inspect `C:\ProgramData\WinesPOS\logs\install.log`. Setup stops instead of reporting success. Resolve the logged cause before retrying. Online restoration replaces active local data only after confirmation, and retains a pre-restore backup, the prior database and media. |
| POS window says it cannot reach the server | Is the server PC on? On it: `Get-ScheduledTask "WinesPOS Server"`; `logs\server.log`. On a till: is the address right, is the PC on the same network, is the firewall rule there |
| Anything feels wrong | Administrator prompt: `WinesPOSAdmin.exe manage selfcheck` |
| Forgot the manager password | Administrator prompt: `WinesPOSAdmin.exe manage changepassword <login>` |
