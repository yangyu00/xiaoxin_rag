"""存储桶业务服务。"""

import logging
from typing import List, Optional

from app.config import settings
from app.core.minio_client import AsyncMinioClient
from app.errors import BadRequestError
from app.schemas.minio import BucketInfo

logger = logging.getLogger(__name__)


class BucketService:
    def __init__(self, minio: AsyncMinioClient):
        self.minio = minio

    @staticmethod
    def _is_valid_bucket_name(name: str) -> bool:
        return bool(name) and 3 <= len(name) <= 63

    async def initialize_business_bucket(self) -> None:
        bucket = settings.MINIO_BUCKET_NAME
        logger.info("Initializing business bucket: %s", bucket)
        await self.minio.ensure_bucket_exists(bucket)
        logger.info("Business bucket '%s' is ready.", bucket)

    async def list_buckets(self) -> List[BucketInfo]:
        return await self.minio.list_buckets()

    async def get_bucket_names(self) -> List[str]:
        return [bucket.name for bucket in await self.list_buckets()]

    async def bucket_exists(self, bucket_name: str) -> bool:
        return await self.minio.check_bucket_exists(bucket_name)

    async def create_bucket(self, bucket_name: str, location: Optional[str] = None) -> dict:
        if not self._is_valid_bucket_name(bucket_name):
            raise BadRequestError("Invalid bucket name")
        if await self.bucket_exists(bucket_name):
            return {"message": f"Bucket '{bucket_name}' already exists", "created": False}
        await self.minio.create_bucket(bucket_name)
        return {"message": f"Bucket '{bucket_name}' created successfully", "created": True}

    async def delete_bucket(self, bucket_name: str, force: bool = False) -> dict:
        if not await self.bucket_exists(bucket_name):
            raise BadRequestError(f"Bucket '{bucket_name}' does not exist")
        await self.minio.delete_bucket(bucket_name, force)
        return {"message": f"Bucket '{bucket_name}' deleted successfully"}

    async def ensure_bucket(self, bucket_name: str) -> bool:
        if not self._is_valid_bucket_name(bucket_name):
            raise BadRequestError("Invalid bucket name")
        return await self.minio.ensure_bucket_exists(bucket_name)
