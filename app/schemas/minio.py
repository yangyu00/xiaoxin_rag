"""MinIO 域的数据模型与请求体。"""

from datetime import datetime
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field


class BucketInfo(BaseModel):
    """存储桶信息模型"""
    model_config = ConfigDict(from_attributes=True)

    name: str
    creation_date: datetime


class FileInfo(BaseModel):
    """文件信息模型"""
    model_config = ConfigDict(from_attributes=True)

    name: str
    size: int
    last_modified: datetime
    etag: str
    is_dir: bool = False
    content_type: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None


class UploadResult(BaseModel):
    """上传结果模型"""
    model_config = ConfigDict(from_attributes=True)

    filename: str
    bucket: str
    etag: str
    version_id: Optional[str] = None
    content_type: Optional[str] = None
    size: int
    # 批量上传失败项的错误信息；成功项不设置该字段，配合
    # response_model_exclude_unset 可保持成功响应与原实现完全一致。
    error: Optional[str] = None


class FileOperationRequest(BaseModel):
    filename: str
    bucket: Optional[str] = None


class PresignedURLRequest(FileOperationRequest):
    expires: int = 3600


class PresignedURL(BaseModel):
    """预签名URL模型"""
    model_config = ConfigDict(from_attributes=True)

    filename: str
    url: str
    expires_in_seconds: int
    bucket: str
