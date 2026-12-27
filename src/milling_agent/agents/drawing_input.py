"""Подготовка чертежа: мелкий текст читается только на увеличенных фрагментах."""

import shutil
from pathlib import Path

from PIL import Image

MAX_EDGE = 1540  # чуть меньше 1568: крупнее Claude может уменьшить картинку сам
OVERLAP = 0.15
_IMAGES = {".png", ".jpg", ".jpeg", ".webp"}


def _scaled(image: Image.Image) -> Image.Image:
    k = min(MAX_EDGE / max(image.size), 4.0)
    size = (max(1, round(image.width * k)), max(1, round(image.height * k)))
    return image.resize(size, Image.Resampling.LANCZOS)


def tiles(image: Image.Image) -> list[tuple[str, Image.Image]]:
    """Шесть фрагментов с перекрытием, чтобы размер не разрезало границей."""
    cols, rows = (3, 2) if image.width >= image.height else (2, 3)
    w, h = image.width / cols, image.height / rows
    result = []
    for row in range(rows):
        for col in range(cols):
            box = (
                max(0, round((col - OVERLAP) * w)),
                max(0, round((row - OVERLAP) * h)),
                min(image.width, round((col + 1 + OVERLAP) * w)),
                min(image.height, round((row + 1 + OVERLAP) * h)),
            )
            result.append((f"row{row + 1}_col{col + 1}", image.crop(box)))
    return result


def prepare(drawing: Path, folder: Path) -> list[Path]:
    """Кладёт в folder лист целиком и фрагменты. PDF копирует как есть."""
    suffix = drawing.suffix.lower()
    if suffix != ".pdf" and suffix not in _IMAGES:
        raise ValueError(f"Нужен PDF, PNG, JPG или WEBP, а не {suffix or 'файл без расширения'}")
    folder.mkdir(parents=True, exist_ok=True)
    for old in (*folder.glob("sheet.*"), *folder.glob("row*_col*.png")):
        old.unlink()
    if suffix == ".pdf":
        return [Path(shutil.copyfile(drawing, folder / "sheet.pdf"))]
    with Image.open(drawing) as opened:
        image = opened.convert("RGB")
    files = []
    for name, part in [("sheet", image), *tiles(image)]:
        files.append(folder / f"{name}.png")
        _scaled(part).save(files[-1])
    return files
