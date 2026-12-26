"""Photo uploads in the admin.

iPhones save photos as HEIC, which Pillow cannot read without pillow-heif and most
browsers cannot show. With the opener registered (CoreConfig.ready), WebImageField
accepts them and turns them into JPEG before they are stored, so the site and
Cloudinary only ever get formats every browser displays.
"""
from io import BytesIO
from pathlib import Path

from django import forms
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageOps

HEIF_FORMATS = {'HEIF', 'HEIC'}
MAX_SIDE = 2000


def register_heif_support():
    try:
        from pillow_heif import register_heif_opener
    except ImportError:  # pragma: no cover - the package is in requirements
        return
    register_heif_opener()


def heif_to_jpeg(uploaded):
    """A JPEG copy of an uploaded HEIC/HEIF photo, upright and at most 2000 px."""
    uploaded.seek(0)
    with Image.open(uploaded) as picture:
        picture = ImageOps.exif_transpose(picture)
        picture.thumbnail((MAX_SIDE, MAX_SIDE))
        if picture.mode != 'RGB':
            picture = picture.convert('RGB')
        buffer = BytesIO()
        picture.save(buffer, 'JPEG', quality=85, optimize=True)
    name = (Path(uploaded.name).stem or 'photo') + '.jpg'
    converted = SimpleUploadedFile(name, buffer.getvalue(), content_type='image/jpeg')
    converted.image = Image.open(BytesIO(buffer.getvalue()))
    return converted


class WebImageField(forms.ImageField):
    def to_python(self, data):
        upload = super().to_python(data)
        image = getattr(upload, 'image', None)
        if image is not None and image.format in HEIF_FORMATS:
            return heif_to_jpeg(upload)
        return upload
