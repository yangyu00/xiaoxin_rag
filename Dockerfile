# syntax=docker/dockerfile:1
# xiaoxin_rag —— 标准联网构建路径（需 Docker daemon + 可访问 python 基础镜像 / PyPI）
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# L2：依赖层单独成层，源码变更不会触发重装依赖
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# L3：应用源码（.env 等含凭据文件由 .dockerignore 排除）
COPY . .

# 根路径 "/" 是纯本地端点，不依赖 MinIO / Milvus / Embedding 外部服务；
# 不要用 /health 做健康检查，它会聚合外部服务状态并可能返回 503。
EXPOSE 33333
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:33333/', timeout=4); sys.exit(0 if r.status==200 else 1)"]

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "33333"]
