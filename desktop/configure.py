"""First-run configuration: writes the shop's settings file and (server PC) creates the PostgreSQL database.

    WinesPOSAdmin.exe configure --role server [--lan-host 192.168.1.10]
    WinesPOSAdmin.exe configure --role till --server-url http://192.168.1.10:8000
    WinesPOSAdmin.exe configure --role server --provision-db      (needs WINESPOS_PG_ADMIN_PASSWORD in the environment)

Safe to run again: existing secrets and the database password are KEPT, never regenerated, unless --force.
The settings file holds secrets, so it lives outside the program folder and is readable only by the owner / administrators.
"""
import argparse
import os
import secrets
import sys
from pathlib import Path

from . import paths


class ConfigError(ValueError):
    pass


def generate_secret(nbytes=48):
    return secrets.token_urlsafe(nbytes)


def _clean(value):
    value = str(value)
    if "\n" in value or "\r" in value:
        raise ConfigError("Settings cannot contain line breaks.")
    return value


def build_values(role, *, root, existing=None, lan_host="", server_url="", port=8000, sync_url="", sync_token="",
                 remote_host="", receipt_printer=""):
    """The settings for this PC. `existing` (a dict from an earlier run) wins for every secret."""
    existing = dict(existing or {})
    if role == "till":
        if not server_url.startswith(("http://", "https://")):
            raise ConfigError("A till PC needs the server's address, e.g. http://192.168.1.10:8000")
        values = {"WINESPOS_SERVER_URL": server_url.rstrip("/")}
        if receipt_printer:
            values["WINESPOS_RECEIPT_PRINTER"] = _clean(receipt_printer)
        return values
    if role != "server":
        raise ConfigError("Role must be 'server' or 'till'.")
    root = Path(root)
    remote_hosts = [h.strip().lower().rstrip("/") for h in str(remote_host).split(",") if h.strip()]
    for h in remote_hosts:
        if "." not in h or not all(c.isalnum() or c in ".-" for c in h):
            raise ConfigError("Remote addresses must be host names such as shop.example.com (no https:// and no slash).")
    hosts = ["localhost", "127.0.0.1"] + ([lan_host] if lan_host else []) + remote_hosts
    sync_values = {}
    if sync_url or sync_token:
        if not sync_url.startswith(("http://", "https://")) or len(sync_token) < 16:
            raise ConfigError("The online server address must start with https:// and the sync token must be at least 16 characters.")
        sync_values = {"SYNC_ENABLED": "true", "SYNC_SERVER_URL": sync_url.rstrip("/"), "SYNC_TOKEN": sync_token}
    remote_values = {"DJANGO_CSRF_TRUSTED_ORIGINS": ",".join(f"https://{h}" for h in remote_hosts)} if remote_hosts else {}
    printer_values = {"WINESPOS_RECEIPT_PRINTER": _clean(receipt_printer)} if receipt_printer else {}
    return {
        **printer_values,
        **sync_values,
        **remote_values,
        "DJANGO_DEBUG": "false",
        "DJANGO_SECRET_KEY": existing.get("DJANGO_SECRET_KEY") or generate_secret(),
        "DJANGO_ALLOWED_HOSTS": ",".join(hosts),
        "DB_ENGINE": "postgres", "DB_NAME": "winespos", "DB_USER": "winespos",
        "DB_PASSWORD": existing.get("DB_PASSWORD") or generate_secret(24),
        "DB_HOST": "127.0.0.1", "DB_PORT": "5432",
        "WINESPOS_PG_ADMIN_PASSWORD_FILE": str(root / "config" / "postgres-admin.txt"),
        "WINESPOS_BIND": "0.0.0.0" if lan_host else "127.0.0.1",   # only open to the shop network if a second till needs it
        "WINESPOS_PORT": str(port),
        "WINESPOS_SERVER_URL": f"http://127.0.0.1:{port}",
        "WINESPOS_MEDIA_ROOT": str(root / "data" / "media"),
        "WINESPOS_BACKUP_DIR": str(root / "data" / "backups"),
        "DESKTOP_SHELL_SECRET": existing.get("DESKTOP_SHELL_SECRET") or generate_secret(),
        "INTEGRATION_SETTINGS_KEY": existing.get("INTEGRATION_SETTINGS_KEY") or generate_secret(),
        # Everything below keeps the program's own defaults; edit this file to change them.
    }


