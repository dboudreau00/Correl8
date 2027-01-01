"""Pictures: metadata, a perceptual hash, readable text, and a re-encoded copy that is safe to show."""
from __future__ import annotations

import shutil
import subprocess
import warnings

from correl8.sandbox.common import Unreadable, clean_name

FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF")


def read(path: str, params: dict) -> dict:
    from PIL import ExifTags, Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 80_000_000
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    try:
        with Image.open(path, formats=FORMATS) as im:
            im.load()
            kind, size, exif = im.format, im.size, _exif(im, ExifTags)
            shown = ImageOps.exif_transpose(im).convert("RGB")
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise Unreadable("That picture is too large to open safely.") from exc
    except OSError as exc:
        raise Unreadable("That is not a picture Correl8 can open (PNG, JPEG, WebP, GIF, BMP or TIFF).") from exc
    result = {"format": kind, "width": size[0], "height": size[1], "exif": exif, "dhash": _dhash(shown)}
    shown.thumbnail((1600, 1600))
    shown.save("display.webp", "WEBP", quality=86)       # a new file: no metadata carries over
    result["display"] = "display.webp"
    # A picture that is only shown is not read for words: that costs seconds, and nobody would see them.
    result.update(_ocr(shown) if params.get("ocr", True) else {"ocr": "", "ocr_state": "off"})
    return result


def _exif(im, tags) -> dict:
    out: dict[str, str] = {}
    exif = im.getexif()
    for source, names in ((exif, tags.TAGS), (exif.get_ifd(tags.IFD.Exif), tags.TAGS)):
        for tag, value in source.items():
            name = names.get(tag, f"tag {tag}")
            if name not in ("MakerNote", "ExifOffset", "GPSInfo", "PrintImageMatching") and not isinstance(value, bytes):
                out[name] = clean_name(str(value), 300)
    gps = exif.get_ifd(tags.IFD.GPSInfo)
    try:
        lat, lon = (_degrees(gps[a], gps[b]) for a, b in ((2, 1), (4, 3)))
        out["GPSPosition"] = f"{lat:.6f}, {lon:.6f}"
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError):
        pass
    return out


def _degrees(parts, ref) -> float:
    d, m, s = (float(p) for p in parts)
    return (d + m / 60 + s / 3600) * (-1 if str(ref).upper() in ("S", "W") else 1)


def _dhash(im) -> str:
    small = im.convert("L").resize((9, 8))
    px = small.tobytes()
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = bits << 1 | (px[y * 9 + x] > px[y * 9 + x + 1])
    return f"{bits:016x}"


def _ocr(im) -> dict:
    if not shutil.which("tesseract"):
        return {"ocr": "", "ocr_state": "unavailable"}
    im.convert("L").save("ocr.png")
    have = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=20).stdout.split()
    langs = "+".join(code for code in ("eng", "rus") if code in have) or "eng"
    done = subprocess.run(["tesseract", "ocr.png", "stdout", "-l", langs, "--psm", "11"], capture_output=True, timeout=60)
    text = "\n".join(line for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip())
    return {"ocr": text[:20000], "ocr_state": "done" if done.returncode == 0 else "failed"}
