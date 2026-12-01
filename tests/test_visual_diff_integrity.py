"""Visual comparisons must preserve alpha, color and dimension changes."""

import pytest

Image = pytest.importorskip("PIL.Image", reason="requires the visual-diff extra")

from local_ai_hub.visual_diff_verifier import verify_visual_diff


def test_alpha_only_disappearance_is_a_regression():
    before = Image.new("RGBA", (20, 20), (255, 0, 0, 255))
    after = Image.new("RGBA", (20, 20), (255, 0, 0, 0))
    result = verify_visual_diff(before, after)
    assert not result.identical
    assert result.changed_pixel_ratio == 1.0
    assert result.bounding_box == (0, 0, 20, 20)


def test_blue_channel_change_is_not_lost_to_luminance_conversion():
    before = Image.new("RGB", (20, 20), (0, 0, 0))
    after = Image.new("RGB", (20, 20), (0, 0, 50))
    result = verify_visual_diff(before, after)
    assert not result.identical
    assert result.changed_pixel_ratio == 1.0


@pytest.mark.parametrize("color", [(255, 255, 255, 255), (0, 0, 0, 0)])
def test_changed_canvas_size_is_always_reported(color):
    result = verify_visual_diff(
        Image.new("RGBA", (10, 10), color),
        Image.new("RGBA", (20, 20), color),
        tolerance_ratio=1.0,
    )
    assert not result.identical
    assert "dimensions changed" in result.semantic_verdict


def test_invisible_rgb_metadata_does_not_create_a_regression():
    before = Image.new("RGBA", (20, 20), (255, 0, 0, 0))
    after = Image.new("RGBA", (20, 20), (0, 255, 0, 0))
    result = verify_visual_diff(before, after)
    assert result.identical
    assert result.changed_pixel_ratio == 0
    assert result.bounding_box is None


@pytest.mark.parametrize("tolerance", [-1, 1.1, float("nan"), float("inf"), True, "0.1"])
def test_invalid_tolerance_is_rejected(tolerance):
    image = Image.new("RGB", (10, 10))
    with pytest.raises(ValueError, match="tolerance_ratio"):
        verify_visual_diff(image, image, tolerance_ratio=tolerance)


def test_empty_images_are_rejected():
    with pytest.raises(ValueError, match="nonzero dimensions"):
        verify_visual_diff(Image.new("RGB", (0, 1)), Image.new("RGB", (1, 1)))
