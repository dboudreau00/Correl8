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
            kind, size, (exif, fields) = im.format, im.size, _exif(im, ExifTags)
            shown, ground = _as_shown(ImageOps.exif_transpose(im))
            frames = _frames(im)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise Unreadable("That picture is too large to open safely.") from exc
    except OSError as exc:
        raise Unreadable("That is not a picture Correl8 can open (PNG, JPEG, WebP, GIF, BMP or TIFF).") from exc
    result = {"format": kind, "width": size[0], "height": size[1], "exif": exif, "exif_fields": fields, "dhash": _dhash(shown), "frames": frames, "ground": ground}
    shown.thumbnail((1600, 1600))
    shown.save("display.webp", "WEBP", quality=86)       # a new file: no metadata carries over
    result["display"] = "display.webp"
    # A picture that is only shown is not read for words: that costs seconds, and nobody would see them.
    result.update(_ocr(shown) if params.get("ocr", True) else {"ocr": "", "ocr_state": "off"})
    return result


def _frames(im) -> int:
    try:
        return max(1, int(getattr(im, "n_frames", 1)))
    except Exception:  # noqa: BLE001 - counting reads the rest of the file, which may be cut short
        return 1


def _as_shown(im):
    """(the picture as a viewer shows it, the ground it was laid on or ""). What is transparent is not seen, so its colours are not shown either. The ground is
    dark where what can be seen is light, or a white logo would vanish."""
    from PIL import Image, ImageStat
    if im.mode.startswith("I") or im.mode == "F":               # more than 8 bits for each point. Cutting them off would leave white
        im = im.convert("F")
        low, high = im.getextrema()
        most = 255 if high <= 255 and low >= 0 else 65535 if high <= 65535 and low >= 0 else 0
        im = im.point(lambda v: v * (255 / most)) if most else im.point(lambda v: v * (255 / ((high - low) or 1)) - low * (255 / ((high - low) or 1)))
        return im.convert("L").convert("RGB"), ""
    if not ("A" in im.getbands() or "a" in im.getbands() or "transparency" in im.info):
        return im.convert("RGB"), ""
    im = im.convert("RGBA")
    alpha = im.getchannel("A")
    if alpha.getextrema()[0] == 255:
        return im.convert("RGB"), ""
    seen = alpha.point(lambda v: 255 if v > 32 else 0)
    light = seen.getextrema()[1] > 0 and ImageStat.Stat(im.convert("RGB").convert("L"), seen).mean[0] > 200
    ground = Image.new("RGBA", im.size, (32, 34, 38, 255) if light else (255, 255, 255, 255))
    return Image.alpha_composite(ground, im).convert("RGB"), "dark" if light else "white"


#: More metadata than any camera writes. All of it stays in the original.
MOST_FIELDS = 200


def _exif(im, tags) -> tuple[dict, int]:
    """(the first fields by name, how many there are)."""
    out: dict[str, str] = {}
    count = 0
    exif = im.getexif()
    for source, names in ((exif, tags.TAGS), (exif.get_ifd(tags.IFD.Exif), tags.TAGS)):
        for tag, value in source.items():
            name = names.get(tag, f"tag {tag}")
            if name not in ("MakerNote", "ExifOffset", "GPSInfo", "PrintImageMatching") and not isinstance(value, bytes):
                count += 1
                if len(out) < MOST_FIELDS:
                    out[name] = clean_name(str(value)[:1000], 300)
    gps = exif.get_ifd(tags.IFD.GPSInfo)
    try:
        lat, lon = (_degrees(gps[a], gps[b]) for a, b in ((2, 1), (4, 3)))
        out["GPSPosition"] = f"{lat:.6f}, {lon:.6f}"
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError):
        pass
    return out, max(count, len(out))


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
