from fastapi import APIRouter
from app.api.v1.minio_op import router as minio_router
from app.api.v1.milvus_op import router as milvus_router
from app.api.v1.hybrid_op import router as hybrid_router

api_router = APIRouter()

# 直接包含域路由
api_router.include_router(minio_router, tags=["minio Domain"])
api_router.include_router(milvus_router, tags=["milvus Domain"])
api_router.include_router(hybrid_router, tags=["hybrid Domain"])
