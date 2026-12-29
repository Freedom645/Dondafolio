import numpy as np
import pytest

from donderfolio.adapters.vision.frame import normalize


@pytest.mark.parametrize("size", [(720, 1280), (2160, 3840), (768, 1366)])
def test_resizes_to_full_hd(size):
    image = np.full((*size, 3), (10, 20, 30), np.uint8)
    result = normalize(image)
    assert result.shape == (1080, 1920, 3)
    assert (result == (10, 20, 30)).all()


def test_full_hd_is_unchanged():
    image = np.random.default_rng(0).integers(0, 256, (1080, 1920, 3), np.uint8)
    before = image.copy()
    assert np.array_equal(normalize(image), before)


@pytest.mark.parametrize("shape", [
    (960, 1280, 3), (1200, 1920, 3), (1080, 1916, 3), (0, 0, 3), (0, 1920, 3), (1080, 1920), (1080, 1920, 4),
])
def test_rejects_other_images(shape):
    with pytest.raises(ValueError):
        normalize(np.zeros(shape, np.uint8))


def test_rejects_other_depths():
    with pytest.raises(ValueError):
        normalize(np.zeros((1080, 1920, 3), np.float32))
