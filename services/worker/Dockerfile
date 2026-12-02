FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app \
    OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
WORKDIR /app

COPY worker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# CPU-only PyTorch (small). On x86 the CPU wheel index is used; on ARM (Apple Silicon) the
# normal wheels are already CPU-only.
RUN if [ "$(uname -m)" = "x86_64" ]; then \
        pip install --no-cache-dir torch==2.4.1 torchvision==0.19.1 --index-url https://download.pytorch.org/whl/cpu; \
    else \
        pip install --no-cache-dir torch==2.4.1 torchvision==0.19.1; \
    fi

# Download the pretrained MobileNetV2 weights at build time so workers start fast and offline.
RUN python -c "from torchvision.models import mobilenet_v2, MobileNet_V2_Weights; mobilenet_v2(weights=MobileNet_V2_Weights.IMAGENET1K_V1)"

COPY common /app/common
COPY worker /app/worker
CMD ["python", "-m", "worker.main"]
