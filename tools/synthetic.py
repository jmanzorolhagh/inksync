"""Repeatable, typeset-as-ink notebook fixtures with deliberately faint marks."""

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def page(width=1440, height=1080, changed=False):
    sheet = Image.new("RGB", (width, height), (247, 241, 224))
    draw = ImageDraw.Draw(sheet)
    scale = width / 1440
    scaled = lambda x: round(x * scale)
    # Pillow ships a scalable built-in font, so the fixture needs no system fonts.
    font = ImageFont.load_default(size=max(14, scaled(41)))
    small = ImageFont.load_default(size=max(8, scaled(21)))
    for x, y, value in [
        (105, 100, "Let X be integrable.  E[X] = 0.125"),
        (108, 255, "P(X > x) = 1 - F(x)"),
        (133, 460, "lim    p  / q  = 1 / 2"),
        (120, 650, "(a + b)   = a   + 2ab + b"),
    ]:
        draw.text((scaled(x), scaled(y)), value, font=font, fill=(60, 57, 54))
    for x, y, value in [(217, 486, "n"), (312, 484, "n"), (262, 645, "2"),
                        (367, 645, "2"), (605, 645, "2")]:
        draw.text((scaled(x), scaled(y)), value, font=small, fill=(132, 125, 116))
    draw.line((scaled(571), scaled(300), scaled(665), scaled(304)),
              fill=(145, 134, 126), width=max(1, scaled(2)))
    x, y, r = scaled(690), scaled(230), max(1, scaled(2))
    draw.ellipse((x-r, y-r, x+r, y+r), fill=(161, 148, 133))
    if changed:
        draw.text((scaled(100), scaled(827)), "Hence      1 / 2  <  0.625",
                  font=font, fill=(75, 68, 60))
    return np.asarray(sheet)[:, :, ::-1].copy()


def photo(width=1920, height=1080, changed=False):
    sheet = page(round(width * .70), round(height * .85), changed)
    h, w = sheet.shape[:2]
    # The fixture uses independent output dimensions so marks do not fall off narrow crops.
    if w < 100 or h < 100:
        raise ValueError("Fixture dimensions are too small.")
    corners = np.float32([[.18, .15], [.82, .08], [.89, .89], [.12, .94]])
    matrix = cv2.getPerspectiveTransform(np.float32([[0, 0], [w-1, 0], [w-1, h-1], [0, h-1]]),
                                        corners * np.float32([width-1, height-1]))
    result = cv2.warpPerspective(sheet, matrix, (width, height), borderValue=(61, 70, 78))
    x = np.linspace(0, 1, width, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, height, dtype=np.float32)[:, None]
    gain = .93 - .36 * np.exp(-((x - .28) ** 2 + (y - .58) ** 2) / .065)
    result = np.clip(result * gain[:, :, None] * np.float32([.93, .98, 1.06]), 0, 255)
    return result.astype(np.uint8), corners.tolist()
