"""全部路由的挂载关系集中在这一处，路径与 tags 与原实现完全一致。"""

from fastapi import APIRouter

from app.api import buckets, collections, documents, files, vectors

api_router = APIRouter()
api_router.include_router(buckets.router, prefix="/minio_op/buckets", tags=["minio Domain", "minio - buckets"])
api_router.include_router(files.router, prefix="/minio_op/files", tags=["minio Domain", "minio - files"])
api_router.include_router(collections.router, prefix="/milvus_op/collections", tags=["milvus Domain", "milvus - collections"])
api_router.include_router(vectors.router, prefix="/milvus_op/vectors", tags=["milvus Domain", "milvus - vectors"])
api_router.include_router(documents.router, prefix="/hybrid_op/document_op", tags=["hybrid Domain", "hybrid - upload"])
