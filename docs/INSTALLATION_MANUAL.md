# Wines & Spirits POS: Installation Manual

This manual installs the POS in one of two ways. **Part A (a rented online server, a "VPS") is the recommended way and is written
first.** Part C covers the older way: a Windows PC in the shop acting as the server.

> **How much of this has been tested.** Part A was run end to end on a clean Ubuntu 24.04 machine while this manual was written:
> PostgreSQL 16, the Python environment, tables, shop setup, the web server, sign-in, every manager screen, backup, backup
> check, self-check, and a full restore. The systemd and Caddy files were checked with the real `systemd-analyze` and
> `caddy validate` tools. **Not tested here** (you must check these yourself, and the manual says where): real HTTPS
> certificate issue (needs your real domain), starting the services under real systemd, the firewall, M-PESA with Safaricom,
> eTIMS, everything on Windows (the installer, the Till PC app, printers), installing the app on a phone, and updating to a
> version that has new database changes. The "What was tested" table at the end lists it all.

---

## 1. Choose your setup

| | **A. VPS server (recommended)** | **B. Shop server PC** |
|---|---|---|
| Where the shop's data lives | On a rented Linux server, online | On a Windows PC in the shop |
| Tills | Any browser, phone or tablet, or a Windows "Till PC" app, over the internet | Windows Till PCs on the shop network (phones through a local address) |
| **If the internet goes down** | **Selling stops** (cash sales too) | Selling continues; only M-PESA collection and backup upload wait |
| M-PESA | Safaricom calls the VPS directly. Nothing extra to run | The VPS holds the calls; the shop PC collects them every minute |
| Backups | You switch them on (files supplied in this manual) | The installer schedules them |
| One-time effort | About 1 to 2 hours (Part A) | The Windows installer (Part C) |
| Running cost | Monthly VPS rent | The PC |

**How to decide.** If the shop has reliable internet, use the VPS: one place to look after, every till and phone sees the same stock, and
nothing in the shop can be lost with a PC. If your internet is unreliable, the VPS means no sales during an outage, so keep a phone
hotspot as a second connection or use the shop-server setup (Part C).

You can also use both: the shop PC sells and the VPS keeps backups and catches M-PESA payments. That setup is described in
`ONLINE_SERVER_SETUP.md` and `ONLINE_SERVER_AND_MPESA_SYNC.md`. It is more moving parts, so start with one of A or B.

**SQLite** (the file database used while developing) is **not** for a real shop: the installer does not use it, it has no row
locking for two tills, and the database-level protections (frozen cash-ups, append-only audit log) are PostgreSQL-only.

---

## 2. Before you start

**For the VPS (Part A)**

- [ ] A VPS running **Ubuntu 24.04** (the version this was tested on; 22.04 should also work but was not tested). A small server is a reasonable start: 1 to 2 CPU, 2 GB memory, 25 GB disk. That is my estimate, not a load test.
- [ ] SSH access with a user that can use `sudo` (use an SSH key, not just a password).
- [ ] A **domain name** such as `pos.yourdomain.com`, with its **A record** pointing to the VPS's IP address. A free name from DuckDNS also works. Use the *name* everywhere, never the bare IP, so you can move the server later by changing one DNS record.
- [ ] A password manager to keep the secrets you generate below.
- [ ] A way to take the bank's M-PESA/Daraja details later (only when you reach step 14).

**For tills (Part B)**: a Windows PC, tablet or phone per till; a receipt printer; a USB barcode scanner (any "keyboard" scanner works).

---

# Part A. VPS server

Commands marked `$` are typed on the VPS. Where a command has a part in capitals (like `PUT-A-LONG-PASSWORD-HERE`), replace it.

## Step 1. Point the domain at the server

At your domain provider, create an **A record**: name `pos`, value = the VPS's public IP. Check it from your own computer:

```
nslookup pos.yourdomain.com
```

It must show the VPS's IP. If it does not yet, wait; the HTTPS certificate in step 10 needs this to work.

## Step 2. Log in, update, and close the doors you do not need

