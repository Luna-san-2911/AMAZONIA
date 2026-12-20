"""Local image and PDF inspection with a bounded, credential-free decoder process."""
from __future__ import annotations

from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
import json
from math import isfinite
import os
from pathlib import Path
import stat
import sys

from .process import run
from .storage import Blocked

MAX_BYTES = 8_000_000
MAX_PIXELS = 12_000_000
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".gif"}
IMAGE_FORMATS = ("PNG", "JPEG", "TIFF", "WEBP", "GIF")


def inspect_file(path: Path, *, page=1, preview=False, include_text=False, _vision_png=False):
    """Return reproducible visual evidence; keep original bytes on the machine."""
    if type(page) is not int or not 1 <= page <= 250:
        raise ValueError("Artifact page must be 1–250")
    _validate_path(path)
    suffix = path.suffix.casefold()
    if suffix != ".pdf" and (page != 1 or include_text):
        raise ValueError("Page selection and text extraction are available for PDF artifacts")
    with path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if not 0 < len(raw) <= MAX_BYTES:
        raise Blocked("Artifact exceeds the decoder's byte limit")
    allow = {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allow}
    result = run([sys.executable, "-I", "-m", "amazonia.artifact_inspection", suffix, str(page),
                  str(int(preview)), str(int(include_text)), str(int(_vision_png))],
                 data=b64encode(raw).decode("ascii"), env=env, timeout=15,
                 limit=1_500_000 if _vision_png else 24_000)
    if result.code:
        raise Blocked("Artifact decoder did not complete")
    evidence = json.loads(result.stdout)
    if "error" in evidence:
        raise Blocked(evidence["error"])
    return {**evidence, "sha256": sha256(raw).hexdigest(), "size_bytes": len(raw)}


def _validate_path(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or info.st_nlink != 1 or not 0 < info.st_size <= MAX_BYTES):
        raise Blocked("Inspect one ordinary, bounded artifact file")
    suffix = path.suffix.casefold()
    if suffix not in IMAGE_SUFFIXES | {".pdf"}:
        raise Blocked("Artifact inspection supports images and PDF files")


def _raster(image, preview, vision_png):
    from PIL import Image

    width, height = image.size
    if width * height > MAX_PIXELS:
        raise Blocked("Image dimensions exceed the local pixel limit")
    pixels = image.convert("RGBA")
    coverage = pixels.getchannel("A").getbbox()
    png = None
    if vision_png:
        pixels.thumbnail((512, 512))
        rgb = Image.new("RGBA", pixels.size, "white")
        rgb.alpha_composite(pixels)
        with BytesIO() as buffer:
            rgb.convert("RGB").save(buffer, format="PNG")
            png = b64encode(buffer.getvalue()).decode("ascii")
    pixels.thumbnail((192, 192))
    flattened = Image.new("RGBA", pixels.size, "white")
    flattened.alpha_composite(pixels)
    colors = flattened.convert("RGB")
    result = {"raster_width": width, "raster_height": height, "visible_bounds": coverage,
              "sampled_channel_extrema": colors.getextrema()}
    if png is not None:
        result["vision_png"] = png
    if preview:
        span = "@%#*+=-:. "
        grid = colors.convert("L").resize((32, 16))
        result["luminance_preview"] = [
            "".join(span[grid.getpixel((col, row)) * (len(span) - 1) // 255] for col in range(32))
            for row in range(16)
        ]
    return result


def _decode(raw, suffix, number, preview, include_text, vision_png):
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    if suffix != ".pdf":
        with Image.open(BytesIO(raw), formats=IMAGE_FORMATS) as image:
            return {"format": image.format, "frame": 1, **_raster(image, preview, vision_png)}
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(raw) as document:
        pages = len(document)
        if number > pages:
            raise Blocked("The requested PDF page does not exist")
        page = document[number - 1]
        width, height = page.get_size()
        if not all(isfinite(dimension) and 0 < dimension <= 200_000 for dimension in (width, height)):
            raise Blocked("Invalid PDF page dimensions")
        bitmap = page.render(scale=min(1.0, 768 / max(width, height)))
        result = {"format": "PDF", "pages": pages, "page": number, "page_points": [width, height],
                  **_raster(bitmap.to_pil(), preview, vision_png)}
        if include_text:
            extracted = page.get_textpage()
            count = extracted.count_chars()
            result.update(text_characters=count, page_text=extracted.get_text_range(count=min(count, 1500)) if count else "")
        return result


def _main():
    try:
        suffix, page, preview, text, vision = sys.argv[1:]
        encoded = sys.stdin.buffer.read((MAX_BYTES * 4 // 3) + 8)
        raw = b64decode(encoded, validate=True)
        if not 0 < len(raw) <= MAX_BYTES:
            raise ValueError("Invalid artifact bytes")
        result = _decode(raw, suffix, int(page), preview == "1", text == "1", vision == "1")
    except ImportError:
        result = {"error": "Install the optional artifacts dependencies for local decoding"}
    except Blocked as exc:
        result = {"error": str(exc)}
    except Exception:
        result = {"error": "The local decoder could not read this artifact"}
    print(json.dumps(result))


if __name__ == "__main__":
    _main()
