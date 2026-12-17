"""Pair a local Windows receipt agent with the online POS and secure its local config."""
import json
import os
import argparse
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


class PairingError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def pair_agent(*, server_url, pairing_code, name, printer_name, printer_type, scanner_mode, config_path):
    parsed = urlparse(server_url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise PairingError("The receipt-agent server address must be a valid https:// URL.")
    if not pairing_code or not pairing_code.strip():
        raise PairingError("A one-time pairing code from the online POS is required.")

    from PySide6.QtPrintSupport import QPrinterInfo
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication(["WinesPOS device setup"])
    printers = QPrinterInfo.availablePrinterNames()
    if printer_name and printer_name not in printers:
        raise PairingError(f"The selected printer '{printer_name}' is not installed on this computer.")

    payload = json.dumps({
        "pairing_code": pairing_code.strip(),
        "name": name.strip(),
        "printer_name": printer_name,
        "printer_type": printer_type,
        "scanner_mode": scanner_mode,
        "printers": printers,
    }).encode("utf-8")
    request = Request(
        server_url.rstrip("/") + "/api/receipt-agent/pair/",
        data=payload,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(_NoRedirect).open(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        try:
            detail = json.loads(body).get("error", body)
        except (ValueError, AttributeError):
            detail = body
        raise PairingError(f"Online device pairing failed (HTTP {exc.code}): {detail}") from exc
    except (URLError, TimeoutError, OSError, UnicodeDecodeError, ValueError) as exc:
        raise PairingError(f"Could not pair with the online POS: {exc}") from exc

    if not isinstance(data, dict) or not data.get("ok"):
        detail = data.get("error", "Unexpected pairing response.") if isinstance(data, dict) else "Unexpected pairing response."
        raise PairingError(f"Online device pairing failed: {detail}")
    token = data.get("token")
    device_id = data.get("device_id")
    if not isinstance(token, str) or len(token) < 32 or not isinstance(device_id, int):
        raise PairingError("The online POS returned invalid device credentials.")

    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(path.name + ".part")
    try:
        temporary_path.write_text(json.dumps({
            "server_url": server_url.rstrip("/"),
            "token": token,
            "device_id": device_id,
            "printer_name": printer_name,
            "scanner_mode": scanner_mode,
        }), encoding="utf-8")
        if os.name != "nt":
            os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return device_id


def main(argv=None):
    parser = argparse.ArgumentParser(description="Pair this Windows till with the online receipt printer service.")
    parser.add_argument("--server-url", required=True)
    parser.add_argument("--name", default=os.environ.get("COMPUTERNAME", "Windows till"))
    parser.add_argument("--printer-name", default="")
    parser.add_argument("--printer-type", choices=("RECEIPT", "LABEL", "OFFICE"), default="RECEIPT")
    parser.add_argument("--scanner-mode", choices=("USB_CAMERA", "USB_ONLY", "CAMERA_ONLY", "NONE"),
                        default="USB_CAMERA")
    parser.add_argument("--config-file", required=True)
    args = parser.parse_args(argv)
    try:
        device_id = pair_agent(
            server_url=args.server_url,
            pairing_code=os.environ.get("WINESPOS_AGENT_PAIRING_CODE", ""),
            name=args.name,
            printer_name=args.printer_name,
            printer_type=args.printer_type,
            scanner_mode=args.scanner_mode,
            config_path=args.config_file,
        )
    except PairingError as exc:
        print(f"Could not pair this till: {exc}", file=sys.stderr)
        return 1
    print(f"Till paired successfully (device {device_id}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
