"""Pure product-code rules (no Django).

One namespace for everything a scanner can read: manufacturer barcodes, codes the shop
generates itself, manual codes and the SKU. QR labels simply encode the same text, so a
scanned QR and a scanned barcode find the product through the same lookup.

Internal codes are EAN-13 numbers starting with "20". GS1 reserves 20-29 for in-store use,
so they never clash with a real manufacturer barcode.
"""
import re

INTERNAL_PREFIX = "20"
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{1,39}$")


class CodeError(ValueError):
    pass


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_AIM_ID_RE = re.compile(r"^\][A-Za-z][0-9A-Za-z]")



def _gs1_expiry(value):
    """Convert GS1 AI 17 YYMMDD to ISO date. A day of 00 means month-end."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{6}", value):
        return None
    year, month, day = 2000 + int(value[:2]), int(value[2:4]), int(value[4:6])
    try:
        import calendar
        if day == 0:
            day = calendar.monthrange(year, month)[1]
        from datetime import date
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _valid_gtin(value):
    if not isinstance(value, str) or len(value) not in (8, 12, 13, 14) or not value.isdigit():
        return False
    total = sum(int(digit) * (3 if offset % 2 == 0 else 1)
                for offset, digit in enumerate(reversed(value[:-1])))
    return (10 - total % 10) % 10 == int(value[-1])


def parse_gs1(raw):
    """Read GS1 QR/DataMatrix element strings and GS1 Digital Link URLs.

    Supports GTIN (AI 01), expiry (AI 17), lot/batch (AI 10) and serial (AI 21).
    Non-GS1 serial numbers remain ordinary exact local product codes.
    """
    text = str(raw or "").strip()
    if not text:
        return {}
    text = re.sub(r"^\][A-Za-z0-9]{2}", "", text)
    # Preserve the GS/FNC1 separator while removing the other scanner control characters.
    text = re.sub(r"[\x00-\x08\x0b-\x1c\x1e-\x1f\x7f]", "", text).replace("\x1d", "|")
    result = {}

    # Human-readable GS1 form: (01)095... (17)251231 (10)LOT (21)SERIAL
    matches = list(re.finditer(r"\((\d{2,4})\)([^()]*)", text))
    if matches:
        for match in matches:
            ai, value = match.group(1), match.group(2).strip().strip("|")
            if ai == "01" and len(value) >= 14 and value[:14].isdigit() and _valid_gtin(value[:14]):
                result["gtin"] = value[:14]
            elif ai == "17":
                expiry = _gs1_expiry(value[:6])
                if expiry:
                    result["expiry_date"] = expiry
            elif ai == "10" and value:
                result["batch"] = value[:40]
            elif ai == "21" and value:
                result["serial"] = value[:40]
        return result

    # GS1 Digital Link commonly carries /01/{GTIN}/17/{YYMMDD} path segments.
    path_match = re.search(r"(?:^|/)01/(\d{14})(?:/|$)", text)
    if path_match and _valid_gtin(path_match.group(1)):
        result["gtin"] = path_match.group(1)
    expiry_match = re.search(r"(?:^|/)17/(\d{6})(?:/|$)", text)
    if expiry_match:
        expiry = _gs1_expiry(expiry_match.group(1))
        if expiry:
            result["expiry_date"] = expiry
    for ai, key in (("10", "batch"), ("21", "serial")):
        found = re.search(rf"(?:^|/){ai}/([^/?|]+)", text)
        if found:
            result[key] = found.group(1)[:40]
    if result:
        return result

    # Scanner element string without parentheses. Fixed-length AIs are safe to parse in sequence.
    stream = text.strip("|")
    pos = 0
    while pos < len(stream):
        if stream[pos] == "|":
            pos += 1
            continue
        ai = stream[pos:pos + 2]
        if ai == "01" and pos + 16 <= len(stream) and stream[pos + 2:pos + 16].isdigit():
            gtin = stream[pos + 2:pos + 16]
            if _valid_gtin(gtin):
                result["gtin"] = gtin
            pos += 16
            continue
        if ai == "17" and pos + 8 <= len(stream) and stream[pos + 2:pos + 8].isdigit():
            expiry = _gs1_expiry(stream[pos + 2:pos + 8])
            if expiry:
                result["expiry_date"] = expiry
            pos += 8
            continue
        if ai in ("10", "21"):
            end = stream.find("|", pos + 2)
            value = stream[pos + 2:end if end >= 0 else len(stream)]
            if value:
                result["batch" if ai == "10" else "serial"] = value[:40]
            pos = len(stream) if end < 0 else end + 1
            continue
        # Unknown element string: don't guess boundaries or treat arbitrary digits as a GTIN.
        break
    return result

def normalize(code):
    """Scanners and typists vary in case, stray spaces and invisible control characters (a scanner may end
    a read with Enter/Tab or wrap it in STX/ETX). The stored form is upper-case, with those removed."""
    return _CONTROL_RE.sub("", code or "").strip().upper()


def from_scanner(raw):
    """Normalize plain scans and extract the GTIN from GS1 QR/DataMatrix payloads."""
    gs1 = parse_gs1(raw)
    if gs1.get("gtin"):
        return gs1["gtin"]
    code = normalize(raw)
    if _AIM_ID_RE.match(code) and len(code) > 3:
        code = code[3:].strip()
    return code


def lookup_candidates(raw):
    """Every stored form a scanned code may be filed under, best match first.

    A UPC-A label (12 digits) is the same product as the EAN-13 that starts with 0, and some scanners
    report one while the shop filed the other. Nothing else is guessed."""
    code = from_scanner(raw)
    if not code:
        return []
    found = [code]
    if code.isdigit():
        if len(code) == 12:
            found.append("0" + code)
        elif len(code) == 13 and code.startswith("0"):
            found.append(code[1:])
    return found


def validate_text(code):
    code = normalize(code)
    if not CODE_RE.match(code):
        raise CodeError("Codes use letters, digits, '.', '_' or '-', 2 to 40 characters.")
    return code


def ean13_check_digit(first12):
    if len(first12) != 12 or not first12.isdigit():
        raise CodeError("EAN-13 needs 12 digits before the check digit.")
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def is_valid_ean13(code):
    return len(code) == 13 and code.isdigit() and ean13_check_digit(code[:12]) == code[12]


def internal_ean13(sequence):
    """Build the shop's own EAN-13 from a running number (1, 2, 3 ...)."""
    sequence = int(sequence)
    if not 1 <= sequence <= 9_999_999_999:
        raise CodeError("Internal code sequence out of range.")
    body = INTERNAL_PREFIX + f"{sequence:010d}"
    return body + ean13_check_digit(body)


def is_internal(code):
    return is_valid_ean13(code) and code.startswith(INTERNAL_PREFIX)
