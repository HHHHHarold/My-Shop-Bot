"""Assemble jusqu'à quatre photos en une seule image.

Telegram n'accepte pas de boutons sous un album : une image unique garde les photos, le texte
et les boutons dans le même message.
"""
import io
import logging

from PIL import Image, ImageOps

from .collecte import ErreurCollecte

log = logging.getLogger(__name__)

ECART = 10
# Nombre de photos -> cases (x, y, largeur, hauteur), au format 3:4 des photos Vinted
CASES = {
    2: [(0, 0, 600, 800), (600 + ECART, 0, 600, 800)],
    3: [(0, 0, 900, 1200 + ECART), (900 + ECART, 0, 450, 600),
        (900 + ECART, 600 + ECART, 450, 600)],
    4: [(0, 0, 600, 800), (600 + ECART, 0, 600, 800),
        (0, 800 + ECART, 600, 800), (600 + ECART, 800 + ECART, 600, 800)],
}


def assembler(images: list[bytes]) -> bytes | None:
    """Une image JPEG, ou None s'il y a moins de deux photos lisibles."""
    photos = []
    for brut in images[:4]:
        try:
            photo = Image.open(io.BytesIO(brut))
            photo.draft("RGB", (900, 1200))  # décodage réduit, bien plus rapide
            photos.append(ImageOps.exif_transpose(photo).convert("RGB"))
        except Exception as e:  # Pillow en lève de toutes sortes ; une photo ne bloque rien
            log.warning("Photo illisible : %s", e)
    if len(photos) < 2:
        return None
    cases = CASES[len(photos)]
    fond = Image.new("RGB", (max(x + w for x, _, w, _ in cases),
                             max(y + h for _, y, _, h in cases)), "white")
    for photo, (x, y, w, h) in zip(photos, cases):
        fond.paste(ImageOps.fit(photo, (w, h)), (x, y))
    sortie = io.BytesIO()
    fond.save(sortie, "JPEG", quality=85)
    return sortie.getvalue()


def montage(client, urls: list[str]) -> bytes | None:
    images = []
    for url in urls[:4]:
        try:
            images.append(client.image(url))
        except ErreurCollecte as e:
            log.warning("Photo non lue : %s", e)
    return assembler(images)
