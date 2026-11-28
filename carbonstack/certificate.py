"""Retirement certificate PDF. The registry's own retirement page stays the source of truth."""
import hashlib
import textwrap
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from . import config


def render(info: dict, out_dir: Path | None = None) -> tuple[Path, str]:
    out_dir = Path(out_dir or config.CERT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{info['order_id']}.pdf"
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    w, h = A4
    y = h - 90
    c.setFont("Helvetica-Bold", 22)
    c.drawString(60, y, info.get("title", "Carbon credit retirement certificate"))
    y -= 24
    c.setFont("Helvetica", 10)
    c.drawString(60, y, "Issued by CarbonStack")
    if config.SANDBOX:
        y -= 30
        c.setFillColorRGB(0.7, 0.1, 0.1)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(60, y, "SANDBOX CERTIFICATE. Issued against a mock registry. Not a legal retirement record.")
        c.setFillColorRGB(0, 0, 0)
    rows = info.get("rows") or [
        ("Certificate / order ID", info["order_id"]),
        ("Beneficiary", info["beneficiary"]),
        ("Quantity retired", f"{info['qty_t']} tCO2e"),
        ("Project", info["project"]),
        ("Vintage", str(info["vintage"])),
        ("Registry", info["registry"]),
        ("Serial range", f"{info['serial_from']}  to  {info['serial_to']}"),
        ("Registry retirement reference", info["retirement_ref"]),
        ("Retired at (registry time)", info["retired_at"]),
        ("Retirement reason", info.get("reason") or "Voluntary retirement"),
    ]
    y -= 36
    for label, value in rows:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(60, y, label)
        c.setFont("Helvetica", 10)
        c.drawString(250, y, str(value))
        y -= 22
    if info.get("note"):
        y -= 8
        c.setFont("Helvetica-Bold", 9.5)
        for para in info["note"].split("\n"):
            for line in textwrap.wrap(para, 95) or [""]:
                c.drawString(60, y, line)
                y -= 13
            y -= 4
    c.setFont("Helvetica", 8)
    c.drawString(60, 60, "Verify the retirement on the registry's public page using the reference above.")
    c.showPage()
    c.save()
    return path, hashlib.sha256(path.read_bytes()).hexdigest()
