"""Read product rows from an explicitly requested Barcode List search."""
from html.parser import HTMLParser
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from . import external_lookup

SEARCH_URL = "https://barcode-list.com/barcode/EN/Search.htm"
USER_AGENT = "WinesPOS authorized catalog import"
REQUEST_TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
CRAWL_DELAY_SECONDS = 10
MAX_QUERY_LENGTH = 80


class BarcodeListError(Exception):
    """The search page could not be safely fetched or interpreted."""


class _SearchResultsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._table_depth = 0
        self._in_row = False
        self._in_cell = False
        self._row = []
        self._cell = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table":
            if self._table_depth:
                self._table_depth += 1
            elif "randombarcodes" in (attrs.get("class") or "").lower().split():
                self._table_depth = 1
        elif self._table_depth == 1 and tag == "tr":
            self._in_row = True
            self._row = []
        elif self._table_depth == 1 and self._in_row and tag in ("td", "th"):
            self._in_cell = True
            self._cell = []

    def handle_endtag(self, tag):
        if self._table_depth == 1 and self._in_row and tag in ("td", "th") and self._in_cell:
            self._row.append(" ".join("".join(self._cell).split()))
            self._in_cell = False
        elif self._table_depth == 1 and tag == "tr" and self._in_row:
            if len(self._row) >= 4 and self._row[1].isdigit():
                self.rows.append({
                    "barcode": self._row[1],
                    "name": self._row[2],
                    "measure": self._row[3],
                    "rating": _rating(self._row[4]) if len(self._row) > 4 else 0,
                })
            self._in_row = False
            self._row = []
        elif tag == "table" and self._table_depth:
            self._table_depth -= 1
            if self._table_depth == 0:
                self._in_row = False
                self._in_cell = False

    def handle_data(self, data):
        if self._in_cell:
            self._cell.append(data)


def _rating(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_search_results(html):
    parser = _SearchResultsParser()
    parser.feed(html)
    return parser.rows


def fetch_search_results(query):
    query = " ".join(str(query or "").split())
    if not query or len(query) > MAX_QUERY_LENGTH:
        raise BarcodeListError(f"Search query must contain 1 to {MAX_QUERY_LENGTH} characters.")

    url = f"{SEARCH_URL}?{urlencode({'barcode': query})}"
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    # The site's robots.txt requests a ten-second delay between crawler requests.
    time.sleep(CRAWL_DELAY_SECONDS)
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            final_url = urlparse(response.geturl())
            if final_url.scheme != "https" or final_url.hostname != "barcode-list.com":
                raise BarcodeListError("The search redirected outside barcode-list.com; refusing to import.")
            content_type = response.headers.get("Content-Type", "")
            if "text/html" not in content_type.lower():
                raise BarcodeListError("The search did not return an HTML page.")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise BarcodeListError(f"Could not retrieve the Barcode List search: {exc}") from exc

    if len(body) > MAX_RESPONSE_BYTES:
        raise BarcodeListError("The search response exceeded the 2 MB safety limit.")
    try:
        html = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BarcodeListError("The search response was not valid UTF-8.") from exc
    rows = parse_search_results(html)
    if not rows:
        raise BarcodeListError("No product rows were found in the search results.")
    return rows


def is_valid_barcode(value):
    return external_lookup.is_supported_gtin(value)
