# RetroSyn 模型服务（retrosyn-infer）CPU 镜像
#
# 构建：docker build -t retrosyn-infer .
# 运行：docker run -p 8001:8001 -v retrosyn-models:/app/models retrosyn-infer
#
# 依赖版本与 scripts/bootstrap.py 的 REQUIRED_PACKAGES / PYG_WHEEL / TORCH_INDEX 保持一致；
# 镜像构建完成后已预装全部运行依赖，容器启动无需再在线安装。

FROM python:3.10-slim-bookworm

ARG PYTORCH_INDEX=https://download.pytorch.org/whl/cpu
ARG PYG_INDEX=https://data.pyg.org/whl/torch-2.2.0+cpu.html
ARG TORCH_VERSION=2.2.2+cpu
ARG TORCHVISION_VERSION=0.17.2+cpu
# 可选：PyPI 镜像（国内构建时传 --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple）
ARG PIP_INDEX_URL

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    RETROSIN_HOST=0.0.0.0 \
    RETROSIN_MODELS_DIR=/app/models

WORKDIR /app

# 运行库：libgomp1 供 CPU 版 PyTorch 线程库使用；libxrender1/libxext6/libx11-6 供 rdkit 绘图模块加载
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl libgomp1 libxrender1 libxext6 libx11-6 \
 && rm -rf /var/lib/apt/lists/*

COPY . .

# 1) PyTorch CPU 版（torch 2.2.2+cpu / torchvision 0.17.2+cpu）
# 2) PyG 预编译扩展（torch-scatter / torch-sparse / torch-cluster，仅 PyG 索引提供匹配 torch 2.2.0+cpu 的轮子）
# 3) 其余运行时与化学依赖（列表取自 scripts/bootstrap.py，避免版本漂移）
RUN python -m pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir --extra-index-url "$PYTORCH_INDEX" \
        "torch==$TORCH_VERSION" "torchvision==$TORCHVISION_VERSION" \
 && pip install --no-cache-dir --only-binary=:all: -f "$PYG_INDEX" \
        torch-scatter torch-sparse torch-cluster \
 && python -c "import sys; sys.path.insert(0, 'scripts'); import bootstrap; skip=('torch_scatter','torch_sparse','torch_cluster','torch==','torchvision=='); print('\n'.join(s for s in bootstrap.BASE_REQUIREMENTS if not s.replace('-','_').startswith(skip)))" > /tmp/requirements.txt \
 && pip install --no-cache-dir -r /tmp/requirements.txt \
 && rm -f /tmp/requirements.txt

# 便携运行环境指针：指向镜像自带的系统 Python（start.sh 与 bootstrap.py 依赖 runtime/bin/python 判定已安装）
RUN mkdir -p runtime/bin \
 && printf '#!/bin/sh\nexec /usr/local/bin/python3 "$@"\n' > runtime/bin/python \
 && chmod +x runtime/bin/python \
 && python scripts/bootstrap.py --check

VOLUME ["/app/models", "/app/data"]
EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${RETROSIN_PORT:-8001}/v1/health" || exit 1

ENTRYPOINT ["bash", "docker/entrypoint.sh"]
