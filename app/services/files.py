"""MinIO 文件业务服务。"""

import asyncio
from typing import List, Optional

from fastapi import UploadFile

from app.config import settings
from app.core.minio_client import AsyncMinioClient
from app.errors import BadRequestError, NotFoundError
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

    async def upload_multiple_files(self, files: List[UploadFile],
                                    bucket_name: Optional[str] = None) -> List[UploadResult]:
        effective_bucket = self._bucket(bucket_name)
        results: List[UploadResult] = []
        pending = []

        for file in files:
            content = await file.read()
            if len(content) > settings.MAX_UPLOAD_SIZE:
                results.append(UploadResult(
                    filename=file.filename,
                    bucket=effective_bucket,
                    etag="",
                    version_id=None,
                    content_type=file.content_type,
                    size=0,
                    error=f"File too large. Max size: {settings.MAX_UPLOAD_SIZE} bytes",
                ))
                continue
            pending.append((file.filename, file.content_type, self.minio.upload_file(
                file_data=content,
                filename=file.filename,
                content_type=file.content_type,
                bucket_name=effective_bucket,
            )))

        if pending:
            outcomes = await asyncio.gather(*(task for _, _, task in pending), return_exceptions=True)
            for (filename, content_type, _), outcome in zip(pending, outcomes):
                if isinstance(outcome, Exception):
                    results.append(UploadResult(
                        filename=filename,
                        bucket=effective_bucket,
                        etag="",
                        version_id=None,
                        content_type=content_type,
                        size=0,
                        error=str(outcome),
                    ))
                else:
                    results.append(outcome)
        return results

    async def download_file_stream(self, filename: str, bucket_name: Optional[str] = None):
        try:
            return await self.minio.download_file_stream(
                filename=filename, bucket_name=self._bucket(bucket_name)
            )
        except Exception as e:
            # 与原有接口保持一致：下载失败统一按 404 返回
            raise NotFoundError(f"File not found: Download failed: {e}")

    async def get_file_info(self, filename: str, bucket_name: Optional[str] = None) -> FileInfo:
        try:
            return await self.minio.get_file_info(
                filename=filename, bucket_name=self._bucket(bucket_name)
            )
        except Exception as e:
            raise NotFoundError(f"Get file info failed: {e}")

    async def delete_file(self, filename: str, bucket_name: Optional[str] = None) -> bool:
        return await self.minio.delete_file(filename=filename, bucket_name=self._bucket(bucket_name))

    async def generate_presigned_url(self, filename: str, expires_seconds: int = 3600,
                                     bucket_name: Optional[str] = None) -> str:
        return await self.minio.get_presigned_url(
            filename=filename,
            bucket_name=self._bucket(bucket_name),
            expires_seconds=expires_seconds,
        )
