"""Excel 上传任务与文档检索/删除的响应模型。"""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class UploadStatusEnum(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class UploadResponse(BaseModel):
    file_id: str
    filename: str
    status: UploadStatusEnum
    message: str
    created_at: datetime = Field(default_factory=datetime.now)


class TaskStatusResponse(BaseModel):
    file_id: str
    status: UploadStatusEnum
    progress: int
    message: Optional[str]
    result: Optional[Dict[str, Any]]
    error: Optional[str]


class MinioFileInfo(BaseModel):
    file_id: str
    filename: str
    object_name: str
    size: int
    last_modified: datetime


class FileListResponse(BaseModel):
    query: str
    count: int
    files: List[MinioFileInfo]


class DeleteResponse(BaseModel):
    success: bool
    message: str
    file_id: str
    deleted_from_minio: bool
    deleted_from_milvus: bool
