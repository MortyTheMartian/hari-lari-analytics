"""The PNG pages: chosen pages at a resolution that reads well on a phone, and the photo: pages
one under the other as one image."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

from matplotlib.figure import Figure
from PIL import Image

PNG_DPI = 150  # 1753 x 1240 px: sharp on a phone, far below Telegram's photo limits
PHOTO_LONG_SIDE = 2560  # px: Telegram scales a photo down to this on its long side


def write_png(path: Path, fig: Figure) -> Path:
    fig.savefig(path, dpi=PNG_DPI)
    return path


def write_photo(path: Path, figures: Sequence[Figure]) -> Path:
    """The pages one under the other, at the resolution that makes the long side of the image
    Telegram's limit (at most `PNG_DPI`), so the photo arrives as drawn."""
    sizes = [f.get_size_inches() for f in figures]
    width = max(w for w, _ in sizes)
    height = sum(h for _, h in sizes)
    dpi = min(PNG_DPI, PHOTO_LONG_SIDE / max(width, height))
    images = []
    for fig in figures:
        buffer = io.BytesIO()
        fig.savefig(buffer, dpi=dpi, format="png")
        images.append(Image.open(buffer).convert("RGB"))
    photo = Image.new(
        "RGB",
        (max(i.width for i in images), sum(i.height for i in images)),
        images[0].getpixel((0, 0)),
    )
    y = 0
    for image in images:
        photo.paste(image, (0, y))
        y += image.height
    photo.save(path)
    return path
