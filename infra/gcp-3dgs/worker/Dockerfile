# syntax=docker/dockerfile:1.7
# Remote Site Check 3D Gaussian Splatting Worker (Cloud Run Jobs + NVIDIA L4 24GB)
# Build with INSTALL_ML_BACKENDS=0 (default) for fast smoke-test images,
# or INSTALL_ML_BACKENDS=1 for full CUDA AnySplat + Depth Anything 3 + gsplat.

FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime

ARG INSTALL_ML_BACKENDS=0

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    WEIGHTS_DIR=/mnt/weights \
    HF_HOME=/tmp/cache/huggingface \
    TORCH_HOME=/tmp/cache/torch \
    TORCH_CUDA_ARCH_LIST="8.9" \
    PATH="/opt/conda/bin:/usr/local/bin:${PATH}"

# System packages: ffmpeg, OpenCV runtime libs, git, Node.js 20, and PlayCanvas splat-transform (MIT)
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        ffmpeg \
        git \
        gnupg \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && npm install -g @playcanvas/splat-transform \
    && npm cache clean --force \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Core Python dependencies
COPY requirements.txt /app/requirements.txt
RUN python3 -m pip install --upgrade pip \
    && python3 -m pip install -r /app/requirements.txt

# Optional heavy ML backends (AnySplat for `fast`, Depth Anything 3 + gsplat for `quality`)
RUN if [ "${INSTALL_ML_BACKENDS}" = "1" ]; then \
        apt-get update && apt-get install -y --no-install-recommends \
            build-essential \
            ninja-build \
        && rm -rf /var/lib/apt/lists/* \
        && python3 -m pip install \
            "huggingface_hub>=0.25.0" \
            "safetensors>=0.4.5" \
            "einops>=0.8.0" \
            "timm>=1.0.9" \
            "omegaconf>=2.3.0" \
            "gsplat>=1.4.0" \
        && mkdir -p /opt/ml \
        && (git clone --depth 1 https://github.com/InternRobotics/AnySplat.git /opt/ml/anysplat \
            && python3 -m pip install --no-deps -e /opt/ml/anysplat || true) \
        && (git clone --depth 1 https://github.com/ByteDance-Seed/Depth-Anything-3.git /opt/ml/depth-anything-3 \
            && python3 -m pip install --no-deps -e /opt/ml/depth-anything-3 || true); \
    fi

ENV PYTHONPATH="/app:/opt/ml/anysplat:/opt/ml/depth-anything-3"

COPY reconstruct.py /app/reconstruct.py

# Create non-root user and writable scratch/cache directories
RUN groupadd --gid 1000 worker \
    && useradd --uid 1000 --gid worker --create-home --shell /bin/bash worker \
    && mkdir -p /tmp/work /tmp/cache/huggingface /tmp/cache/torch /mnt/weights \
    && chown -R worker:worker /app /tmp/work /tmp/cache

USER worker

ENTRYPOINT ["python3", "/app/reconstruct.py"]
