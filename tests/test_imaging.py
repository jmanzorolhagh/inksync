import cv2
import numpy as np
import pytest

from inksync.config import DEFAULTS
from inksync.imaging import detect_page, incremental, normalize, prepare, trim, warp
from tools.synthetic import page, photo


def test_perspective_recovers_math_and_faint_marks():
    photographed, corners = photo()
    result = prepare(photographed, dict(DEFAULTS["image"], quality_check=False), corners)
    expected = cv2.cvtColor(page(1344, 918), cv2.COLOR_BGR2GRAY)
    aligned = cv2.resize(result, expected.shape[::-1])
    assert aligned.ndim == 2
    for x, y in [(690, 230), (610, 302), (217, 495), (263, 655)]:
        cx, cy = round(x * 1344 / 1440), round(y * 1344 / 1440)
        region = aligned[cy-8:cy+9, cx-8:cx+18]
        assert float(np.median(region)) - float(region.min()) > 12
    dark = expected < 80
    assert np.quantile(aligned[dark], .75) < 155
    assert len(np.unique(result)) > 100
    assert abs(int(result[40, 40]) - int(result[-40, -40])) < 20


def test_page_detection_and_invalid_corners():
    photographed, corners = photo()
    detected = detect_page(photographed)
    assert detected is not None
    assert np.max(np.abs(np.asarray(detected) - corners)) < .025
    with pytest.raises(ValueError):
        warp(photographed, [corners[0]] * 4, 1024)
    with pytest.raises(ValueError):
        warp(photographed, [corners[0], corners[2], corners[1], corners[3]], 1024)


def test_quality_rejects_blank_page():
    with pytest.raises(ValueError, match="dark, blank, or blurry"):
        prepare(np.full((500, 800, 3), 230, np.uint8), DEFAULTS["image"])


def test_margin_trim_retains_an_isolated_faint_dot():
    image = np.full((200, 300), 245, np.uint8)
    image[100:110, 105:140] = 80
    image[35, 240] = 216
    result = trim(image)
    assert (result == 216).sum() == 1
    assert (result == 80).sum() == 350


def test_incremental_crops_full_width_and_detects_erasures():
    old = normalize(cv2.cvtColor(page(), cv2.COLOR_BGR2GRAY))
    changed = old.copy()
    # A few newly written marks on the next line, including a small decimal.
    cv2.putText(changed, "q = 0.25", (140, 842), cv2.FONT_HERSHEY_SIMPLEX, 1, 100, 2)
    result, cropped = incremental(old, changed)
    assert cropped and result.shape[1] == old.shape[1]
    assert result.shape[0] < old.shape[0]
    assert (result == 100).sum() >= ((changed == 100) & (old != changed)).sum()
    assert incremental(changed, old)[1]


def test_incremental_falls_back_when_no_reference_or_occluded():
    old = normalize(cv2.cvtColor(page(), cv2.COLOR_BGR2GRAY))
    occluded = old.copy()
    occluded[250:650, 300:1250] = 113
    for before, current in [(None, old), (old, old), (old, occluded)]:
        result, cropped = incremental(before, current)
        assert result is current
        assert not cropped
