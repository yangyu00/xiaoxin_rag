"""应用装配：生命周期、中间件、路由与全局异常处理。"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.api.system import router as system_router
from app.config import settings
from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.core.minio_client import AsyncMinioClient
from app.errors import register_exception_handlers
from app.services.buckets import BucketService
from app.services.collections import CollectionService
from app.services.tasks import UploadTaskStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时创建一次外部客户端并初始化资源，关闭时统一释放。"""
    logger.info("Starting FastAPI MinIO Milvus Service with pymilvus 2.5+...")

    minio = AsyncMinioClient()
    milvus = MilvusGateway()
    embedding = EmbeddingClient()
    app.state.minio = minio
    app.state.milvus = milvus
    app.state.embedding = embedding
    app.state.tasks = UploadTaskStore()

    try:
        logger.info(f"MinIO: {await minio.health_check()}")
        logger.info(f"Milvus: {await milvus.health_check()}")
        logger.info(f"Embedding API: {await embedding.health_check()}")
        await BucketService(minio).initialize_business_bucket()
        await CollectionService(milvus).initialize_collections()
    except Exception as e:
        logger.warning(f"Service initialization warning: {e}")

    yield

    logger.info("Shutting down...")
    await minio.close()
    await milvus.close()
    await embedding.close()
    logger.info("Service shutdown complete")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_TITLE,
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(system_router)
    app.include_router(api_router, prefix=settings.API_PREFIX)
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=33333,
        reload=False,
        log_level="warning",
        server_header=False,
    )
