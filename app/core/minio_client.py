"""MinIO SDK 适配层：把同步 minio-py 包装成异步接口，不含业务规则。"""

import asyncio
import io
import logging
import mimetypes
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from typing import Any, Dict, List, Optional

from minio import Minio
from minio.deleteobjects import DeleteObject
from minio.error import S3Error

from app.config import settings
from app.errors import UpstreamError
from app.schemas.minio import BucketInfo, FileInfo, UploadResult

logger = logging.getLogger(__name__)


class AsyncMinioClient:
    """同步 MinIO SDK 的线程池异步包装，由应用在 lifespan 中创建一次。"""

    def __init__(self):
        self.client = Minio(
            endpoint=settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            secure=settings.MINIO_SECURE,
            region=settings.MINIO_REGION,
        )
        self.executor = ThreadPoolExecutor(max_workers=settings.THREAD_POOL_EXECUTOR_WORKERS)

    async def _run(self, func, *args, **kwargs):
        """用当前运行循环投递到线程池，避免缓存事件循环。"""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, partial(func, *args, **kwargs))

    async def check_bucket_exists(self, bucket_name: str) -> bool:
        try:
            return await self._run(self.client.bucket_exists, bucket_name=bucket_name)
        except S3Error as e:
            raise UpstreamError(f"Bucket operation failed: {e}")

    async def ensure_bucket_exists(self, bucket_name: str) -> bool:
        """True=原本已存在，False=新建。"""
        try:
            if await self._run(self.client.bucket_exists, bucket_name=bucket_name):
                return True
            await self._run(self.client.make_bucket, bucket_name=bucket_name)
            return False
        except S3Error as e:
            raise UpstreamError(f"Bucket operation failed: {e}")

    async def upload_file(
            self,
            file_data: bytes,
            filename: str,
            content_type: Optional[str] = None,
            bucket_name: Optional[str] = None,
            metadata: Optional[Dict] = None,
    ) -> UploadResult:
        if not bucket_name:
            raise ValueError("bucket_name must be provided by the business layer")

        await self.ensure_bucket_exists(bucket_name)
        content_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"

        try:
            result = await self._run(
                self.client.put_object,
                bucket_name=bucket_name,
                object_name=filename,
                data=io.BytesIO(file_data),
                length=len(file_data),
                content_type=content_type,
                metadata=metadata,
            )
            return UploadResult(
                filename=filename,
                bucket=bucket_name,
                etag=result.etag,
                version_id=result.version_id,
                content_type=content_type,
                size=len(file_data),
            )
        except S3Error as e:
            raise UpstreamError(f"Upload failed: {e}")

    async def download_file_stream(self, filename: str, bucket_name: str, chunk_size: int = 8192):
        """返回 (异步块生成器, 响应头)，生成器结束时负责释放连接。"""
        response = None
        try:
            response = await self._run(
                self.client.get_object, bucket_name=bucket_name, object_name=filename
            )

            async def chunk_generator():
                try:
                    while True:
                        chunk = await self._run(response.read, chunk_size)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    await self._run(response.close)
                    await self._run(response.release_conn)

            return chunk_generator(), response.headers
        except S3Error as e:
            if response:
                await self._run(response.close)
                await self._run(response.release_conn)
            raise UpstreamError(f"Download failed: {e}")

    async def download_file(self, filename: str, bucket_name: str) -> bytes:
        try:
            response = await self._run(
                self.client.get_object, bucket_name=bucket_name, object_name=filename
            )
            data = await self._run(response.read)
            await self._run(response.close)
            await self._run(response.release_conn)
            return data
        except S3Error as e:
            raise UpstreamError(f"Download failed: {e}")

    async def list_files(self, prefix: str = "", bucket_name: Optional[str] = None,
                         recursive: bool = True) -> List[FileInfo]:
        if not bucket_name:
            raise ValueError("bucket_name must be provided by the business layer")
        try:
            objects = await self._run(
                self.client.list_objects,
                bucket_name=bucket_name,
                prefix=prefix,
                recursive=recursive,
            )
            return [
                FileInfo(
                    name=obj.object_name,
                    size=obj.size,
                    last_modified=obj.last_modified,
                    etag=obj.etag,
                    is_dir=obj.is_dir,
                )
                for obj in objects
            ]
        except S3Error as e:
            raise UpstreamError(f"List files failed: {e}")

    async def get_file_info(self, filename: str, bucket_name: str) -> FileInfo:
        try:
            stat = await self._run(
                self.client.stat_object, bucket_name=bucket_name, object_name=filename
            )
            return FileInfo(
                name=filename,
                size=stat.size,
                last_modified=stat.last_modified,
                etag=stat.etag,
                content_type=stat.content_type,
                metadata=stat.metadata,
            )
        except S3Error as e:
            raise UpstreamError(f"Get file info failed: {e}")

    async def delete_file(self, filename: str, bucket_name: str) -> bool:
        try:
            await self._run(
                self.client.remove_object, bucket_name=bucket_name, object_name=filename
            )
            return True
        except S3Error as e:
            raise UpstreamError(f"Delete failed: {e}")

    async def get_presigned_url(self, filename: str, bucket_name: str,
                                expires_seconds: int = 3600) -> str:
        try:
            return await self._run(
                self.client.presigned_get_object,
                bucket_name=bucket_name,
                object_name=filename,
                expires=timedelta(seconds=expires_seconds),
            )
        except S3Error as e:
            raise UpstreamError(f"Generate presigned URL failed: {e}")

    async def list_buckets(self) -> List[BucketInfo]:
        try:
            buckets = await self._run(self.client.list_buckets)
            return [BucketInfo(name=b.name, creation_date=b.creation_date) for b in buckets]
        except S3Error as e:
            raise UpstreamError(f"List buckets failed: {e}")

    async def create_bucket(self, bucket_name: str) -> bool:
        try:
            await self._run(self.client.make_bucket, bucket_name=bucket_name)
            return True
        except S3Error as e:
            raise UpstreamError(f"Create bucket failed: {e}")

    async def delete_bucket(self, bucket_name: str, force: bool = False) -> bool:
        try:
            if not await self._run(self.client.bucket_exists, bucket_name=bucket_name):
                raise UpstreamError(f"Bucket '{bucket_name}' does not exist")

            if not force:
                objects = await self._run(
                    self.client.list_objects, bucket_name=bucket_name, recursive=True
                )
                if any(True for _ in objects):
                    raise ValueError(f"Bucket '{bucket_name}' is not empty. Use force=True to delete.")
            else:
                objects = await self._run(
                    self.client.list_objects, bucket_name=bucket_name, recursive=True
                )
                errors = await self._run(
                    self.client.remove_objects,
                    bucket_name=bucket_name,
                    delete_object_list=[DeleteObject(obj.object_name) for obj in objects],
                )
                for error in errors:
                    logger.info(f"error occurred when deleting object, {error}")

            await self._run(self.client.remove_bucket, bucket_name=bucket_name)
            return True
        except (UpstreamError, ValueError):
            raise
        except S3Error as e:
            raise UpstreamError(f"Delete bucket failed: {e}")

    async def health_check(self) -> Dict[str, Any]:
        try:
            buckets = await self.list_buckets()
            return {
                "status": "healthy",
                "minio_endpoint": settings.MINIO_ENDPOINT,
                "bucket_count": len(buckets),
            }
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    async def close(self):
        self.executor.shutdown(wait=True)
