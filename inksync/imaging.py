"""Conservative correction for photographs of mathematical work."""

import cv2
import numpy as np


def fit(image, max_side):
    factor = min(1, max_side / max(image.shape[:2]))
    if factor == 1:
        return image
    height, width = image.shape[:2]
    return cv2.resize(image, (max(1, round(width * factor)), max(1, round(height * factor))),
                      interpolation=cv2.INTER_AREA)


def gray(image):
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image


def sharpness(image):
    sample = gray(fit(image, 1200))
    return float(cv2.Laplacian(sample, cv2.CV_32F).var())


def order_corners(points):
    points = np.asarray(points, np.float32).reshape(4, 2)
    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    points = points[np.argsort(angles)]
    start = (points[:, 0] + points[:, 1]).argmin()
    return np.roll(points, -start, axis=0)


def warp(image, corners, max_side):
    height, width = image.shape[:2]
    points = np.asarray(corners, np.float32).reshape(4, 2)
    if (not np.isfinite(points).all() or (points < 0).any() or (points > 1).any()
            or not cv2.isContourConvex(points) or abs(cv2.contourArea(points)) < .015):
        raise ValueError("Select four separated corners in clockwise order.")
    source = points * [width - 1, height - 1]
    top, right, bottom, left = np.linalg.norm(source - np.roll(source, -1, axis=0), axis=1)
    out_w, out_h = max(top, bottom), max(left, right)
    factor = min(1, max_side / max(out_w, out_h))
    out_w, out_h = max(2, round(out_w * factor)), max(2, round(out_h * factor))
    dest = np.float32([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]])
    transform = cv2.getPerspectiveTransform(source.astype(np.float32), dest)
    return cv2.warpPerspective(image, transform, (out_w, out_h),
                               flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def detect_page(image):
    sample = fit(gray(image), 960)
    blurred = cv2.GaussianBlur(sample, (5, 5), 0)
    edges = cv2.morphologyEx(cv2.Canny(blurred, 35, 105), cv2.MORPH_CLOSE,
                             np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    height, width = sample.shape[:2]
    margin = 3
    for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:10]:
        area = cv2.contourArea(contour) / sample.size
        if not .35 <= area <= .94:
            continue
        corners = cv2.approxPolyDP(contour, .02 * cv2.arcLength(contour, True), True)
        if len(corners) != 4 or not cv2.isContourConvex(corners):
            continue
        points = order_corners(corners)
        if ((points.min(axis=0) <= margin).any()
                or (points.max(axis=0) >= [width - margin, height - margin]).any()):
            continue
        return (points / [width - 1, height - 1]).tolist()
    return None


def normalize(image):
    # Estimate illumination from a low-resolution upper envelope. Never binarize the output.
    small = fit(image, 320)
    kernel_size = max(9, (min(small.shape[:2]) // 15) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    envelope = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    envelope = cv2.GaussianBlur(envelope, (0, 0), kernel_size / 4)
    height, width = image.shape[:2]
    background = cv2.resize(envelope, (width, height)).astype(np.float32)
    source = image.astype(np.float32)
    # Divide each channel independently for paper-relative white balance.
    gain = np.clip(242 / np.maximum(background, 75), .8, 2.25)
    corrected = source * gain
    corrected += .20 * np.minimum(corrected - 238, 0)
    corrected = np.clip(corrected, 0, 255).astype(np.uint8)
    soft = cv2.GaussianBlur(corrected, (0, 0), .75)
    return cv2.addWeighted(corrected, 1.16, soft, -.16, 0)


def trim(image):
    # Project all candidate ink, including isolated dots, then leave large margins.
    mono = gray(image)
    mask = mono < 224
    ys, xs = np.where(mask)
    if xs.size < 10:
        return image
    height, width = mono.shape
    x_pad, y_pad = round(width * .08), round(height * .08)
    return image[max(0, ys.min()-y_pad):ys.max()+y_pad+1,
                 max(0, xs.min()-x_pad):xs.max()+x_pad+1]


def prepare(image, options, corners=None):
    max_side = int(options["max_side"])
    if not 512 <= max_side <= 8000:
        raise ValueError("image.max_side must be between 512 and 8000.")
    if corners is None and options.get("auto_page"):
        corners = detect_page(image)
    aligned = warp(image, corners, max_side) if corners is not None else fit(image, max_side)
    mono = gray(aligned)
    if options.get("quality_check", True):
        low, middle, high = np.percentile(fit(mono, 320), [2, 50, 98])
        if high < 65 or middle < 45 or high - low < 4 or sharpness(mono) < options["min_sharpness"]:
            raise ValueError("Image is dark, blank, or blurry. Check lighting and focus (F9 for raw).")
    return normalize(mono if options["grayscale"] else aligned)


def incremental(previous, current):
    """Return a full-width band only when registration and the diff agree."""
    if previous is None or previous.shape != current.shape:
        return current, False
    before, after = (fit(gray(frame), 960) for frame in (previous, current))
    rows, cols = after.shape
    if min(rows, cols) < 100:
        return current, False
    identity = np.eye(2, 3, dtype=np.float32)
    try:
        score, transform = cv2.findTransformECC(
            before, after, identity, cv2.MOTION_EUCLIDEAN,
            (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 45, 1e-5), None, 5
        )
    except cv2.error:
        return current, False
    if score < .84 or abs(transform[0, 1]) > .03 or np.max(np.abs(transform[:, 2])) > 18:
        return current, False
    aligned = cv2.warpAffine(after, transform, (cols, rows),
                             flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                             borderMode=cv2.BORDER_REPLICATE)
    # Include erasures and additions. Use the mask solely to locate candidate rows.
    diff = cv2.absdiff(before, aligned)
    limit = max(11, float(np.median(diff)) * 4)
    mask = (diff > limit).astype(np.uint8)
    if mask.mean() > .035 or any(edge.mean() > .06 for edge in
                                (mask[:12], mask[-12:], mask[:, :12], mask[:, -12:])):
        return current, False
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    changes = [stat for stat in stats[1:count] if stat[cv2.CC_STAT_AREA] >= 3]
    if not changes:
        return current, False
    scale = current.shape[0] / rows
    low = min(stat[cv2.CC_STAT_TOP] for stat in changes)
    high = max(stat[cv2.CC_STAT_TOP] + stat[cv2.CC_STAT_HEIGHT] for stat in changes)
    # Isolated changes outside the band are ambiguous, so send the complete page.
    residual = mask.copy()
    residual[max(0, low - 10):high + 10] = 0
    if residual.sum() > 4:
        return current, False
    pad = max(45, round(rows * .17))
    top, bottom = max(0, low - pad), min(rows, high + pad)
    if bottom - top >= rows * .83:
        return current, False
    return current[int(top * scale):min(current.shape[0], round(bottom * scale) + 1)], True
