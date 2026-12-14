"""依赖注入：客户端与任务存储由 lifespan 创建一次并挂在 app.state 上。

服务层因此变成接收依赖的普通对象，不再依赖手写单例，也便于测试替换。
"""

from fastapi import Depends, Request

from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.core.minio_client import AsyncMinioClient
from app.services.buckets import BucketService
from app.services.collections import CollectionService
from app.services.documents import DocumentService
from app.services.files import FileService
from app.services.tasks import UploadTaskStore
from app.services.vectors import VectorService


def get_minio(request: Request) -> AsyncMinioClient:
    return request.app.state.minio


def get_milvus(request: Request) -> MilvusGateway:
    return request.app.state.milvus


def get_embedding(request: Request) -> EmbeddingClient:
    return request.app.state.embedding


def get_task_store(request: Request) -> UploadTaskStore:
    return request.app.state.tasks


def get_bucket_service(minio: AsyncMinioClient = Depends(get_minio)) -> BucketService:
    return BucketService(minio)


def get_file_service(minio: AsyncMinioClient = Depends(get_minio)) -> FileService:
    return FileService(minio)


def get_collection_service(milvus: MilvusGateway = Depends(get_milvus)) -> CollectionService:
    return CollectionService(milvus)


def get_vector_service(milvus: MilvusGateway = Depends(get_milvus),
                       embedding: EmbeddingClient = Depends(get_embedding)) -> VectorService:
    return VectorService(milvus, embedding)


def get_document_service(minio: AsyncMinioClient = Depends(get_minio),
                         milvus: MilvusGateway = Depends(get_milvus),
                         embedding: EmbeddingClient = Depends(get_embedding)) -> DocumentService:
    return DocumentService(minio, milvus, embedding)
