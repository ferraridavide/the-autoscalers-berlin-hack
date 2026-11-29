# syntax=docker/dockerfile:1.7
# Remote Site Check 3D Gaussian Splatting Worker (Cloud Run Jobs + NVIDIA L4 24GB)
# Build with INSTALL_ML_BACKENDS=0 (default) for fast smoke-test images,
# or INSTALL_ML_BACKENDS=1 for full CUDA AnySplat + Depth Anything 3 + gsplat.

FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-devel

ARG INSTALL_ML_BACKENDS=0

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    CUDA_HOME=/usr/local/cuda \
    TORCH_EXTENSIONS_DIR=/opt/torch_extensions \
    WEIGHTS_DIR=/mnt/weights \
    HF_HOME=/tmp/cache/huggingface \
    TORCH_HOME=/tmp/cache/torch \
    TORCH_CUDA_ARCH_LIST="8.9" \
    PATH="/usr/local/cuda/bin:/opt/conda/bin:/usr/local/bin:${PATH}"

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

# Optional heavy ML backends (Depth Anything 3 + prebuilt gsplat wheel + AnySplat)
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
            "addict>=2.4.0" \
            "trimesh>=4.4.0" \
            "imageio>=2.34.0" \
            "pyyaml>=6.0.1" \
            "jaxtyping>=0.2.30" \
            "rich>=13.7.0" \
            "ninja>=1.11.1" \
            "evo>=1.28.0" \
            "e3nn>=0.5.0" \
            "moviepy==1.0.3" \
            "imageio-ffmpeg>=0.4.9" \
            "pycolmap>=3.10.0" \
            "pillow_heif>=0.18.0" \
            "typer>=0.9.0" \
        && python3 -m pip install gsplat --extra-index-url https://docs.gsplat.studio/whl/pt25cu124 \
        && mkdir -p /opt/ml \
        && git clone --depth 1 https://github.com/ByteDance-Seed/depth-anything-3.git /opt/ml/depth-anything-3 \
        && python3 -m pip install --no-deps -e /opt/ml/depth-anything-3 \
        && (git clone --depth 1 https://github.com/InternRobotics/AnySplat.git /opt/ml/anysplat || true) \
        && nvcc --version \
        && python3 -c "from depth_anything_3.api import DepthAnything3; import gsplat; from gsplat.cuda._backend import _C; assert _C is not None, 'gsplat CUDA backend missing'; print('DA3_AND_GSPLAT_CUDA_OK', getattr(gsplat, '__version__', ''))"; \
    fi

ENV PYTHONPATH="/app:/opt/ml/anysplat:/opt/ml/depth-anything-3"

COPY reconstruct.py /app/reconstruct.py

# Create non-root user and writable scratch/cache directories
RUN groupadd --gid 1000 worker \
    && useradd --uid 1000 --gid worker --create-home --shell /bin/bash worker \
    && mkdir -p /tmp/work /tmp/cache/huggingface /tmp/cache/torch /mnt/weights /opt/torch_extensions \
    && chown -R worker:worker /app /tmp/work /tmp/cache /opt/torch_extensions

USER worker

ENTRYPOINT ["python3", "/app/reconstruct.py"]
