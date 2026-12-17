# MareMare POS enhancement update

This update extends the supplied Django project in place. It does not replace the project, rewrite its business services, or alter `config/settings.py`, `requirements.txt`, `.env`, or database files.

## Enhancements in this update

- **Owner-at-terminal authorization:** cashiers can select a third authorization route for supported restricted actions. Requests appear in a persistent polling notification on the registered owner's signed-in manager workspace. The owner must re-authenticate with their account password or PIN before approving or rejecting. The backend checks the configured owner account, prevents self-approval, checks pending/expiry state inside a database transaction, and writes the decision to the audit log. The resulting single-use approval is bound to the original action, requester, till and object reference.
- **Remote email authorization hardening:** the existing email approval link now requires the configured manager to re-authenticate with their password or PIN before the decision is accepted. The link remains single-use and time-limited.
- **AI stocktaking multiple photos:** Groq Vision can receive up to four images for one product count. Each image is limited to 5 MB and the combined upload to 20 MB. AI output remains a suggestion; only the separately confirmed quantity updates stock.
- **Dashboard colour controls:** added separate page-background and button colours, bringing the workspace controls to primary, accent, sidebar, panel/surface, page background and button. The settings screen includes a live preview, and model validation also checks HEX values.

## Existing features inspected and retained

The supplied project already included:

- Three-letter unbarcoded-product creation with a unique manual alias and product photo upload.
- `quantity*code` checkout parsing (for example `12*PLA`) and existing scanner/barcode lookup.
- Product image URLs in the cashier POS product/cart interface.
- Groq Vision stocktaking with manual confirmation and stock adjustment history.
- Physical supervisor authentication and remote email approval infrastructure.
- Existing inventory, sales, refunds, accounting, tills, permissions, audit records and migrations.

Those implementations were retained rather than duplicated.

## Migrations

Two additive migrations were added:

- `core.0020_shopsettings_dashboard_background_button`
- `tills.0011_remoteaction_authorization_method`

They add fields only. They do not delete or rewrite existing rows.

## Dependencies and environment

No new Python dependency was added. The existing project already has the `requests` dependency and `GROQ_API_KEY` / `GROQ_VISION_MODEL` settings. Keep the real `.env` file on the server; it is not included in this ZIP. Configure `remote_approval_email` in **Interface & remote access** and ensure that it belongs to an active manager account. Email approvals also require working Django SMTP settings.

## Important incomplete item

The source contains a desktop biometric helper stub, but does not contain a WebAuthn registration/challenge/verification flow. This update does **not** pretend a JavaScript button is biometric authentication. WebAuthn / Windows Hello registration and server-side assertion verification still need a separately tested implementation. The owner-terminal flow currently uses the configured owner account's signed-in manager workspace plus password/PIN re-authentication; it does not yet include a separate per-device pairing/registration screen.

## Validation performed in this build environment

- Python `compileall`: passed.
- JavaScript syntax checks for edited template scripts: passed.
- Existing pure-Python rules tests: 171 passed.
- The broader pure test discovery also encounters six pre-existing packaging/logo asset test errors because that test module resolves its project root to the `tills` directory instead of the repository root.
- Django is not installed in this build environment and package installation could not reach the package index. Therefore `manage.py check`, `makemigrations --check --dry-run`, `migrate --check`, and the Django database-backed test suite could not be executed here. Run them on the Windows deployment machine after installing the project's pinned requirements and backing up the database.

## Windows deployment

1. Back up the entire project directory and database.
2. Apply the updated source files while preserving the live `.env`, database, `venv`, `requirements.txt`, and `config/settings.py`.
3. Activate the existing virtual environment.
4. Run `python manage.py check`.
5. Run `python manage.py migrate`.
6. Run `python manage.py test`.
7. Test all three approval methods and stocktaking in a non-production session before live trading.

Rollback: stop the service, restore the project backup and database backup together, then restart the service. Do not roll back code without also considering any schema migrations already applied.