```
$ ssh YOUR_USER@pos.yourdomain.com
$ sudo apt update && sudo apt -y upgrade
$ sudo ufw allow OpenSSH
$ sudo ufw allow 80/tcp
$ sudo ufw allow 443/tcp
$ sudo ufw enable
```

Run `ufw allow OpenSSH` **before** `ufw enable`, or you lock yourself out. Do **not** open port 5432 (the database) or 8000 (the program):
only Caddy (ports 80 and 443) faces the internet. *(The firewall commands are standard but were not run in the test.)*

## Step 3. Install the software

```
$ sudo apt install -y python3-venv python3-pip postgresql postgresql-client caddy git
```

PostgreSQL on Ubuntu listens on the server itself only, which is what you want.

## Step 4. Create the database

```
$ sudo -u postgres psql -c "CREATE USER winespos WITH PASSWORD 'PUT-A-LONG-PASSWORD-HERE' CREATEDB;"
$ sudo -u postgres psql -c "CREATE DATABASE winespos OWNER winespos;"
```

Use letters and digits in the password (no quote marks) and save it in your password manager.

**Keep `CREATEDB`.** A restore builds the recovered copy in a new temporary database and only switches when it is checked. Without this right the
restore stops with *"permission denied to create database"*: found while testing, and missing from the older setup notes. You would only find out
on the day you need a restore.

## Step 5. Create the program's own user and folders

The program runs as its own limited user, not as you and not as root.

```
$ sudo useradd --system --create-home --shell /bin/bash winespos
$ sudo mkdir -p /opt/winespos /var/lib/winespos/backups /var/lib/winespos/media
$ sudo chown -R winespos:winespos /opt/winespos /var/lib/winespos
```

`/var/lib/winespos` holds the shop's backups and product pictures. `/opt/winespos` holds the program.

## Step 6. Get the program and its Python packages

```
$ sudo -iu winespos
$ cd /opt/winespos
$ git clone https://github.com/nabiswa-cmd/POS.git app
$ python3 -m venv venv
$ cd app
$ grep -v -i -E '^(pyside6|shiboken6)' requirements.txt > ../requirements-server.txt
$ ../venv/bin/pip install -r ../requirements-server.txt
```

The `grep` line leaves out PySide6, the large Windows-screen library the VPS never uses. The installed environment was 129 MB and the program
starts and runs normally without it. (If you make your GitHub repository private, `git clone` will ask you to sign in with a deploy key or token.)

Now make three secrets and **save each one in your password manager**:

```
$ ../venv/bin/python -c "import secrets; print(secrets.token_urlsafe(64))"
$ ../venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

The first is `DJANGO_SECRET_KEY`. The second is `INTEGRATION_SETTINGS_KEY`. **Never change `INTEGRATION_SETTINGS_KEY` afterwards**: it protects the M-PESA and
eTIMS passwords saved in the admin, and a backup does **not** contain it.

## Step 7. The settings file

Still as the `winespos` user, in `/opt/winespos/app`:

```
$ nano .env
```

Paste this, replacing each `<...>` and the domain:

```
DJANGO_ALLOWED_HOSTS=pos.yourdomain.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://pos.yourdomain.com
ONLINE_SERVER_HTTPS=true
DJANGO_DEBUG=false
DJANGO_SECRET_KEY=<the first secret>
INTEGRATION_SETTINGS_KEY=<the second secret>
DB_ENGINE=postgres
DB_NAME=winespos
DB_USER=winespos
DB_PASSWORD=<the database password from step 4>
DB_HOST=127.0.0.1
DB_PORT=5432
WINESPOS_MEDIA_ROOT=/var/lib/winespos/media
WINESPOS_BACKUP_DIR=/var/lib/winespos/backups
BACKUP_KEEP=30
BACKUP_STALE_HOURS=26
USE_ARGON2=true
```

Then lock the file so nobody else on the server can read it:

```
$ chmod 600 .env
```

Rules for this file: **one setting per line, nothing after the value on the same line** (a trailing `# note` can break the value on some tools), and never put
it on GitHub. A ready-made copy with explanations is in `deploy/vps/vps.env.example`; `.env.example` lists every possible setting.

