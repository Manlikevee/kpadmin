from io import BytesIO
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps, UnidentifiedImageError

try:  # iPhone photos (.heic/.heif); optional so the project still boots without it
    from pillow_heif import register_heif_opener
except ImportError:  # pragma: no cover - depends on the installed environment
    register_heif_opener = None
else:
    register_heif_opener()

from .models import GalleryImage

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 80_000_000
MAX_IMAGE_EDGE = 2000
SUPPORTED_IMAGE_HINT = (
    "JPG, PNG, WebP, GIF, BMP, TIFF or HEIC/HEIF"
    if register_heif_opener is not None
    else "JPG, PNG, WebP, GIF, BMP or TIFF"
)


def resolve_gallery_branch(name):
    """Resolve a human-entered branch name without silently guessing."""
    name = (name or "").strip()
    if not name:
        return None
    from .models import Branch

    exact = Branch.objects.filter(name__iexact=name)
    if exact.count() == 1:
        return exact.first()
    matches = list(Branch.objects.filter(name__icontains=name).order_by("name")[:6])
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValidationError({"branch": [
            f"More than one campus matches '{name}'. Use a more specific campus name.",
            *[branch.name for branch in matches],
        ]})
    raise ValidationError({"branch": [f"No church campus matching '{name}' was found."]})


def save_gallery_image(upload, *, title, category, branch=None):
    """Validate, resize, and JPEG-compress an image before storing it."""
    if upload.size > MAX_UPLOAD_BYTES:
        raise ValidationError(f"{upload.name}: images must be 20 MB or smaller before compression.")
    try:
        upload.seek(0)
        with Image.open(upload) as opened:
            if opened.width * opened.height > MAX_IMAGE_PIXELS:
                raise ValidationError(f"{upload.name}: image dimensions are too large.")
            image = ImageOps.exif_transpose(opened).copy()
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, "white")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")
            output = BytesIO()
            image.save(output, format="JPEG", quality=86, optimize=True, progressive=True)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValidationError(
            f"{upload.name}: this file could not be read as an image. Supported formats: {SUPPORTED_IMAGE_HINT}."
        )

    title = (title or Path(upload.name).stem or "Church photo").strip()[:180]
    item = GalleryImage(title=title, category=category, branch=branch)
    item.image = ContentFile(output.getvalue(), name=f"{Path(upload.name).stem[:140] or 'gallery-photo'}.jpg")
    return item
