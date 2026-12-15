"""MinIO SDK 适配层：把同步 minio-py 包装成异步接口，不含业务规则。"""

import asyncio
import io
import logging
import mimetypes
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial
from typing import Any, Dict, List, Optional, Set

from minio import Minio
from minio.deleteobjects import DeleteObject
from minio.error import S3Error

from app.config import settings
from app.errors import NotFoundError, UpstreamError
from app.schemas.minio import BucketInfo, FileInfo, UploadResult

logger = logging.getLogger(__name__)

_MISSING_CODES = frozenset({"NoSuchKey", "NoSuchBucket", "NoSuchObject"})


def map_s3_error(action: str, exc: S3Error) -> UpstreamError:
    """把 SDK 错误统一映射成领域异常，避免每个方法各写一套 except 文案。"""
    if getattr(exc, "code", None) in _MISSING_CODES:
        return NotFoundError(f"{action} failed: {exc}")
    return UpstreamError(f"{action} failed: {exc}")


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
        # 进程内已确认存在的桶：批量上传不再为每个文件重复一次 bucket_exists 往返
        self._ensured_buckets: Set[str] = set()
        self._bucket_lock = asyncio.Lock()

    async def _run(self, func, *args, **kwargs):
        """用当前运行循环投递到线程池，避免缓存事件循环。"""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, partial(func, *args, **kwargs))

    @staticmethod
    def _collect_files(client: Minio, prefix: str, bucket_name: str,
                       recursive: bool) -> List[FileInfo]:
        """在线程内消费 list_objects 的惰性分页生成器并完成模型转换。"""
        return [
            FileInfo(
                name=obj.object_name,
                size=obj.size,
                last_modified=obj.last_modified,
                etag=obj.etag,
                is_dir=obj.is_dir,
            )
            for obj in client.list_objects(
                bucket_name=bucket_name, prefix=prefix, recursive=recursive
            )
        ]

    @staticmethod
    def _collect_buckets(client: Minio) -> List[BucketInfo]:
        """在线程内完成列举与模型转换。"""
        return [
            BucketInfo(name=b.name, creation_date=b.creation_date)
            for b in client.list_buckets()
        ]

    @staticmethod
    def _has_objects(client: Minio, bucket_name: str) -> bool:
        """只判定是否非空，线程内短路消费，无需物化全量对象。"""
        return any(
            True for _ in client.list_objects(bucket_name=bucket_name, recursive=True)
        )

    @staticmethod
    def _list_object_names(client: Minio, bucket_name: str) -> List[str]:
        """一次性把对象名物化成列表，供后续批量删除复用。"""
        return [
            obj.object_name
            for obj in client.list_objects(bucket_name=bucket_name, recursive=True)
        ]

    @staticmethod
    def _remove_objects(client: Minio, bucket_name: str, names: List[str]) -> List[Any]:
        """在线程内消费 remove_objects 的惰性错误生成器。"""
        return list(client.remove_objects(
            bucket_name=bucket_name,
            delete_object_list=[DeleteObject(name) for name in names],
        ))

    @staticmethod
    def _close_response(response: Any) -> None:
        """在线程内释放响应与连接，供流式与普通下载共用。"""
        response.close()
        response.release_conn()

    async def check_bucket_exists(self, bucket_name: str) -> bool:
        try:
            return await self._run(self.client.bucket_exists, bucket_name=bucket_name)
        except S3Error as e:
            raise map_s3_error("Bucket operation", e) from e

    async def ensure_bucket_exists(self, bucket_name: str) -> bool:
        """True=原本已存在，False=新建；同一进程内只探测一次。"""
        async with self._bucket_lock:
            if bucket_name in self._ensured_buckets:
                return True
            try:
                if await self._run(self.client.bucket_exists, bucket_name=bucket_name):
                    exists = True
                else:
                    await self._run(self.client.make_bucket, bucket_name=bucket_name)
                    exists = False
            except S3Error as e:
                raise map_s3_error("Bucket operation", e) from e
            self._ensured_buckets.add(bucket_name)
            logger.debug("Bucket '%s' ensured (existed=%s)", bucket_name, exists)
            return exists

    def invalidate_bucket_cache(self, bucket_name: Optional[str] = None) -> None:
        """桶被外部删除后显式失效缓存；不传参数则清空。"""
        if bucket_name is None:
            self._ensured_buckets.clear()
        else:
            self._ensured_buckets.discard(bucket_name)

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
            raise map_s3_error("Upload", e) from e

    async def download_file_stream(self, filename: str, bucket_name: str,
                                   chunk_size: int = settings.MINIO_DOWNLOAD_CHUNK_SIZE):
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
                    await self._run(self._close_response, response)

            return chunk_generator(), response.headers
        except S3Error as e:
            if response:
                await self._run(self._close_response, response)
            raise map_s3_error("Download", e) from e

    async def download_file(self, filename: str, bucket_name: str) -> bytes:
        response = None
        try:
            response = await self._run(
                self.client.get_object, bucket_name=bucket_name, object_name=filename
            )
            return await self._run(response.read)
        except S3Error as e:
            raise map_s3_error("Download", e) from e
        finally:
            if response:
                await self._run(self._close_response, response)

    async def list_files(self, prefix: str = "", bucket_name: Optional[str] = None,
                         recursive: bool = True) -> List[FileInfo]:
        if not bucket_name:
            raise ValueError("bucket_name must be provided by the business layer")
        try:
            return await self._run(
                self._collect_files, self.client, prefix, bucket_name, recursive
            )
        except S3Error as e:
            raise map_s3_error("List files", e) from e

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
            raise map_s3_error("Get file info", e) from e

    async def delete_file(self, filename: str, bucket_name: str) -> bool:
        try:
            await self._run(
                self.client.remove_object, bucket_name=bucket_name, object_name=filename
            )
            return True
        except S3Error as e:
            raise map_s3_error("Delete", e) from e

    async def delete_files(self, filenames: List[str], bucket_name: str) -> int:
        """批量删除，返回成功删除的对象数（一次 remove_objects 往返）。"""
        if not filenames:
            return 0
        try:
            errors = await self._run(self._remove_objects, self.client, bucket_name, filenames)
        except S3Error as e:
            raise map_s3_error("Batch delete", e) from e
        for error in errors:
            logger.info("error occurred when deleting object, %s", error)
        return len(filenames) - len(errors)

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
            raise map_s3_error("Generate presigned URL", e) from e

    async def list_buckets(self) -> List[BucketInfo]:
        try:
            return await self._run(self._collect_buckets, self.client)
        except S3Error as e:
            raise map_s3_error("List buckets", e) from e

    async def create_bucket(self, bucket_name: str) -> bool:
        try:
            await self._run(self.client.make_bucket, bucket_name=bucket_name)
        except S3Error as e:
            raise map_s3_error("Create bucket", e) from e
        self._ensured_buckets.add(bucket_name)
        return True

    async def delete_bucket(self, bucket_name: str, force: bool = False) -> bool:
        try:
            if not await self._run(self.client.bucket_exists, bucket_name=bucket_name):
                raise NotFoundError(f"Bucket '{bucket_name}' does not exist")

            if not force:
                if await self._run(self._has_objects, self.client, bucket_name):
                    raise ValueError(f"Bucket '{bucket_name}' is not empty. Use force=True to delete.")
            else:
                names = await self._run(self._list_object_names, self.client, bucket_name)
                errors = await self._run(self._remove_objects, self.client, bucket_name, names)
                for error in errors:
                    logger.info("error occurred when deleting object, %s", error)

            await self._run(self.client.remove_bucket, bucket_name=bucket_name)
        except S3Error as e:
            raise map_s3_error("Delete bucket", e) from e
        self._ensured_buckets.discard(bucket_name)
        return True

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
        # shutdown(wait=True) 会阻塞，放到线程里避免卡住关闭中的事件循环
        await asyncio.to_thread(self.executor.shutdown, wait=True)