What the main ones do:

| Setting | Meaning |
|---|---|
| `DJANGO_ALLOWED_HOSTS` | The only web address the program will answer to. Any other address gets *400 Bad Request*. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Same address with `https://`. Without it, signing in fails with *403 Forbidden*. |
| `ONLINE_SERVER_HTTPS` | Marks sign-in cookies HTTPS-only. Set it to `true` once step 10 works; if the site opens only on `http`, sign-in will not stick. |
| `DJANGO_DEBUG` | Must be `false` on a real server. |
| `WINESPOS_BACKUP_COPY_DIR` | Optional second copy of every backup on a **different disk** (see step 11). |

The program reads `/opt/winespos/app/.env` by itself, so the commands below need no extra settings.

## Step 8. Create the tables and set up the shop

```
$ ../venv/bin/python manage.py migrate
$ ../venv/bin/python manage.py collectstatic --noinput
$ ../venv/bin/python manage.py setup_shop --shop-name "Your Shop Name" --manager-username owner --manager-name "Your Name" --tills 2
```

`setup_shop` asks you to type the owner's password twice (nothing shows while you type). Choose a long one. It creates:

- the **owner** account (the shop manager). The owner needs **no approval for anything** and can also sign in to the Django admin at `/admin/`;
- the three default roles: **Supervisor**, **Cashier**, **Receiving Clerk**;
- the approval rules, the tills (1 or 2), and the shop settings.

Then leave the `winespos` user: `exit`.

## Step 9. Run the program as a service

Create `/etc/systemd/system/winespos.service`:

```
$ sudo nano /etc/systemd/system/winespos.service
```

```ini
[Unit]
Description=Wines & Spirits POS (web server)
After=network.target postgresql.service
Wants=postgresql.service

[Service]
User=winespos
Group=winespos
WorkingDirectory=/opt/winespos/app
ExecStart=/opt/winespos/venv/bin/waitress-serve --listen=127.0.0.1:8000 --threads=8 --trusted-proxy=127.0.0.1 --trusted-proxy-headers=x-forwarded-proto config.wsgi:application
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now winespos
$ sudo systemctl status winespos
```

It should say **active (running)**. If not: `sudo journalctl -u winespos -n 60`. There is deliberately **no** `EnvironmentFile` line: the program reads its own `.env`, and
systemd would mishandle a `.env` that has trailing comments. *(The file was checked with `systemd-analyze verify`; I could not start it under systemd in the test environment, where the same command was run directly instead.)*

## Step 10. HTTPS with Caddy

Replace `/etc/caddy/Caddyfile` with:

```
$ sudo nano /etc/caddy/Caddyfile
```

```
pos.yourdomain.com {
    encode zstd gzip
    request_body {
        max_size 25MB
    }
    reverse_proxy 127.0.0.1:8000
}
```

```
$ sudo systemctl reload caddy
```

Caddy gets and renews the free HTTPS certificate itself, and sends anyone who types `http://` to `https://`. This only works if step 1 is finished and ports
80 and 443 are open. Test from **any computer**:

```
https://pos.yourdomain.com/health/
```

You should see `{"ok": true}`. If the browser shows a certificate error, wait a few minutes and read `sudo journalctl -u caddy -n 40`.
*(The Caddyfile was validated, but a real certificate can only be issued for your real domain.)*

## Step 11. Backups (do not skip this)

On the Windows server the installer sets up nightly backups. **On a VPS you must do it, and a backup that stays on the VPS's own disk is lost if the VPS is.**

**11a. Nightly backup at 23:00 Nairobi time.** Create two files.

`/etc/systemd/system/winespos-backup.service`:

```ini
[Unit]
Description=Wines & Spirits POS nightly backup
After=postgresql.service

[Service]
Type=oneshot
User=winespos
Group=winespos
WorkingDirectory=/opt/winespos/app
ExecStart=/opt/winespos/venv/bin/python manage.py backup_db
```

`/etc/systemd/system/winespos-backup.timer`:

