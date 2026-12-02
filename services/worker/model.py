"""Pretrained MobileNetV2 (ImageNet) on CPU. No training is done anywhere in this project."""
import io
import logging

import torch
from PIL import Image
from torchvision.models import MobileNet_V2_Weights, mobilenet_v2

from common.errors import InvalidImage

log = logging.getLogger("model")


class Classifier:
    def __init__(self, top_k: int = 5, threads: int = 1):
        torch.set_num_threads(threads)  # one vCPU per worker, so runs are comparable
        weights = MobileNet_V2_Weights.IMAGENET1K_V1
        self._model = mobilenet_v2(weights=weights).eval()
        self._preprocess = weights.transforms()
        self._categories = weights.meta["categories"]
        self._top_k = top_k

    def classify_bytes(self, data: bytes) -> list:
        """Return the top-k labels as [{label, class_id, score}, ...], best first."""
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
            image = image.convert("RGB")
        except Exception as exc:  # corrupt or not an image
            raise InvalidImage(str(exc)) from exc
        x = self._preprocess(image).unsqueeze(0)
        with torch.inference_mode():
            probs = torch.softmax(self._model(x)[0], dim=0)
        scores, indices = torch.topk(probs, self._top_k)
        return [
            {"label": self._categories[int(i)], "class_id": int(i), "score": round(float(s), 5)}
            for s, i in zip(scores, indices)
        ]

    def warm_up(self) -> None:
        """Run one dummy image so the first real job is not slower than the rest."""
        buf = io.BytesIO()
        Image.new("RGB", (224, 224), (128, 128, 128)).save(buf, format="JPEG")
        self.classify_bytes(buf.getvalue())
