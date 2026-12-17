"""Printer helper: list the Windows printers and send a test slip.

    WinesPOS.exe printers                      list printer names (use one as WINESPOS_RECEIPT_PRINTER)
    WinesPOS.exe printers --test "EPSON TM-T20"

With WINESPOS_RECEIPT_PRINTER set, the POS window prints receipts straight to that printer with no dialog.
Without it, the normal Windows print dialog appears (works with any printer).
"""
import argparse
import os
import sys


# Xprinter XP-Q80B / ESC-POS default: connector pin 2, 50 ms ON, 500 ms OFF.
# ESC p uses 2 ms units: 1B 70 m t1 t2. Pin 5 can be selected if the drawer
# cable is wired to the alternate kick-out pin.
DRAWER_PULSE = b"\x1b\x70\x00\x19\xfa"

def drawer_pulse_from_environment():
    pin = os.environ.get("WINESPOS_DRAWER_PIN", "2").strip()
    on_ms = int(os.environ.get("WINESPOS_DRAWER_ON_MS", "50"))
    off_ms = int(os.environ.get("WINESPOS_DRAWER_OFF_MS", "500"))
    if pin not in ("2", "5"):
        raise ValueError("WINESPOS_DRAWER_PIN must be 2 or 5.")
    if not (2 <= on_ms <= 510 and 2 <= off_ms <= 510):
        raise ValueError("Drawer pulse timings must be between 2 and 510 milliseconds.")
    if on_ms % 2 or off_ms % 2:
        raise ValueError("Drawer pulse timings must be even numbers of milliseconds.")
    return bytes((0x1B, 0x70, 0 if pin == "2" else 1, on_ms // 2, off_ms // 2))


def list_printers():
    from PySide6.QtPrintSupport import QPrinterInfo
    return QPrinterInfo.availablePrinterNames()


def classify_printer_status(printer_name, available_names, state_name):
    if not printer_name:
        return "unconfigured"
    if printer_name not in available_names:
        return "offline"
    if state_name in ("Error", "Aborted"):
        return "attention"
    if state_name in ("Idle", "Active"):
        return "ready"
    return "unknown"


def local_printer_status(printer_name):
    from PySide6.QtPrintSupport import QPrinterInfo

    name = printer_name.strip()
    if not name:
        return "unconfigured"
    available_names = QPrinterInfo.availablePrinterNames()
    if name not in available_names:
        return "offline"
    info = QPrinterInfo.printerInfo(name)
    if info.isNull():
        return "offline"
    return classify_printer_status(name, available_names, info.state().name)


def test_print(name):
    from PySide6.QtGui import QPainter
    from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
    if name not in QPrinterInfo.availablePrinterNames():
        raise ValueError(f"No printer called '{name}'. Run 'printers' to see the exact names.")
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setPrinterName(name)
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("The printer would not start. Is it on, with paper?")
    painter.drawText(100, 200, "WINES & SPIRITS POS")
    painter.drawText(100, 400, "Printer test: if you can read this, receipts will print.")
    painter.end()


def open_cash_drawer(printer_name):
    if not isinstance(printer_name, str) or not printer_name.strip() or "\x00" in printer_name:
        raise ValueError("A valid receipt printer name is required to open the cash drawer.")
    if os.name != "nt":
        raise RuntimeError("Cash drawer pulses are supported only by the Windows receipt-printer service.")

    import ctypes
    from ctypes import wintypes

    class DocInfo1(ctypes.Structure):
        _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR),
                    ("pDatatype", wintypes.LPWSTR)]

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    winspool.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p]
    winspool.OpenPrinterW.restype = wintypes.BOOL
    winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(DocInfo1)]
    winspool.StartDocPrinterW.restype = wintypes.DWORD
    winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.StartPagePrinter.restype = wintypes.BOOL
    winspool.WritePrinter.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD)]
    winspool.WritePrinter.restype = wintypes.BOOL
    winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
    winspool.EndPagePrinter.restype = wintypes.BOOL
    winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
    winspool.EndDocPrinter.restype = wintypes.BOOL
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    winspool.ClosePrinter.restype = wintypes.BOOL

    handle = wintypes.HANDLE()
    if not winspool.OpenPrinterW(printer_name.strip(), ctypes.byref(handle), None):
        raise ctypes.WinError(ctypes.get_last_error(), "Could not open the configured receipt printer.")

    document_started = False
    page_started = False
    try:
        info = DocInfo1("WinesPOS cash drawer", None, "RAW")
        if not winspool.StartDocPrinterW(handle, 1, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error(), "Could not start a cash drawer printer job.")
        document_started = True
        if not winspool.StartPagePrinter(handle):
            raise ctypes.WinError(ctypes.get_last_error(), "Could not start a cash drawer printer page.")
        page_started = True
        pulse = drawer_pulse_from_environment()
        payload = ctypes.create_string_buffer(pulse)
        written = wintypes.DWORD()
        if not winspool.WritePrinter(handle, payload, len(pulse), ctypes.byref(written)):
            raise ctypes.WinError(ctypes.get_last_error(), "Could not send the cash drawer pulse.")
        if written.value != len(pulse):
            raise RuntimeError("The printer accepted only part of the cash drawer pulse.")
        if not winspool.EndPagePrinter(handle):
            page_started = False
            raise ctypes.WinError(ctypes.get_last_error(), "Could not finish the cash drawer printer page.")
        page_started = False
        if not winspool.EndDocPrinter(handle):
            document_started = False
            raise ctypes.WinError(ctypes.get_last_error(), "Could not finish the cash drawer printer job.")
        document_started = False
    finally:
        if page_started:
            winspool.EndPagePrinter(handle)
        if document_started:
            winspool.EndDocPrinter(handle)
        winspool.ClosePrinter(handle)


def main(argv=None):
    p = argparse.ArgumentParser(description="Printer helper")
    p.add_argument("--test", metavar="NAME", help="Print a short test slip on this printer.")
    p.add_argument("--drawer-test", metavar="NAME", help="Send a cash-drawer kick pulse to this printer.")
    a = p.parse_args(argv)
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication(sys.argv[:1])
    try:
        if a.test and a.drawer_test:
            raise ValueError("Choose either --test or --drawer-test, not both.")
        if a.test:
            test_print(a.test)
            print(f"Test slip sent to '{a.test}'.")
        elif a.drawer_test:
            open_cash_drawer(a.drawer_test)
            print(f"Cash drawer pulse sent through '{a.drawer_test}'.")
        else:
            names = list_printers()
            print("\n".join(names) if names else "No printers are installed on this PC.")
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