```ini
[Unit]
Description=Run the POS backup every night at 23:00 Nairobi time

[Timer]
OnCalendar=*-*-* 23:00:00 Africa/Nairobi
Persistent=true
RandomizedDelaySec=120

[Install]
WantedBy=timers.target
```

```
$ sudo systemctl daemon-reload
$ sudo systemctl enable --now winespos-backup.timer
$ sudo systemctl start winespos-backup.service
$ ls -l /var/lib/winespos/backups
```

The last two lines run one backup now and show the file. The newest 30 are kept. (`Persistent=true` means a backup missed while the server was off runs when it
comes back.)

**11b. Check one.** A backup nobody has tried to read is only a hope:

```
$ sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py verify_backup /var/lib/winespos/backups/winespos-XXXXXXXX-XXXXXX.zip
```

It must say `OK ... checksum ok, PostgreSQL can read the dump`. The manager can do the same from **Manager > Backups > Check it**.

**11c. Put a copy somewhere else.** Pick at least one:

1. **Your VPS provider's automatic backups/snapshots.** Switch them on in the provider's panel (usually a small monthly fee). Easiest.
2. **A second disk or volume** attached to the VPS: mount it, then add `WINESPOS_BACKUP_COPY_DIR=/mnt/your-volume/winespos` to `.env` and restart the service. Every backup is then written in both places.
3. **Pull a copy to another computer** (for example the shop PC) now and then: `scp winespos@pos.yourdomain.com:/var/lib/winespos/backups/winespos-*.zip .` (set up SSH key access for the `winespos` user first). Keep these files private: a backup holds the whole shop.

*(Options 1 to 3 depend on your provider and computers and were not tested.)* `manage.py selfcheck` shows a warning until a second location is set. That warning is correct.

## Step 12. Check the whole installation

```
$ sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py selfcheck
```

Every line should say `[OK]` except the second-backup-location warning if you have not done 11c. Then, in a browser:

1. `https://pos.yourdomain.com/app/manager/`: sign in as **owner**. You should reach the manager menu.
2. `https://pos.yourdomain.com/admin/`: the same login opens the Django admin.
3. Try a wrong password: it must be refused.

Django's own `check --deploy` reports two warnings on this setup (`HSTS` and `SSL redirect`). Both are expected: Caddy already redirects `http` to `https`, and HSTS is
optional. Leave HSTS alone until HTTPS has worked for a few weeks.

## Step 13. First-time shop setup (in the browser)

Follow the **User Manual, section 7** (shop details, staff, categories, suppliers, products, opening stock). In short: **Django admin > Shop settings** (name,
address, phone, KRA PIN, VAT, opening policy) and **Receipt settings**; **Manager > Staff** for cashiers and supervisors; then products and a first stock receipt.

## Step 14. M-PESA (only when you are ready; cash sales never need it)

On a VPS, Safaricom sends payment messages **straight to your server**. Leave `MPESA_RELAY_URL` empty: the relay is only for a shop PC that cannot be reached from outside.

1. Get your Safaricom **Daraja** credentials (consumer key and secret, shortcode, till number, passkey). Begin with **sandbox**.
2. **Django admin > Payment, tax, and lookup integration settings**: set *M-PESA source* to **Database**, fill the values, set *Callback base URL* to `https://pos.yourdomain.com`,
   and a long random *Callback secret* (at least 32 characters). Save.
3. Register the addresses with Safaricom, once:
   ```
   $ sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py mpesa_register_urls
   ```
   (If it says *"Fill in the MPESA_* settings in .env first"*, the values are missing: that message mentions `.env` but the check also reads what you saved in the admin.)
4. **Manager > Server sync** lists the exact callback addresses (they must start with `https://`).
5. Make a test payment and check it appears on the till's M-PESA screen (see User Manual, section 4). Only then switch from sandbox to live.

*(This part could not be tested against Safaricom here.)* Customers' money goes straight to your M-PESA; the program only records and matches it. Payments that no sale used
show up under **Manager > Reconciliation**.

