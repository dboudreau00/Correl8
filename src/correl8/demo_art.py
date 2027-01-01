"""Pictures for the demonstration case, drawn here so that none of them belongs to anybody. Every name on them is invented."""
from __future__ import annotations

import io
import math

from PIL import Image, ImageDraw, ImageFont

COPPER = {"ground": "#17110C", "deep": "#2A1C12", "main": "#C9793A", "light": "#F2C38B", "ink": "#F7EBDD", "quiet": "#A98B70"}
TIN = {"ground": "#0E1418", "deep": "#1A252C", "main": "#7F99A8", "light": "#CFDDE5", "ink": "#EAF1F5", "quiet": "#7D919C"}
MARROW = {"ground": "#101626", "deep": "#1B2947", "main": "#8FAEFF", "light": "#E8ECEF", "ink": "#F3F6FB", "quiet": "#8C9ABA"}


def _page(width: int, height: int, paper: str) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    picture = Image.new("RGB", (width * 2, height * 2), paper)          # drawn at twice the size, for smooth edges
    return picture, ImageDraw.Draw(picture)


def _png(picture: Image.Image) -> bytes:
    out = io.BytesIO()
    picture.resize((picture.width // 2, picture.height // 2), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()


def _write(draw, x: float, y: float, text: str, size: int, fill: str, *, space: float = 0, middle: bool = False, heavy: int = 0) -> None:
    font = ImageFont.load_default(size=size * 2)
    wide = sum(draw.textlength(c, font=font) + space * 2 for c in text) - space * 2
    at = x * 2 - wide / 2 if middle else x * 2
    for c in text:
        draw.text((at, y * 2), c, font=font, fill=fill, stroke_width=heavy, stroke_fill=fill)
        at += draw.textlength(c, font=font) + space * 2


def _lantern(draw, x: float, y: float, r: float, ink: dict) -> None:
    """Three nested frames round a flame. Another crew's copy of it is the look-alike in the demonstration."""
    x, y, r = x * 2, y * 2, r * 2
    for share, fill in ((1, ink["main"]), (.84, ink["ground"]), (.72, ink["main"]), (.62, ink["deep"])):
        points = [(x + r * share * math.sin(a) * .82, y - r * share * math.cos(a)) for a in (math.radians(d) for d in range(0, 360, 60))]
        draw.polygon(points, fill=fill)
    draw.polygon([(x, y - r * .44), (x + r * .25, y + r * .1), (x, y + r * .42), (x - r * .25, y + r * .1)], fill=ink["light"])
    draw.polygon([(x, y - r * .1), (x + r * .11, y + r * .16), (x, y + r * .32), (x - r * .11, y + r * .16)], fill=ink["main"])
    draw.rectangle((x - r * .2, y - r * 1.16, x + r * .2, y - r * 1.06), fill=ink["main"])


def crew_logo(ink: dict, paper: str | None = None) -> bytes:
    picture, draw = _page(720, 720, paper or ink["ground"])
    _lantern(draw, 360, 380, 260, ink)
    return _png(picture)


def crew_banner() -> bytes:
    ink = COPPER
    picture, draw = _page(1500, 420, ink["ground"])
    for n in range(26):
        draw.line((2000 + n * 44, 0, 1560 + n * 44, 840), fill=ink["deep"], width=10)
    _lantern(draw, 230, 220, 128, ink)
    _write(draw, 420, 120, "COPPER LANTERN", 84, ink["ink"], space=6, heavy=3)
    _write(draw, 424, 238, "WE KEEP THE LIGHT ON", 30, ink["main"], space=9)
    draw.rectangle((848, 600, 1180, 606), fill=ink["main"])
    return _png(picture)


def crew_thread() -> bytes:
    ink = COPPER
    picture, draw = _page(900, 1500, ink["ground"])
    draw.rectangle((0, 0, 1800, 720), fill=ink["deep"])
    _lantern(draw, 450, 170, 98, ink)
    _write(draw, 450, 292, "COPPER LANTERN", 44, ink["ink"], space=7, middle=True, heavy=2)
    y = 410
    for title, lines in (("THE CREW", ("Three people. No names, no politics.", "We answer once a day, in the evening.")),
                         ("WHO WE TAKE", ("Two years on this board or a guarantor.", "One test job before anything else.")),
                         ("RULES", ("No hospitals. No private deals.", "Everything goes through the guarantor.", "Talk to the press and you are out.")),
                         ("CONTACT", ("lantern@jabber.example.test", "First message: who sent you."))):
        draw.rectangle((140, y * 2, 152, (y + 58 + 42 * len(lines)) * 2), fill=ink["main"])
        _write(draw, 104, y, title, 28, ink["main"], space=5, heavy=1)
        for n, line in enumerate(lines):
            _write(draw, 104, y + 48 + n * 42, line, 27, ink["ink"])
        y += 108 + 42 * len(lines)
    _write(draw, 450, 1440, "INVENTED FOR A DEMONSTRATION", 18, ink["quiet"], space=5, middle=True)
    return _png(picture)


def seller_banner() -> bytes:
    ink = MARROW
    picture, draw = _page(1500, 420, ink["ground"])
    for ring in range(9):
        r = 160 + ring * 110
        draw.arc((2480 - r, 420 - r, 2480 + r, 420 + r), 100 + ring * 24, 320 + ring * 24, fill=ink["deep"], width=34)
    _write(draw, 110, 118, "vexmarrow", 104, ink["ink"], space=2, heavy=3)
    _write(draw, 118, 268, "access, checked twice", 36, ink["main"], space=3)
    return _png(picture)


def seller_advert() -> bytes:
    ink = MARROW
    picture, draw = _page(900, 1200, ink["ground"])
    draw.rectangle((0, 0, 1800, 24), fill=ink["main"])
    _write(draw, 80, 90, "OPEN LOTS", 76, ink["ink"], space=5, heavy=3)
    _write(draw, 84, 194, "october", 32, ink["main"], space=4)
    for n, (lot, what, state) in enumerate((("03", "Freight, lowlands", "open"), ("04", "Dental supply, two sites", "open"),
                                            ("02", "Print shop", "sold"), ("01", "Parcel depot", "sold"))):
        y = 300 + n * 130
        draw.line((160, y * 2, 1640, y * 2), fill=ink["deep"], width=6)
        faint = state == "sold"
        _write(draw, 84, y + 40, lot, 40, ink["quiet"] if faint else ink["main"], heavy=1)
        _write(draw, 176, y + 42, what, 36, ink["quiet"] if faint else ink["ink"])
        _write(draw, 730, y + 46, state, 28, ink["quiet"] if faint else ink["light"])
    draw.rectangle((160, 1760, 1640, 2080), fill=ink["deep"])
    _write(draw, 116, 912, "Escrow only. No private deals.", 32, ink["ink"])
    _write(draw, 116, 968, "vexmarrow@jabber.example.test", 30, ink["main"])
    _write(draw, 450, 1136, "INVENTED FOR A DEMONSTRATION", 18, ink["quiet"], space=5, middle=True)
    return _png(picture)
