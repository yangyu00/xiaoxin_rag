# app/minio_client.py
import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from datetime import timedelta, datetime
import mimetypes
import io

from minio import Minio
from minio.deleteobjects import DeleteObject
from minio.error import S3Error

from app.config import settings
from typing import Optional, Dict, Any, List
from pydantic import BaseModel


logger = logging.getLogger(__name__)


# --- Pydantic Models ---
class BucketInfo(BaseModel):
    """存储桶信息模型"""
    name: str
    creation_date: datetime

    class Config:
        from_attributes = True


class FileInfo(BaseModel):
    """文件信息模型"""
    name: str
    size: int
    last_modified: datetime
    etag: str
    is_dir: bool = False
    content_type: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None

    class Config:
        from_attributes = True


class UploadResult(BaseModel):
    """上传结果模型"""
    filename: str
    bucket: str
    etag: str
    version_id: Optional[str] = None
    content_type: Optional[str] = None
    size: int

    class Config:
        from_attributes = True


class AsyncMinioClient:
    """异步 MinIO 客户端"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if not hasattr(self, '_initialized'):
            self._initialized = True
            self.client = self._create_sync_client()
            self.executor = ThreadPoolExecutor(max_workers=settings.THREAD_POOL_EXECUTOR_WORKERS)
            self.loop = asyncio.get_event_loop()

    @staticmethod
    def _create_sync_client() -> Minio:
        """创建同步 MinIO 客户端"""
        return Minio(
            endpoint=settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE,
            region=settings.MINIO_REGION
        )

    async def _run_in_thread(self, func, *args, **kwargs):
        """在单独的线程中运行同步函数"""
        func_call = partial(func, *args, **kwargs)
        return await self.loop.run_in_executor(self.executor, func_call)

    async def check_bucket_exists(self, bucket_name: str) -> bool:
        """检查存储桶是否存在"""
        try:
            exists = await self._run_in_thread(
                self.client.bucket_exists,
                bucket_name=bucket_name
            )
            return exists
        except S3Error as e:
            raise Exception(f"Bucket operation failed: {str(e)}")

    async def ensure_bucket_exists(self, bucket_name: str) -> bool:
        """确保存储桶存在"""
        try:
            exists = await self._run_in_thread(
                self.client.bucket_exists,
                bucket_name=bucket_name
            )

            if not exists:
                await self._run_in_thread(
                    self.client.make_bucket,
                    bucket_name=bucket_name
                )
                return False
            return True
        except S3Error as e:
            raise Exception(f"Bucket operation failed: {str(e)}")

    async def upload_file(
            self,
            file_data: bytes,
            filename: str,
            content_type: str = None,
            bucket_name: str = None,
            metadata: Optional[Dict] = None
    ) -> UploadResult:
        """异步上传文件"""
        # 逻辑已移至业务层，这里假设 bucket_name 一定存在
        if not bucket_name:
            raise ValueError("bucket_name must be provided by the business layer")

        # 确保存储桶存在
        await self.ensure_bucket_exists(bucket_name)

        # 确定 Content-Type
        if not content_type:
            content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

        try:
            result = await self._run_in_thread(
                self.client.put_object,
                bucket_name=bucket_name,
                object_name=filename,
                data=io.BytesIO(file_data),
                length=len(file_data),
                content_type=content_type,
                metadata=metadata
            )

            return UploadResult(
                filename=filename,
                bucket=bucket_name,
                etag=result.etag,
                version_id=result.version_id,
                content_type=content_type,
                size=len(file_data)
            )
        except S3Error as e:
            raise Exception(f"Upload failed: {str(e)}")

    async def upload_file_from_path(
            self,
            file_path: str,
            filename: str = None,
            bucket_name: str = None
    ) -> UploadResult:
        """从文件路径上传文件"""
        import os

        if not bucket_name:
            raise ValueError("bucket_name must be provided by the business layer")

        filename = filename or os.path.basename(file_path)

        # 确保存储桶存在
        await self.ensure_bucket_exists(bucket_name)

        try:
            result = await self._run_in_thread(
                self.client.fput_object,
                bucket_name=bucket_name,
                object_name=filename,
                file_path=file_path
            )

            file_size = os.path.getsize(file_path)

            return UploadResult(
                filename=filename,
                bucket=bucket_name,
                etag=result.etag,
                version_id=result.version_id,
                size=file_size
            )
        except S3Error as e:
            raise Exception(f"Upload from path failed: {str(e)}")

    async def download_file_stream(
            self,
            filename: str,
            bucket_name: str,
            chunk_size: int = 8192
    ):
        """返回一个异步生成器"""
        response = None

        try:
            response = await self._run_in_thread(
                self.client.get_object,
                bucket_name=bucket_name,
                object_name=filename
            )

            headers = response.headers

            async def chunk_generator():
                try:
                    while True:
                        chunk = await self._run_in_thread(response.read, chunk_size)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    if response:
                        await self._run_in_thread(response.close)
                        await self._run_in_thread(response.release_conn)

            return chunk_generator(), headers

        except S3Error as e:
            if response:
                await self._run_in_thread(response.close)
                await self._run_in_thread(response.release_conn)
            raise Exception(f"Download failed: {str(e)}")

    async def download_file(
            self,
            filename: str,
            bucket_name: str
    ) -> bytes:
        """异步下载整个文件"""
        try:
            response = await self._run_in_thread(
                self.client.get_object,
                bucket_name=bucket_name,
                object_name=filename
            )

            data = await self._run_in_thread(response.read)
            await self._run_in_thread(response.close)
            await self._run_in_thread(response.release_conn)

            return data
        except S3Error as e:
            raise Exception(f"Download failed: {str(e)}")

    async def list_files(
            self,
            prefix: str = "",
            bucket_name: str = None,
            recursive: bool = True
    ) -> List[FileInfo]:
        """异步列出文件"""
        if not bucket_name:
            raise ValueError("bucket_name must be provided by the business layer")

        try:
            objects = await self._run_in_thread(
                self.client.list_objects,
                bucket_name=bucket_name,
                prefix=prefix,
                recursive=recursive
            )

            return [
                FileInfo(
                    name=obj.object_name,
                    size=obj.size,
                    last_modified=obj.last_modified,
                    etag=obj.etag,
                    is_dir=obj.is_dir
                )
                for obj in objects
            ]
        except S3Error as e:
            raise Exception(f"List files failed: {str(e)}")

    async def get_file_info(
            self,
            filename: str,
            bucket_name: str
    ) -> FileInfo:
        """获取文件信息"""
        try:
            stat = await self._run_in_thread(
                self.client.stat_object,
                bucket_name=bucket_name,
                object_name=filename
            )

            return FileInfo(
                name=filename,
                size=stat.size,
                last_modified=stat.last_modified,
                etag=stat.etag,
                content_type=stat.content_type,
                metadata=stat.metadata
            )
        except S3Error as e:
            raise Exception(f"Get file info failed: {str(e)}")

    async def delete_file(
            self,
            filename: str,
            bucket_name: str
    ) -> bool:
        """删除文件"""
        try:
            await self._run_in_thread(
                self.client.remove_object,
                bucket_name=bucket_name,
                object_name=filename
            )
            return True
        except S3Error as e:
            raise Exception(f"Delete failed: {str(e)}")

    async def get_presigned_url(
            self,
            filename: str,
            bucket_name: str,
            expires_seconds: int = 3600
    ) -> str:
        """生成预签名 URL"""
        try:
            url = await self._run_in_thread(
                self.client.presigned_get_object,
                bucket_name=bucket_name,
                object_name=filename,
                expires=timedelta(seconds=expires_seconds)
            )
            return url
        except S3Error as e:
            raise Exception(f"Generate presigned URL failed: {str(e)}")

    async def list_buckets(self) -> List[BucketInfo]:
        try:
            buckets = await self._run_in_thread(self.client.list_buckets)
            return [
                BucketInfo(
                    name=bucket.name,
                    creation_date=bucket.creation_date
                )
                for bucket in buckets
            ]
        except S3Error as e:
            raise Exception(f"List buckets failed: {str(e)}")

    async def create_bucket(self, bucket_name: str) -> bool:
        try:
            await self._run_in_thread(
                self.client.make_bucket,
                bucket_name=bucket_name
            )
            return True
        except S3Error as e:
            raise Exception(f"Create bucket failed: {str(e)}")

    async def delete_bucket(self, bucket_name: str, force: bool = False) -> bool:
        try:
            exists = await self._run_in_thread(
                self.client.bucket_exists,
                bucket_name=bucket_name
            )
            if not exists:
                raise Exception(f"Bucket '{bucket_name}' does not exist")

            if not force:
                objects = await self._run_in_thread(
                    self.client.list_objects,
                    bucket_name=bucket_name,
                    recursive=True
                )
                has_objects = False
                for _ in objects:
                    has_objects = True
                    break

                if has_objects:
                    raise ValueError(f"Bucket '{bucket_name}' is not empty. Use force=True to delete.")

            else:
                objects_generator = await self._run_in_thread(
                    self.client.list_objects,
                    bucket_name=bucket_name,
                    recursive=True
                )
                objects_to_delete = [DeleteObject(obj.object_name) for obj in objects_generator]

                errors = await self._run_in_thread(
                    self.client.remove_objects,
                    bucket_name=bucket_name,
                    delete_object_list=objects_to_delete
                )
                for error in errors:
                    logger.info(f"error occurred when deleting object, {error}")

            await self._run_in_thread(
                self.client.remove_bucket,
                bucket_name=bucket_name
            )
            return True

        except ValueError:
            raise
        except S3Error as e:
            raise Exception(f"Delete bucket failed: {str(e)}")
        except Exception as e:
            if "does not exist" in str(e):
                raise
            raise Exception(f"Delete bucket failed: {str(e)}")

    async def health_check(self) -> Dict:
        try:
            buckets = await self.list_buckets()
            return {
                "status": "healthy",
                "minio_endpoint": settings.MINIO_ENDPOINT,
                "bucket_count": len(buckets)
            }
        except Exception as e:
            return {
                "status": "unhealthy",
                "error": str(e)
            }

    async def close(self):
        self.executor.shutdown(wait=True)
