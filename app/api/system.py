"""系统级接口：健康聚合与根路径。"""

import asyncio
import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.config import settings
from app.dependencies import get_embedding, get_milvus, get_minio
from app.constants import DEGRADED, HEALTHY, UNHEALTHY

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health_check(
        minio_client=Depends(get_minio),
        milvus_client=Depends(get_milvus),
        embedding_api=Depends(get_embedding),
):
    """健康检查端点"""
    try:
        checks = await asyncio.gather(
            minio_client.health_check(),
            milvus_client.health_check(),
            embedding_api.health_check(),
            return_exceptions=True,
        )
        # 任一探针自身抛错时沿用原来的 503 分支，保持外部契约不变
        for result in checks:
            if isinstance(result, BaseException):
                raise result
        services = dict(zip(("minio", "milvus", "embedding_api"), checks))
        all_healthy = all(item.get("status") == HEALTHY for item in services.values())
        return {
            "status": HEALTHY if all_healthy else DEGRADED,
            "service": settings.APP_TITLE,
            "version": settings.APP_VERSION,
            "embedding_api": settings.EMBEDDING_API_URL,
            "milvus_uri": settings.MILVUS_URI,
            "services": services,
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return JSONResponse(
            status_code=503,
            content={"status": UNHEALTHY, "service": settings.APP_TITLE, "error": str(e)},
        )


@router.get("/")
async def root():
    # endpoints 中的历史路径为兼容既有调用方保留，实际业务路由见 api/router.py
    return {
        "service": settings.APP_TITLE,
        "version": settings.APP_VERSION,
        "description": "File upload and vector search service with MinIO, Milvus and External Embedding API",
        "embedding_api": settings.EMBEDDING_API_URL,
        "milvus_client": "pymilvus 2.5+ async",
        "endpoints": {
            "docs": "/docs",
            "health": "/health",
            "milvus_stats": "/milvus/stats",
            "upload_excel": f"{settings.API_PREFIX}/upload/excel",
            "semantic_search": f"{settings.API_PREFIX}/search/",
            "file_management": f"{settings.API_PREFIX}/files/",
        },
    }
