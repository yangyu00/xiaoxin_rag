from typing import List, Optional
from fastapi import UploadFile
import asyncio

from app.core.minio_client import AsyncMinioClient, FileInfo, UploadResult
from app.config import settings


class FileService:
    """
    文件业务逻辑服务层
    基于 AsyncMinioClient 实现异步操作
    """

    def __init__(self):
        self.core_client = AsyncMinioClient()

    async def list_files(
            self,
            prefix: str = "",
            bucket_name: Optional[str] = None,
            recursive: bool = True
    ) -> List[FileInfo]:
        # 业务层处理默认值
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME

        try:
            return await self.core_client.list_files(
                prefix=prefix,
                bucket_name=effective_bucket,
                recursive=recursive
            )
        except Exception as e:
            raise Exception(f"Failed to list files: {str(e)}")

    async def upload_file(
            self,
            file_data: bytes,
            filename: str,
            content_type: str,
            bucket_name: Optional[str] = None
    ) -> UploadResult:
        # 业务层处理默认值
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME

        if len(file_data) > settings.MAX_UPLOAD_SIZE:
            raise ValueError(f"File too large. Max size: {settings.MAX_UPLOAD_SIZE} bytes")

        try:
            return await self.core_client.upload_file(
                file_data=file_data,
                filename=filename,
                content_type=content_type,
                bucket_name=effective_bucket
            )
        except Exception as e:
            raise Exception(f"Upload failed: {str(e)}")

    async def upload_multiple_files(
            self,
            files: List[UploadFile],
            bucket_name: Optional[str] = None
    ) -> List[UploadResult]:
        # 业务层处理默认值
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME

        results = []
        tasks = []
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
                    error=f"File too large. Max size: {settings.MAX_UPLOAD_SIZE} bytes"
                ))
                continue

            # 任务中直接使用 effective_bucket
            task = self.core_client.upload_file(
                file_data=content,
                filename=file.filename,
                content_type=file.content_type,
                bucket_name=effective_bucket
            )
            tasks.append((file.filename, file.content_type, task))

        if tasks:
            filenames = [t[0] for t in tasks]
            content_types = [t[1] for t in tasks]
            actual_tasks = [t[2] for t in tasks]

            gathered_results = await asyncio.gather(*actual_tasks, return_exceptions=True)

            for i, result in enumerate(gathered_results):
                if isinstance(result, Exception):
                    results.append(UploadResult(
                        filename=filenames[i],
                        bucket=effective_bucket,
                        etag="",
                        version_id=None,
                        content_type=content_types[i],
                        size=0,
                        error=str(result)
                    ))
                else:
                    results.append(result)

        return results

    async def download_file_stream(self, filename: str, bucket_name: Optional[str] = None):
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        try:
            return await self.core_client.download_file_stream(
                filename=filename,
                bucket_name=effective_bucket
            )
        except Exception as e:
            raise Exception(f"Download failed: {str(e)}")

    async def get_file_info(self, filename: str, bucket_name: Optional[str] = None) -> FileInfo:
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        try:
            return await self.core_client.get_file_info(
                filename=filename,
                bucket_name=effective_bucket
            )
        except Exception as e:
            raise Exception(f"Get file info failed: {str(e)}")

    async def delete_file(self, filename: str, bucket_name: Optional[str] = None) -> bool:
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        try:
            return await self.core_client.delete_file(
                filename=filename,
                bucket_name=effective_bucket
            )
        except Exception as e:
            raise Exception(f"Delete failed: {str(e)}")

    async def generate_presigned_url(
            self,
            filename: str,
            expires_seconds: int = 3600,
            bucket_name: Optional[str] = None
    ) -> str:
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        try:
            return await self.core_client.get_presigned_url(
                filename=filename,
                bucket_name=effective_bucket,
                expires_seconds=expires_seconds
            )
        except Exception as e:
            raise Exception(f"Generate presigned URL failed: {str(e)}")
