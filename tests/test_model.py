"""Model wrapper on known images. Skipped when PyTorch is not installed on the host
(the model always runs inside the worker container; `docker compose exec worker pytest` is not needed)."""
import io

import pytest

pytest.importorskip("torch")
pytest.importorskip("torchvision")
from PIL import Image  # noqa: E402

from common.errors import InvalidImage  # noqa: E402
from worker.model import Classifier  # noqa: E402


@pytest.fixture(scope="module")
def clf():
    return Classifier(top_k=5)


def png(color):
    buf = io.BytesIO()
    Image.new("RGB", (300, 200), color).save(buf, format="PNG")
    return buf.getvalue()


def test_returns_top5_sorted_with_valid_scores(clf):
    out = clf.classify_bytes(png((120, 90, 200)))
    assert len(out) == 5
    scores = [o["score"] for o in out]
    assert scores == sorted(scores, reverse=True) and 0 < sum(scores) <= 1.0001
    assert all(isinstance(o["label"], str) and 0 <= o["class_id"] < 1000 for o in out)


def test_same_image_gives_same_prediction(clf):
    assert clf.classify_bytes(png((10, 200, 10))) == clf.classify_bytes(png((10, 200, 10)))


def test_grayscale_and_rgba_inputs_work(clf):
    for mode in ("L", "RGBA"):
        buf = io.BytesIO()
        Image.new(mode, (64, 64)).save(buf, format="PNG")
        assert len(clf.classify_bytes(buf.getvalue())) == 5


@pytest.mark.parametrize("bad", [b"", b"not an image at all", b"\xff\xd8\xff\xe0 truncated"])
def test_corrupt_bytes_raise_invalid_image(clf, bad):
    with pytest.raises(InvalidImage):
        clf.classify_bytes(bad)
