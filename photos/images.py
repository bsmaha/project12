"""Turn an upload into clean JPEGs, or refuse it. Uploads are untrusted: only three decoders are allowed, the size is
checked before any pixel is decoded, and only pixels are copied into the new files."""
import io

from PIL import Image, ImageOps

FORMATS = ("JPEG", "PNG", "WEBP")
# Megapixels. Measured worst cases stay near 130 MB: a progressive JPEG needs about 10 bytes a pixel, WebP 16. Both web
# workers share 384 MB (deploy/project12.service). photos.js shrinks larger phone photos before they are sent.
MAX_MP, MAX_MP_WEBP = 12.5, 8
MIN_SIDE, MAX_SIDE = 100, 10_000
FULL, THUMB = 1600, 360  # longest side, also in static/project12/js/photos.js


class BadImage(Exception):
    """The message is for the member."""


def _jpeg(img, quality):
    out = io.BytesIO()
    img.save(out, "JPEG", quality=quality, optimize=True)
    return out.getvalue()


def clean(upload):
    """({"full": bytes, "thumb": bytes}, (width, height))."""
    try:
        with Image.open(upload, formats=FORMATS) as img:
            w, h = img.size
            limit = MAX_MP_WEBP if img.format == "WEBP" else MAX_MP
            if w * h > limit * 1_000_000 or max(w, h) > MAX_SIDE:
                raise BadImage(f"That photo has too many pixels. Use one up to {int(limit)} megapixels.")
            if min(w, h) < MIN_SIDE:
                raise BadImage("That photo is too small to compare. Use a larger one.")
            img.thumbnail((FULL, FULL))
            img = ImageOps.exif_transpose(img).convert("RGBA")
    except BadImage:
        raise
    except Exception as e:  # a hostile or broken file can fail anywhere in the decoder
        raise BadImage("That file isn't a photo we can read. Use a JPEG, PNG or WebP photo.") from e
    # A new image has no EXIF, GPS, comment, XMP or colour profile to carry over, and white replaces transparency.
    full = Image.new("RGB", img.size, "white")
    full.paste(img, mask=img.getchannel("A"))
    thumb = full.copy()
    thumb.thumbnail((THUMB, THUMB))
    return {"full": _jpeg(full, 85), "thumb": _jpeg(thumb, 80)}, full.size
