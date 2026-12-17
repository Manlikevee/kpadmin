"""Event flyer uploads: checked and compressed the same way as gallery photos."""
import secrets
import struct
from io import BytesIO
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.utils.text import slugify
from PIL import Image, ImageOps, UnidentifiedImageError

from .gallery import MAX_UPLOAD_BYTES, SUPPORTED_IMAGE_HINT

# Smaller than gallery photos so link previews (WhatsApp and others) load the flyer quickly.
FLYER_MAX_EDGE = 1600
# Lower than the gallery's limit: decoding a huge picture can use more memory than shared hosting allows.
FLYER_MAX_PIXELS = 40_000_000


def prepare_event_flyer(upload):
    """Return the upload as a resized JPEG, or raise ValidationError if it is not a usable image."""
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError("The flyer must be 20 MB or smaller.")
    try:
        upload.seek(0)
        with Image.open(upload) as opened:
            if opened.width * opened.height > FLYER_MAX_PIXELS:
                raise ValidationError("The flyer's dimensions are too large.")
            image = ImageOps.exif_transpose(opened).copy()
            image.thumbnail((FLYER_MAX_EDGE, FLYER_MAX_EDGE), Image.Resampling.LANCZOS)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")
            output = BytesIO()
            image.save(output, format="JPEG", quality=85, optimize=True, progressive=True)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError):
        raise ValidationError(
            f"This file could not be read as an image. Supported formats: {SUPPORTED_IMAGE_HINT}."
        )
    # Plain ASCII name with a random ending: safe on any server and not guessable from the original file name.
    stem = slugify(Path(upload.name).stem)[:60] or "event-flyer"
    return ContentFile(output.getvalue(), name=f"{stem}-{secrets.token_hex(4)}.jpg")
