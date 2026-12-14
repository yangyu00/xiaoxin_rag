"""MinIO 文件接口。"""

import mimetypes
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse

from app.config import settings
from app.dependencies import get_file_service
from app.schemas.minio import FileInfo, FileOperationRequest, PresignedURL, PresignedURLRequest, UploadResult
from app.services.files import FileService

router = APIRouter()


@router.get("/", response_model=List[FileInfo])
async def list_files(
        prefix: str = Query("", description="文件前缀过滤"),
        recursive: bool = Query(True, description="是否递归列出"),
        bucket: Optional[str] = Query(None, description="存储桶名称"),
        service: FileService = Depends(get_file_service)
):
    """列出文件"""
    return await service.list_files(prefix=prefix, bucket_name=bucket, recursive=recursive)


@router.post("/upload", response_model=UploadResult, response_model_exclude_unset=True)
async def upload_file(
        file: UploadFile = File(..., description="上传的文件"),
        filename: Optional[str] = Query(None, description="自定义文件名"),
        bucket: Optional[str] = Query(None, description="存储桶名称"),
        service: FileService = Depends(get_file_service)
):
    """上传文件"""
    return await service.upload_file(
        file_data=await file.read(),
        filename=filename or file.filename,
        content_type=file.content_type,
        bucket_name=bucket,
    )


@router.post("/upload-multiple", response_model=List[UploadResult], response_model_exclude_unset=True)
async def upload_multiple_files(
        files: List[UploadFile] = File(..., description="多个文件"),
        bucket: Optional[str] = Query(None, description="存储桶名称"),
        service: FileService = Depends(get_file_service)
):
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="未检测到任何上传文件。请确保请求中包含至少一个有效的文件。"
        )
    """批量上传文件"""
    return await service.upload_multiple_files(files=files, bucket_name=bucket)


@router.post("/download")
async def download_file(
        request: FileOperationRequest,
        service: FileService = Depends(get_file_service)
):
    """下载文件"""
    chunk_generator, headers = await service.download_file_stream(
        filename=request.filename, bucket_name=request.bucket
    )
    content_type = (
            headers.get('content-type') or
            mimetypes.guess_type(request.filename)[0] or
            "application/octet-stream"
    )
    stream_headers = {
        "Content-Disposition": f"attachment; filename=\"{request.filename.split('/')[-1]}\""
    }
    content_length = headers.get('content-length')
    if content_length:
        stream_headers["Content-Length"] = content_length

    return StreamingResponse(content=chunk_generator, media_type=content_type, headers=stream_headers)


@router.post("/info", response_model=FileInfo)
async def get_file_info(
        request: FileOperationRequest,
        service: FileService = Depends(get_file_service)
):
    """获取文件信息"""
    return await service.get_file_info(filename=request.filename, bucket_name=request.bucket)


@router.post("/delete")
async def delete_file(
    request: FileOperationRequest,
    service: FileService = Depends(get_file_service)
):
    """删除文件（支持含路径的完整文件名）"""
    success = await service.delete_file(filename=request.filename, bucket_name=request.bucket)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete file '{request.filename}'"
        )
    return {"message": f"File '{request.filename}' deleted successfully"}


@router.post("/presigned-url", response_model=PresignedURL)
async def generate_presigned_url(
        request: PresignedURLRequest,
        service: FileService = Depends(get_file_service)
):
    """生成预签名URL"""
    url = await service.generate_presigned_url(
        filename=request.filename,
        expires_seconds=request.expires,
        bucket_name=request.bucket,
    )
    return PresignedURL(
        filename=request.filename,
        url=url,
        expires_in_seconds=request.expires,
        bucket=request.bucket or settings.MINIO_BUCKET_NAME,
    )
