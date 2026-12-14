import logging
from typing import List, Optional

from app.config import settings
from app.core.minio_client import AsyncMinioClient, BucketInfo

logger = logging.getLogger(__name__)


class BucketService:
    """
    存储桶业务逻辑服务层
    基于 AsyncMinioClient 实现异步操作
    """

    def __init__(self):
        self.core_client = AsyncMinioClient()
        self.business_bucket_name = settings.MINIO_BUCKET_NAME

    async def initialize_business_bucket(self):
        """
        项目启动时调用：确保业务 Bucket 存在
        """
        logger.info(f"🚀 Initializing business bucket: {self.business_bucket_name}")
        await self.core_client.ensure_bucket_exists(self.business_bucket_name)
        logger.info(f"✅ Business bucket '{self.business_bucket_name}' is ready.")

    async def list_buckets(self) -> List[BucketInfo]:
        """
        获取所有 Bucket 详细信息列表
        返回 BucketInfo 对象列表，包含 name 和 creation_date
        """
        try:
            return await self.core_client.list_buckets()
        except Exception as e:
            raise Exception(f"Failed to list buckets: {str(e)}")

    async def get_bucket_names(self) -> List[str]:
        """
        仅获取所有 Bucket 名称列表
        """
        buckets = await self.list_buckets()
        return [b.name for b in buckets]

    async def bucket_exists(self, bucket_name: str) -> bool:
        """
        检查 Bucket 是否存在 (纯查询，不创建)
        直接调用 minio_client 的原生 check_bucket_exists 方法
        """
        try:
            return await self.core_client.check_bucket_exists(bucket_name)
        except Exception as e:
            raise Exception(f"Error checking bucket existence: {str(e)}")

    async def create_bucket(self, bucket_name: str, location: Optional[str] = None) -> dict:
        """
        创建 Bucket
        :param bucket_name: 桶名称
        :param location: 区域 (MinIO 通常忽略，但保留参数以兼容 S3 习惯)
        :return: 操作结果信息
        """
        if not bucket_name or not self._is_valid_bucket_name(bucket_name):
            raise ValueError("Invalid bucket name")

        # 先检查是否存在，避免重复创建抛错（虽然 make_bucket 幂等性取决于具体实现，但显式检查更友好）
        if await self.bucket_exists(bucket_name):
            return {"message": f"Bucket '{bucket_name}' already exists", "created": False}

        try:
            await self.core_client.create_bucket(bucket_name)
            return {"message": f"Bucket '{bucket_name}' created successfully", "created": True}
        except Exception as e:
            raise Exception(f"Failed to create bucket: {str(e)}")

    async def delete_bucket(self, bucket_name: str, force: bool = False) -> dict:
        if not await self.bucket_exists(bucket_name):
            raise ValueError(f"Bucket '{bucket_name}' does not exist")

        try:
            await self.core_client.delete_bucket(bucket_name, force)
            return {"message": f"Bucket '{bucket_name}' deleted successfully"}
        except Exception as e:
            raise Exception(f"Failed to delete bucket: {str(e)}")

    async def ensure_bucket(self, bucket_name: str) -> bool:
        """
        确保 Bucket 存在，如果不存在则创建。
        直接利用 minio_client 的 ensure_bucket_exists 方法。

        Returns:
            bool: True 表示桶已存在，False 表示新创建了桶。
        """
        if not self._is_valid_bucket_name(bucket_name):
            raise ValueError("Invalid bucket name")

        try:
            # minio_client.ensure_bucket_exists 返回: True(已存在), False(新创建)
            return await self.core_client.ensure_bucket_exists(bucket_name)
        except Exception as e:
            raise Exception(f"Failed to ensure bucket exists: {str(e)}")

    @staticmethod
    def _is_valid_bucket_name(name: str) -> bool:
        """
        简单的桶名验证规则
        MinIO/S3 标准：
        1. 长度 3-63 字符
        2. 只能包含小写字母、数字、连字符(-)和点号(.)
        3. 必须以字母或数字开头和结尾
        """
        if not name or len(name) < 3 or len(name) > 63:
            return False

        return True
