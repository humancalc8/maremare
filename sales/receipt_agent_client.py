import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ReceiptAgentError(RuntimeError):
    pass


def post(server_url, token, path, payload):
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        server_url.rstrip("/") + path,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")[:300]
        raise ReceiptAgentError(f"Receipt server returned HTTP {exc.code}: {message}") from exc
    except (URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError) as exc:
        raise ReceiptAgentError(f"Could not communicate with the receipt server: {exc}") from exc
    if not isinstance(data, dict) or not data.get("ok"):
        detail = data.get("error", "Unexpected response.") if isinstance(data, dict) else "Unexpected response."
        raise ReceiptAgentError(f"Receipt server rejected the request: {detail}")
    return data


def claim(server_url, token, printers=None):
    result = post(server_url, token, "/api/receipt-agent/claim/", {"printers": printers or []})
    job = result.get("job")
    if job is not None and (not isinstance(job, dict) or not isinstance(job.get("id"), int)
                            or not isinstance(job.get("payload"), dict)):
        raise ReceiptAgentError("Receipt server returned an invalid print job.")
    if job is not None and "printer_name" in job and not isinstance(job["printer_name"], str):
        raise ReceiptAgentError("Receipt server returned an invalid printer selection.")
    return job


def finish(server_url, token, job_id, error=""):
    return post(server_url, token, f"/api/receipt-agent/jobs/{job_id}/finish/", {"error": error})