## Step 15. KRA eTIMS (tax invoices)

It is **off by default** (`ETIMS_MODE=off`), and receipts then are not KRA tax invoices. **Do not switch it on without your accountant.** The "VSCU" mode needs a small KRA
program on a shop PC, which a VPS cannot reach; for a VPS the online ("OSCU") mode is the one that fits. Ask your accountant which KRA registration you need first.
If it is on, add the retry job that resends invoices KRA has not yet signed:

```
$ sudo cp /opt/winespos/app/deploy/vps/winespos-etims.service /opt/winespos/app/deploy/vps/winespos-etims.timer /etc/systemd/system/
$ sudo systemctl daemon-reload && sudo systemctl enable --now winespos-etims.timer
```

(Those two files are in the project's `deploy/vps/` folder; they run `manage.py etims_retry` every 10 minutes.)

## Step 16. Updating to a newer version

1. Do it after closing time, with all tills signed out.
2. Run:
   ```
   $ sudo -u winespos bash /opt/winespos/app/deploy/vps/update.sh
   $ sudo systemctl restart winespos
   ```
   The script makes a backup first, fetches the new code, updates the packages, updates the database tables, refreshes the screens' files, and runs the self-check. It stops at the first error, so
   if something fails, **do not restart**: read the message, and ask for help with the output.
3. Open the manager screen and sell a test item before opening for business.

*(The script ran correctly against an up-to-date copy. An update that includes new database changes was not tested.)* If something goes badly wrong after an update, restore the backup it made (step 17).

## Step 17. Restoring a backup, and the restore drill

Do the drill **once now**, before you trust the system.

```
$ sudo systemctl stop winespos
$ sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py list_backups
$ sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py restore_db /var/lib/winespos/backups/winespos-XXXXXXXX-XXXXXX.zip --yes
$ sudo systemctl start winespos
```

What it does: checks the file; writes a safety backup of the current state first (`...-prerestore.zip`); builds the restored copy in a new database; switches only if that copy is good. It
**keeps the old database** (`winespos_before_restore_...`) and moves the old pictures to `media.before-restore-...`. They use disk space, so after you are sure all is well:

```
$ sudo -u postgres psql -c "DROP DATABASE winespos_before_restore_XXXX;"
$ sudo rm -r /var/lib/winespos/media.before-restore-XXXX
```

After a restore, sales made after the backup are **not** in it. Compare with the paper slips, the M-PESA statement, and the next cash-up.

**If the whole VPS is lost:** make a new VPS and repeat steps 1 to 7 (use your saved `.env` values; **`INTEGRATION_SETTINGS_KEY` and `DJANGO_SECRET_KEY` are not in backups**), run `migrate`, copy your newest backup zip onto the new server,
and run the `restore_db` command above instead of `setup_shop`. *(A restore on the same machine was tested; the same command is used on a new machine.)*

---

# Part B. Connecting the tills

## B1. Phones, tablets and any computer (nothing to install)

Open, in Chrome or Edge:

| For | Address |
|---|---|
| Till 1 (cashier screen) | `https://pos.yourdomain.com/app/pos/?till=1` |
| Till 2 | `https://pos.yourdomain.com/app/pos/?till=2` |
| Manager | `https://pos.yourdomain.com/app/manager/` |
| Stock receiving | `https://pos.yourdomain.com/app/receiving/` |

Bookmark it. On a tablet or phone the sign-in screen has an **Install POS on this device** button, which adds an icon to the home screen. The **Camera** button on the sales screen scans barcodes with the phone camera;
browsers allow the camera only on HTTPS pages, which the VPS has. *(Installing on a phone was not tested here.)*

## B2. A Windows "Till PC" (optional)

If you prefer a desktop program with its own window and a locked-down cashier screen:

1. Run the installer **as administrator**, choose **Till PC**. To launch the most recently modified `WinesPOS-Setup-*.exe` in Downloads with an administrator prompt, use:

   ```powershell
   $downloads = Join-Path $env:USERPROFILE 'Downloads'
   $installer = Get-ChildItem -LiteralPath $downloads -Filter 'WinesPOS-Setup-*.exe' -File |
       Sort-Object LastWriteTime -Descending |
       Select-Object -First 1
   if (-not $installer) { throw "No WinesPOS installer was found in $downloads" }
   Write-Host "Launching $($installer.Name)"
   Start-Process -FilePath $installer.FullName -Verb RunAs -Wait
   ```

   Windows will show UAC. Choose **Yes**, or enter an administrator account's credentials. PowerShell cannot safely approve UAC silently; if this account is not an administrator, ask the PC owner/IT administrator to approve it.
2. Type the server address: `https://pos.yourdomain.com`.
3. It adds a single desktop shortcut, **POS (Cashier)**. There is no database on this PC.

Windows asks for administrator approval during installation so setup can configure the app's files and scheduled tasks. The POS itself runs as the signed-in user; it only needs read access to the non-secret server address, not administrator access to all files. If Windows reports access denied for `winespos-client.env`, rerun the current installer as administrator to repair its permissions.

If setup reports **"this PC could not be set up"**, inspect the installer log in an elevated PowerShell window:

```powershell
$log = 'C:\ProgramData\WinesPOS\logs\install.log'
if (Test-Path -LiteralPath $log) {
    Select-String -LiteralPath $log -Pattern 'Installation failed:|Access is denied|permission|Could not|failed|Exception' -Context 1,2 |
        Select-Object -Last 20
} else {
    Write-Host 'No install.log exists; setup may have stopped before its setup script started.'
}
```

Do not disable UAC, grant `Everyone` access, or change the machine-wide PowerShell execution policy. The installer already runs its own setup script with a temporary execution-policy bypass. Redact passwords, sync tokens, and private addresses before sharing any log output.

Build the installer as described in `WINDOWS_INSTALL.md`. *(Windows parts were not tested here.)*

## B3. Printers

For ordinary VPS printing, each **browser or POS app opens the local print dialog/preview**. It prints to a printer available to that device; the VPS cannot see a USB/Bluetooth printer attached to a till. Install the printer driver on each computer that will print and set its paper to the roll width (80 mm or 58 mm) with 0 margins.

To share one printer attached to a Windows PC among multiple VPS-connected tills and phones, configure that PC as the **shared receipt printer host**:

1. In the VPS Manager, open **Printers & scanners** and generate a one-time pairing code.
2. Run the current Windows installer on the chosen till PC. Choose **Till PC**, enter the VPS `https://` address and pairing code, then select the detected printer queue/type and scanner mode.
3. Return to **Printers & scanners** and assign the connected device to one or more tills. Each till can be assigned to only one printer agent. The installed queues are discovered on that Windows PC, not on the VPS.
4. Keep that PC on and connected to the internet. Its protected **WinesPOS Printer Agent** task collects receipts for all assigned tills over HTTPS and prints locally. If the host is off or disconnected, jobs wait until it reconnects. Agent activity is recorded in `C:\ProgramData\WinesPOS\config\receipt-printer-agent.log`.
5. Leave **Manager > Receipt settings > Printer name** blank on the VPS. That field is only for a printer attached to a Windows PC running the POS server. Do not set `WINESPOS_RECEIPT_PRINTER` on the VPS.

Receipts from installed POS apps and browsers on all assigned tills queue through the shared printer host. Unassigned installed tills continue to use their own local printer or print preview.

The agent runs as Windows SYSTEM, so install the printer driver for all users. USB or network-connected printers are the safest choice; a Bluetooth printer paired only to one user's Windows profile may not be visible to the agent. The one-time pairing code is consumed during setup; generate a new code if the till needs to be paired again.

Without a shared printer host, leave the VPS printer name blank and use each device's local print dialog. A phone can print directly only to a printer supported by its own operating system (for example, a compatible Wi-Fi or paired Bluetooth printer); a printer plugged into another computer is not automatically visible to it.

Sticker/shelf labels from **Manager > Labels** are also printed from the local browser/POS-app preview to a printer installed on that computer. Choose the label size matching the actual roll or A4 sheet, then print a test page at 100% scale with no added margins before printing a batch.

## B4. Barcode scanners

Any USB or Bluetooth scanner in the default "keyboard" mode works with no driver. Click the scan box on the sales screen, scan a bottle, and it should appear in the sale. See `HARDWARE_SCANNER.md`.

---

# Part C. Shop server PC (Windows installer)

The detailed steps are in `WINDOWS_INSTALL.md` and `SHOP_PC_SETUP.md`. This is the summary, with the one thing that stops most first installs.

**You need PostgreSQL 16 on the server PC.** The installer does **not** use SQLite. Either install PostgreSQL 16 yourself first (the EnterpriseDB Windows installer, keep the default port 5432 and note the `postgres` password), or put its installer in
`packaging\prereqs\` **before** building the program installer so it is bundled. Without it, setup stops with: *"PostgreSQL is not installed and no PostgreSQL installer was bundled"*, nothing after that step runs (no database, no manager, no `winespos.env`), and
the shortcuts then fail with a file-permission error because the settings file was never written. The reason is always in `C:\ProgramData\WinesPOS\logs\install.log`.

1. Build the installer: `powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Version 1.0.0`.
2. On the server PC, run the installer as administrator and choose **Shop server PC**. Use the PowerShell launch command in Part B2 if needed. Enter the shop name, the manager's login, the manager's password (10+ characters), and, if a second till will connect, the PC's fixed shop-network address (for example `192.168.1.10`; fix it in the router first).
3. It creates the settings file, the database and tables, the manager, the **WinesPOS Server** task (starts at boot), the nightly **WinesPOS Backup** at 23:00, and the desktop shortcuts **POS (Cashier)**, **Manager** and **Stock Receiving**.
4. Second till: run the installer on that PC, choose **Till PC**, type `http://192.168.1.10:8000` (your server's address).
5. Check each PC: `powershell -ExecutionPolicy Bypass -File "C:\Program Files\WinesPOS\scripts\verify_install.ps1"` should end with *All checks passed*. Then work through `UAT_CHECKLIST.md`.
6. To also keep backups and M-PESA on a VPS, follow `ONLINE_SERVER_SETUP.md`.

**Never delete `C:\ProgramData\WinesPOS`: it is the shop.** The Windows backup and restore commands are in `BACKUP_AND_RESTORE.md`.

---

# Part D. Security checklist

- [ ] Sign in to the VPS with **SSH keys**, and turn off password sign-in (`PasswordAuthentication no` in `/etc/ssh/sshd_config`, then `sudo systemctl restart ssh`). Test a new key login in a second window before closing the first.
- [ ] `.env` has permission 600 and exists nowhere else except your password manager.
- [ ] Only ports 22, 80 and 443 are open. `sudo ufw status` shows it.
- [ ] Every person has **their own account**. Nobody shares a login; the audit log relies on it.
- [ ] The owner password is long and unique. Only the owner uses the Django admin.
- [ ] Turn on **automatic security updates**: `sudo apt install -y unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades`.
- [ ] Backups are copied off the VPS (step 11c), and the copies are kept private.
- [ ] You have done the restore drill (step 17).

### Fix needed in the GitHub repository

When this manual was written, the public repository **contained five backup zip files** (`backups/*.zip` and `backups/server-downloads/*.zip`), each a full PostgreSQL database dump, and `backups/` was not in `.gitignore`. Anyone on the internet can download them, including from history. A backup holds the whole database:
assume staff accounts (with hashed passwords), sales, and any customer names or phone numbers that were stored. I did not open the dumps, so I do not know whether it was real or test data. If any of it was real, treat it as exposed.

```
git rm -r --cached backups
echo backups/ >> .gitignore
git commit -m "Stop tracking backups"
git push
```

That stops new copies but **does not remove them from history**. To remove them from history use `git filter-repo --path backups --invert-paths` and force-push, or make the repository **private** (Settings > General > Danger Zone). If the data was real, also change the passwords of the accounts in it.

---

# Part E. Troubleshooting

| What you see | Cause and fix |
|---|---|
| Installer: *"could not be set up"*, log says *PostgreSQL is not installed* | Part C: install PostgreSQL 16, then run the installer again (safe to repeat). |
| Installer or app: *Permission denied* | Run the installer as administrator using the Part B2 PowerShell command. If setup itself fails, inspect `C:\ProgramData\WinesPOS\logs\install.log`; if the app cannot read `winespos-client.env`, rerun the installer elevated to repair its permissions. |
| Browser: **400 Bad Request** | The address is not in `DJANGO_ALLOWED_HOSTS`. Use exactly the domain from `.env`. |
| Signing in gives **403 Forbidden** | The address is missing from `DJANGO_CSRF_TRUSTED_ORIGINS` (it needs `https://`), or `ONLINE_SERVER_HTTPS=true` while you are on plain `http`. |
| **502 Bad Gateway** from Caddy | The program is not running: `sudo systemctl status winespos`, then `sudo journalctl -u winespos -n 60`. |
| Pages look unstyled | Run `collectstatic` again (step 8) and restart. |
| Certificate error | The DNS A record is wrong or not spread yet, or port 80/443 is closed. `sudo journalctl -u caddy -n 40`. |
| Restore says *permission denied to create database* | The database user lacks `CREATEDB`: `sudo -u postgres psql -c "ALTER USER winespos CREATEDB;"`. |
| `selfcheck` warns about a second backup location | Correct. Do step 11c. |
| Manager > Backups is red | The newest backup is older than 26 hours: check `systemctl list-timers` and `journalctl -u winespos-backup`. |
| A customer paid M-PESA but nothing shows | Cashier: **Get latest payments**. Manager: **Reconciliation** (payments no sale used), and check the callback addresses (step 14). |
| Forgot the owner password | `sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py changepassword owner` |
| Anything feels wrong | `manage.py selfcheck` (on Windows: `WinesPOSAdmin.exe manage selfcheck`). |

---

# Part F. Quick reference

| What | Where |
|---|---|
| Program | `/opt/winespos/app` |
| Settings file | `/opt/winespos/app/.env` (secret, 600) |
| Backups | `/var/lib/winespos/backups` |
| Product pictures | `/var/lib/winespos/media` |
| Program log | `sudo journalctl -u winespos` |
| Run a command | `sudo -u winespos /opt/winespos/venv/bin/python /opt/winespos/app/manage.py COMMAND` |

Useful commands: `selfcheck` · `backup_db` · `list_backups` · `verify_backup FILE` · `restore_db FILE --yes` · `changepassword USER` · `mpesa_register_urls` · `etims_retry`.

Ready-made copies of the service, timer, Caddy and settings files are in `deploy/vps/`, with `update.sh`.

---

## What was tested

| Item | Result |
|---|---|
| PostgreSQL 16 on Ubuntu 24.04, database and user, program environment without PySide6, `migrate`, `collectstatic`, `setup_shop` | Worked |
| Web server (Waitress): health, sign-in page, manager sign-in, wrong password refused, CSRF enforced, wrong host refused, cookies marked secure behind HTTPS, every manager screen opens | Worked |
| `backup_db`, `list_backups`, `verify_backup`, `selfcheck` on Linux | Worked |
| `restore_db` on Linux | Worked **after adding `CREATEDB`**; failed without it |
| Sign-in works after a restore | Worked |
| systemd units, backup schedule (23:00 Nairobi = 20:00 UTC), Caddyfile | Checked with `systemd-analyze` and `caddy validate` |
| `update.sh` | Worked on an up-to-date copy |
| Settings template (`vps.env.example`) | Accepted by the program; `check --deploy` gives only the two expected warnings |
| Starting under real systemd, real HTTPS certificate, firewall, SSH hardening, automatic updates | **Not tested** |
| M-PESA with Safaricom, eTIMS, phone install, camera scanning on a phone, printers, scanners | **Not tested** |
| Windows installer, Till PC app, `verify_install.ps1` | **Not tested here** |
| Updating across a version with new database changes; Ubuntu 22.04 | **Not tested** |