def render_env(values):
    lines = ["# Wines & Spirits POS settings for this PC."]
    for key in sorted(values):
        lines.append(f"{key}={_clean(values[key])}")
    return "\n".join(lines) + "\n"


def write_env(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text, encoding="utf-8")
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)       # on Windows the installer script then restricts the file with icacls


def provision_postgres(values, admin_password, admin_user="postgres", *, require_new_database=False):
    """Provision the app role and database, optionally refusing any pre-existing database."""
    import psycopg
    from psycopg import sql
    with psycopg.connect(host=values["DB_HOST"], port=values["DB_PORT"], user=admin_user, password=admin_password,
                         dbname="postgres", autocommit=True, connect_timeout=10) as conn:
        user, name, password = values["DB_USER"], values["DB_NAME"], values["DB_PASSWORD"]
        database_exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if require_new_database and database_exists:
            raise ConfigError(
                f"The database '{name}' already exists. It was left untouched; online restoration only runs "
                "into a newly created database."
            )
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (user,)).fetchone():
            conn.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))
        else:
            conn.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))
        if not database_exists:
            conn.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8'").format(sql.Identifier(name), sql.Identifier(user)))
            return True
        return False


def main(argv=None):
    p = argparse.ArgumentParser(description="Configure this PC for the Wines & Spirits POS")
    p.add_argument("--role", choices=("server", "till"), required=True)
    p.add_argument("--lan-host", default="", help="Server PC: its shop-network address, if a second till connects to it.")
    p.add_argument("--server-url", default="", help="Till PC: http://<server address>:8000")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--sync-url", default="", help="Server PC: the online server's address, e.g. https://pos.example.com")
    p.add_argument("--sync-token", default="", help="Server PC: the sync token (or set WINESPOS_SYNC_TOKEN in the environment).")
    p.add_argument("--remote-host", default="", help="Server PC: the address people use to reach this shop remotely, e.g. shop.example.com")
    p.add_argument("--receipt-printer", default="", help="Installed Windows printer queue for local receipts on this PC.")
    p.add_argument("--force", action="store_true", help="Generate new secrets even if a settings file exists (breaks saved logins).")
    p.add_argument("--provision-db", action="store_true", help="Server PC: create the PostgreSQL login and database.")
    p.add_argument("--require-new-db", action="store_true",
                   help="Refuse online restoration unless this installer creates a new database.")
    a = p.parse_args(argv)
    if a.require_new_db and (a.role != "server" or not a.provision_db):
        p.error("--require-new-db requires --role server --provision-db.")
    path = paths.env_file_path()
    existing = {} if a.force or not path.is_file() else paths.parse_env(path.read_text(encoding="utf-8"))
    try:
        values = build_values(a.role, root=paths.data_root(), existing=existing, lan_host=a.lan_host,
                              server_url=a.server_url, port=a.port,
                              sync_url=a.sync_url, remote_host=a.remote_host,
                              sync_token=a.sync_token or os.environ.get("WINESPOS_SYNC_TOKEN", ""),
                              receipt_printer=a.receipt_printer)
    except ConfigError as exc:
        print(f"Cannot configure: {exc}", file=sys.stderr)
        return 2
    # keep anything the shop added by hand (M-PESA, eTIMS, printer, backup copy folder ...)
    merged = {**{k: v for k, v in existing.items() if k not in values}, **values}
    write_env(path, render_env(merged))
    print(f"Settings written to {path}")
    client_values = {"WINESPOS_SERVER_URL": values["WINESPOS_SERVER_URL"]}
    if values.get("WINESPOS_RECEIPT_PRINTER"):
        client_values["WINESPOS_RECEIPT_PRINTER"] = values["WINESPOS_RECEIPT_PRINTER"]
    write_env(paths.client_env_file_path(), render_env(client_values))
    if a.role == "server":
        for folder in ("media", "backups"):
            (paths.data_root() / "data" / folder).mkdir(parents=True, exist_ok=True)
        if a.provision_db:
            admin_pw = os.environ.get("WINESPOS_PG_ADMIN_PASSWORD", "")
            if not admin_pw:
                print("Set WINESPOS_PG_ADMIN_PASSWORD (the PostgreSQL 'postgres' password) to create the database.", file=sys.stderr)
                return 2
            try:
                provision_postgres(merged, admin_pw, require_new_database=a.require_new_db)
            except Exception as exc:        # driver errors vary; the message is what the installer log needs
                print(f"Could not create the database: {exc}", file=sys.stderr)
                return 3
            print("Database and login are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
