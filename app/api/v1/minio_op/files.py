from fastapi import APIRouter, UploadFile, File, HTTPException, status, Depends, Query
from fastapi.responses import StreamingResponse
import mimetypes

from app.core.minio_client import UploadResult, FileInfo
from app.services.minio_op.file_service import FileService
from typing import Optional, List
from pydantic import BaseModel
from app.config import settings

router = APIRouter()


# --- Pydantic Models ---
class FileOperationRequest(BaseModel):
    filename: str  # 完整的 MinIO 对象键，如 "a/b/c.xlsx"
    bucket: Optional[str] = None  # 可选，使用默认桶则不传


class PresignedURLRequest(FileOperationRequest):
    expires: int = 3600  # 可选，默认3600秒


class PresignedURL(BaseModel):
    """预签名URL模型"""
    filename: str
    url: str
    expires_in_seconds: int
    bucket: str

    class Config:
        from_attributes = True


# --- Dependency Injection ---
def get_file_service() -> FileService:
    return FileService()


# --- Routes ---
@router.get("/", response_model=List[FileInfo])
async def list_files(
        prefix: str = Query("", description="文件前缀过滤"),
        recursive: bool = Query(True, description="是否递归列出"),
        bucket: Optional[str] = Query(None, description="存储桶名称"),
        service: FileService = Depends(get_file_service)
):
    """列出文件"""
    try:
        return await service.list_files(
            prefix=prefix,
            bucket_name=bucket,
            recursive=recursive
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.post("/upload", response_model=UploadResult)
async def upload_file(
        file: UploadFile = File(..., description="上传的文件"),
        filename: Optional[str] = Query(None, description="自定义文件名"),
        bucket: Optional[str] = Query(None, description="存储桶名称"),
        service: FileService = Depends(get_file_service)
):
    """上传文件"""
    try:
        original_filename = filename or file.filename
        content = await file.read()

        result = await service.upload_file(
            file_data=content,
            filename=original_filename,
            content_type=file.content_type,
            bucket_name=bucket
        )

        return result
    except ValueError as e:
        # 捕获文件大小校验等业务逻辑错误
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.post("/upload-multiple", response_model=List[UploadResult])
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
    try:
        # 直接委托给 Service 层处理并发和错误收集
        return await service.upload_multiple_files(
            files=files,
            bucket_name=bucket
        )
    except Exception as e:
        # 通常批量上传会在返回体中体现错误，这里捕获的是系统性错误
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.post("/download")
async def download_file(
        request: FileOperationRequest,  # ← 注意拼写修正
        service: FileService = Depends(get_file_service)
):
    """下载文件"""
    try:
        chunk_generator, headers = await service.download_file_stream(
            filename=request.filename,
            bucket_name=request.bucket
        )

        content_type = (
                headers.get('content-type') or
                mimetypes.guess_type(request.filename)[0] or
                "application/octet-stream"
        )

        content_length = headers.get('content-length')

        stream_headers = {
            "Content-Disposition": f"attachment; filename=\"{request.filename.split('/')[-1]}\""
        }
        if content_length:
            stream_headers["Content-Length"] = content_length

        return StreamingResponse(
            content=chunk_generator,
            media_type=content_type,
            headers=stream_headers
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"File not found: {str(e)}"
        )


@router.post("/info", response_model=FileInfo)
async def get_file_info(
        request: FileOperationRequest,
        service: FileService = Depends(get_file_service)
):
    """获取文件信息"""
    try:
        return await service.get_file_info(
            filename=request.filename,
            bucket_name=request.bucket
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e)
        )


@router.post("/delete")
async def delete_file(
    request: FileOperationRequest,
    service: FileService = Depends(get_file_service)
):
    """删除文件（支持含路径的完整文件名）"""
    try:
        success = await service.delete_file(
            filename=request.filename,
            bucket_name=request.bucket
        )
        if success:
            return {"message": f"File '{request.filename}' deleted successfully"}
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete file '{request.filename}'"
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.post("/presigned-url", response_model=PresignedURL)
async def generate_presigned_url(
        request: PresignedURLRequest,
        service: FileService = Depends(get_file_service)
):
    """生成预签名URL"""
    try:
        url = await service.generate_presigned_url(
            filename=request.filename,
            expires_seconds=request.expires,
            bucket_name=request.bucket
        )

        return PresignedURL(
            filename=request.filename,
            url=url,
            expires_in_seconds=request.expires,
            bucket=request.bucket or settings.MINIO_BUCKET_NAME
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
