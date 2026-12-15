"""MinIO 文件业务服务。"""

import asyncio
from typing import List, Optional

from fastapi import UploadFile

from app.config import settings
from app.core.minio_client import AsyncMinioClient
from app.errors import BadRequestError
from app.schemas.minio import FileInfo, UploadResult


class FileService:
    def __init__(self, minio: AsyncMinioClient):
        self.minio = minio

    @staticmethod
    def _bucket(bucket_name: Optional[str]) -> str:
        return bucket_name or settings.MINIO_BUCKET_NAME

    def _check_size(self, size: int) -> None:
        if size > settings.MAX_UPLOAD_SIZE:
            raise BadRequestError(f"File too large. Max size: {settings.MAX_UPLOAD_SIZE} bytes")

    async def list_files(self, prefix: str = "", bucket_name: Optional[str] = None,
                         recursive: bool = True) -> List[FileInfo]:
        return await self.minio.list_files(prefix=prefix, bucket_name=self._bucket(bucket_name),
                                           recursive=recursive)

    async def upload_file(self, file_data: bytes, filename: str, content_type: str,
                          bucket_name: Optional[str] = None) -> UploadResult:
        self._check_size(len(file_data))
        return await self.minio.upload_file(
            file_data=file_data,
            filename=filename,
            content_type=content_type,
            bucket_name=self._bucket(bucket_name),
        )

    @staticmethod
    def _failed_result(filename: str, bucket: str, content_type: Optional[str],
                       reason: str) -> UploadResult:
        return UploadResult(
            filename=filename,
            bucket=bucket,
            etag="",
            version_id=None,
            content_type=content_type,
            size=0,
            error=reason,
        )

    async def upload_multiple_files(self, files: List[UploadFile],
                                    bucket_name: Optional[str] = None) -> List[UploadResult]:
        """复用单文件上传路径，限并发并按请求顺序返回结果。"""
        effective_bucket = self._bucket(bucket_name)
        semaphore = asyncio.Semaphore(settings.MINIO_UPLOAD_CONCURRENCY)

        async def run_one(file: UploadFile) -> UploadResult:
            # 读取也放进信号量内，内存中最多同时存在 MINIO_UPLOAD_CONCURRENCY 个文件体
            async with semaphore:
                content = await file.read()
                try:
                    return await self.upload_file(
                        file_data=content,
                        filename=file.filename,
                        content_type=file.content_type,
                        bucket_name=effective_bucket,
                    )
                except Exception as e:
                    return self._failed_result(file.filename, effective_bucket, file.content_type, str(e))

        outcomes = await asyncio.gather(*(run_one(file) for file in files), return_exceptions=True)
        return [
            outcome if isinstance(outcome, UploadResult)
            else self._failed_result(file.filename, effective_bucket, file.content_type, str(outcome))
            for file, outcome in zip(files, outcomes)
        ]

    async def download_file_stream(self, filename: str, bucket_name: Optional[str] = None):
        return await self.minio.download_file_stream(
            filename=filename, bucket_name=self._bucket(bucket_name)
        )

    async def get_file_info(self, filename: str, bucket_name: Optional[str] = None) -> FileInfo:
        return await self.minio.get_file_info(
            filename=filename, bucket_name=self._bucket(bucket_name)
        )

    async def delete_file(self, filename: str, bucket_name: Optional[str] = None) -> bool:
        return await self.minio.delete_file(filename=filename, bucket_name=self._bucket(bucket_name))

    async def generate_presigned_url(self, filename: str, expires_seconds: int = 3600,
                                     bucket_name: Optional[str] = None) -> str:
        return await self.minio.get_presigned_url(
            filename=filename,
            bucket_name=self._bucket(bucket_name),
            expires_seconds=expires_seconds,
        )
