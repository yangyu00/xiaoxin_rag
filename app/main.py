from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
import logging

from app.config import settings
from app.core.minio_client import AsyncMinioClient
from app.core.milvus_client import MyAsyncMilvusClient
from app.core.embeddings_api import AsyncEmbeddingAPI
from app.api.v1 import api_router
from app.services.milvus_op.collection_service import CollectionService
from app.services.minio_op.bucket_service import BucketService

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # 启动时
    logger.info("🚀 Starting FastAPI MinIO Milvus Service with pymilvus 2.5+...")

    # 初始化客户端
    minio_client = AsyncMinioClient()
    milvus_client = MyAsyncMilvusClient()
    embedding_api = AsyncEmbeddingAPI()

    # 健康检查
    try:
        # 检查 MinIO
        minio_health = await minio_client.health_check()
        logger.info(f"✅ MinIO: {minio_health}")

        # 检查 Milvus
        milvus_health = await milvus_client.health_check()
        logger.info(f"✅ Milvus: {milvus_health}")

        # 检查 Embedding API
        api_health = await embedding_api.health_check()
        logger.info(f"✅ Embedding API: {api_health}")

        # 确保 Minio 桶存在
        bucket_service = BucketService()
        await bucket_service.initialize_business_bucket()

        # 确保 Milvus 集合存在
        collection_service = CollectionService()
        await collection_service.initialize_collections()

    except Exception as e:
        logger.warning(f"⚠️ Service initialization warning: {e}")

    yield

    # 关闭时
    logger.info("🛑 Shutting down...")
    await minio_client.close()
    await milvus_client.close()
    await embedding_api.close()
    logger.info("👋 Service shutdown complete")


# 创建 FastAPI 应用
app = FastAPI(
    title=settings.APP_TITLE,
    version=settings.APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc"
)

# 添加 CORS 中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 生产环境应限制来源
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(api_router, prefix=settings.API_PREFIX)


# 健康检查端点
@app.get("/health")
async def health_check(
        minio_client: AsyncMinioClient = Depends(AsyncMinioClient),
        milvus_client: MyAsyncMilvusClient = Depends(MyAsyncMilvusClient),
        embedding_api: AsyncEmbeddingAPI = Depends(AsyncEmbeddingAPI),
):
    """健康检查端点"""
    try:
        minio_health = await minio_client.health_check()
        milvus_health = await milvus_client.health_check()
        api_health = await embedding_api.health_check()

        services = {
            "minio": minio_health,
            "milvus": milvus_health,
            "embedding_api": api_health
        }

        all_healthy = (
                minio_health.get("status") == "healthy" and
                milvus_health.get("status") == "healthy" and
                api_health.get("status") == "healthy"
        )

        return {
            "status": "healthy" if all_healthy else "degraded",
            "service": settings.APP_TITLE,
            "version": settings.APP_VERSION,
            "embedding_api": settings.EMBEDDING_API_URL,
            "milvus_uri": settings.MILVUS_URI,
            "services": services
        }
    except Exception as e:
        logger.error(f"Health check failed: {e}")
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "service": settings.APP_TITLE,
                "error": str(e)
            }
        )


# 根路径
@app.get("/")
async def root():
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
            "file_management": f"{settings.API_PREFIX}/files/"
        }
    }


# 全局异常处理
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    logger.error(f"Validation error: {exc}")
    return JSONResponse(
        status_code=400,
        content={"detail": exc.errors(), "body": exc.body},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request, exc):
    logger.error(f"HTTP error {exc.status_code}: {exc.detail}")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


@app.exception_handler(Exception)
async def general_exception_handler(request, exc):
    import traceback
    logger.error(f"Unhandled exception: {exc}\n{traceback.format_exc()}")

    return JSONResponse(
        status_code=500,
        content={
            "detail": "Internal server error",
            "error": str(exc)
        },
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=33333,
        reload=False,
        log_level="warning",
        server_header=False
    )