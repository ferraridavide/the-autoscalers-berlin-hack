# syntax=docker/dockerfile:1.7
# Remote Site Check 3D Gaussian Splatting Worker (Cloud Run Jobs + NVIDIA L4 24GB)
# Build with INSTALL_ML_BACKENDS=0 (default) for fast smoke-test images,
# or INSTALL_ML_BACKENDS=1 for full CUDA AnySplat + Depth Anything 3 + gsplat.

# Stage 1: Pinned Node.js + PlayCanvas splat-transform (avoids curl | bash as root)
FROM node:20.19.0-bookworm-slim AS splat-tools

ARG SPLAT_TRANSFORM_VERSION=3.12.0
RUN npm install --global "@playcanvas/splat-transform@${SPLAT_TRANSFORM_VERSION}" \
    && npm cache clean --force

# Stage 2: CUDA PyTorch worker runtime
FROM pytorch/pytorch:2.5.1-cuda12.4-cudnn9-devel

ARG INSTALL_ML_BACKENDS=0
ARG INSTALL_ANYSPLAT=0
ARG DEPTH_ANYTHING_3_COMMIT=3d835ec1a5802d64a8b8b15f817a1ab54809bfe4
ARG ANYSPLAT_COMMIT=5f5e208a7dd57d52e43ea0d553a95eab526e8775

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

# System packages: ffmpeg, OpenCV runtime libs, git
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        ffmpeg \
        git \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Copy pinned Node.js runtime and PlayCanvas splat-transform from stage 1
COPY --from=splat-tools /usr/local/bin/node /usr/local/bin/node
COPY --from=splat-tools /usr/local/lib/node_modules/@playcanvas /usr/local/lib/node_modules/@playcanvas
COPY --from=splat-tools /usr/local/bin/splat-transform /usr/local/bin/splat-transform

WORKDIR /app

# Core Python dependencies
COPY requirements.txt /app/requirements.txt
RUN python3 -m pip install "pip==25.0.1" \
    && python3 -m pip install -r /app/requirements.txt

# Optional heavy ML backends (Depth Anything 3 + prebuilt gsplat wheel + optional AnySplat)
RUN if [ "${INSTALL_ML_BACKENDS}" = "1" ]; then \
        apt-get update && apt-get install -y --no-install-recommends \
            build-essential \
            ninja-build \
        && rm -rf /var/lib/apt/lists/* \
        && python3 -m pip install \
            "huggingface_hub>=0.25.0,<1.0.0" \
            "safetensors>=0.4.5,<1.0.0" \
            "einops>=0.8.0,<1.0.0" \
            "timm>=1.0.9,<2.0.0" \
            "omegaconf>=2.3.0,<3.0.0" \
            "addict>=2.4.0,<3.0.0" \
            "trimesh>=4.4.0,<5.0.0" \
            "imageio>=2.34.0,<3.0.0" \
            "pyyaml>=6.0.1,<7.0.0" \
            "jaxtyping>=0.2.30,<1.0.0" \
            "rich>=13.7.0,<15.0.0" \
            "ninja>=1.11.1,<2.0.0" \
            "evo>=1.28.0,<2.0.0" \
            "e3nn>=0.5.0,<1.0.0" \
            "moviepy==1.0.3" \
            "imageio-ffmpeg>=0.4.9,<1.0.0" \
            "pycolmap>=3.10.0,<4.0.0" \
            "pillow_heif>=0.18.0,<1.0.0" \
            "typer>=0.9.0,<1.0.0" \
        && python3 -m pip install "gsplat>=1.4.0,<2.0.0" --extra-index-url https://docs.gsplat.studio/whl/pt25cu124 \
        && mkdir -p /opt/ml/depth-anything-3 \
        && git -C /opt/ml/depth-anything-3 init \
        && git -C /opt/ml/depth-anything-3 remote add origin https://github.com/ByteDance-Seed/depth-anything-3.git \
        && git -C /opt/ml/depth-anything-3 fetch --depth 1 origin "${DEPTH_ANYTHING_3_COMMIT}" \
        && git -C /opt/ml/depth-anything-3 checkout --detach "${DEPTH_ANYTHING_3_COMMIT}" \
        && python3 -m pip install --no-deps -e /opt/ml/depth-anything-3 \
        && if [ "${INSTALL_ANYSPLAT}" = "1" ]; then \
            mkdir -p /opt/ml/anysplat \
            && git -C /opt/ml/anysplat init \
            && git -C /opt/ml/anysplat remote add origin https://github.com/InternRobotics/AnySplat.git \
            && git -C /opt/ml/anysplat fetch --depth 1 origin "${ANYSPLAT_COMMIT}" \
            && git -C /opt/ml/anysplat checkout --detach "${ANYSPLAT_COMMIT}"; \
        fi \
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
