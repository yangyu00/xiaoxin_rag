import logging
import os

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, status, Depends, BackgroundTasks, Query
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum

from app.services.hybrid_op.excel_service import ExcelUploadService
from app.utils.excel_utils import generate_file_id, validate_excel_file, parse_tags_string
from app.config import settings

logger = logging.getLogger(__name__)
router = APIRouter()

# 内存任务存储 (生产环境最好替换为 Redis)
upload_tasks: Dict[str, Any] = {}


# --- Enums & Models ---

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
    object_name: str  # MinIO 中的完整路径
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


# --- Dependencies ---

def get_excel_upload_service() -> ExcelUploadService:
    return ExcelUploadService()


# --- Background Task ---

async def background_process_excel(
        file_id: str,
        filename: str,
        file_content: bytes,
        description: Optional[str],
        tags: List[str],
        region_num: Optional[str],
        collection_name: Optional[str],
        partition_name: Optional[str],
        bucket_name: Optional[str],
        service: ExcelUploadService
):
    """后台执行具体的上传和处理逻辑"""
    try:
        # 更新状态
        upload_tasks[file_id].update({
            "status": UploadStatusEnum.PROCESSING,
            "message": "Parsing Excel and generating embeddings...",
            "progress": 30
        })

        # 调用 Service 层核心方法
        result = await service.upload_and_process_excel(
            file_id=file_id,
            filename=filename,
            file_content=file_content,
            bucket_name=bucket_name,
            region_num=region_num,
            collection_name=collection_name,
            partition_name=partition_name,
            description=description,
            tags=tags
        )

        if result["success"]:
            upload_tasks[file_id].update({
                "status": UploadStatusEnum.COMPLETED,
                "progress": 100,
                "message": result["message"],
                "result": {
                    "minio_path": result["minio_path"],
                    "rows_processed": result["rows_processed"],
                    "vectors_created": result["vectors_created"]
                }
            })
        else:
            upload_tasks[file_id].update({
                "status": UploadStatusEnum.FAILED,
                "progress": 0,
                "message": "Processing failed",
                "error": result.get("error", "Unknown error")
            })

    except Exception as e:
        upload_tasks[file_id].update({
            "status": UploadStatusEnum.FAILED,
            "progress": 0,
            "message": "System error in background task",
            "error": str(e)
        })


# --- Routes ---

@router.post("/document_upload", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def excel_upload(
        background_tasks: BackgroundTasks,
        file: UploadFile = File(..., description="Excel file (.xlsx, .xls)"),
        description: Optional[str] = Form(None, description="File description"),
        tags: Optional[str] = Form("", description="Comma separated tags"),
        region_num: Optional[str] = Form(None, description="区域编号，用于确定分区名 (当 partition_name 为空时生效)"),
        collection_name: Optional[str] = Form(None, description="Target Milvus collection name"),
        partition_name: Optional[str] = Form(None, description="Target Milvus partition name"),
        bucket_name: Optional[str] = Form(None, description="Target MinIO bucket name"),
        service: ExcelUploadService = Depends(get_excel_upload_service)
):
    """
    上传 Excel 文件，异步进行解析、向量化和存储。
    逻辑完全内聚在 Service 层，Router 仅负责调度。
    """
    # 1. 校验文件名
    if not validate_excel_file(file.filename):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file type. Only .xlsx and .xls are allowed."
        )

    # 2. 读取文件内容
    try:
        file_content = await file.read()
        if not file_content:
            raise HTTPException(status_code=400, detail="File is empty")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read file: {str(e)}")

    # 3. 初始化任务元数据
    file_id = generate_file_id()  # 调用 utils
    real_filename = os.path.basename(file.filename)
    tag_list = parse_tags_string(tags)  # 调用 utils

    upload_tasks[file_id] = {
        "status": UploadStatusEnum.PENDING,
        "message": "Task queued for processing",
        "progress": 0,
        "filename": real_filename,
        "created_at": datetime.now(),
        "result": None,
        "error": None
    }

    # 4. 注册后台任务
    background_tasks.add_task(
        background_process_excel,
        file_id=file_id,
        filename=real_filename,
        file_content=file_content,
        description=description,
        tags=tag_list,
        region_num=region_num,
        collection_name=collection_name,
        partition_name=partition_name,
        bucket_name=bucket_name,
        service=service
    )

    return UploadResponse(
        file_id=file_id,
        filename=real_filename,
        status=UploadStatusEnum.PENDING,
        message="File uploaded successfully. Processing started in background."
    )


@router.get("/status/{file_id}", response_model=TaskStatusResponse)
async def get_task_status(file_id: str):
    """查询特定文件的处理状态"""
    if file_id not in upload_tasks:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No task found for file_id: {file_id}"
        )

    task = upload_tasks[file_id]
    return TaskStatusResponse(
        file_id=file_id,
        status=task["status"],
        progress=task["progress"],
        message=task["message"],
        result=task["result"],
        error=task["error"]
    )


@router.get("/tasks")
async def list_tasks(limit: int = 20, skip: int = 0):
    """列出最近的上传任务"""
    sorted_items = sorted(
        upload_tasks.items(),
        key=lambda x: x[1].get("created_at", datetime.min),
        reverse=True
    )

    paginated = sorted_items[skip: skip + limit]

    return {
        "total": len(upload_tasks),
        "limit": limit,
        "skip": skip,
        "tasks": [
            {
                "file_id": fid,
                "filename": info.get("filename"),
                "status": info["status"],
                "progress": info["progress"],
                "created_at": info["created_at"]
            }
            for fid, info in paginated
        ]
    }


@router.get("/documents_search", response_model=FileListResponse)
async def search_files_by_filename(
        filename_query: str,
        bucket_name: Optional[str] = Form(None),
        service: ExcelUploadService = Depends(get_excel_upload_service)
):
    """
    根据文件名模糊匹配 MinIO 中的文件。
    支持文件名任意位置包含查询字符。
    """
    if not filename_query:
        raise HTTPException(status_code=400, detail="filename_query parameter is required")

    try:
        # 调用 Service 层方法查找文件
        # 修改点：传入 filename_query，Service 层内部处理模糊匹配逻辑
        matched_files = await service.search_files_in_minio(
            filename_query=filename_query,
            bucket_name=bucket_name or settings.MINIO_BUCKET_NAME
        )

        # 转换结果为 Pydantic 模型格式
        file_list = [
            MinioFileInfo(
                file_id=item.get("file_id", "unknown"),
                filename=item.get("filename", item.get("object_name")),
                object_name=item.get("object_name"),
                size=item.get("size", 0),
                last_modified=item.get("last_modified", datetime.now())
            )
            for item in matched_files
        ]

        return FileListResponse(
            query=filename_query,
            count=len(file_list),
            files=file_list
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to search files: {str(e)}")


@router.delete("/{file_id}", response_model=DeleteResponse)
async def delete_document_by_id(
        file_id: str,
        collection_name: Optional[str] = Query(None),
        bucket_name: str = Query(None),
        service: ExcelUploadService = Depends(get_excel_upload_service)
):
    """
    根据 file_id 删除 MinIO 中的文件和 Milvus 中的对应数据。
    路径结构：{MINIO_FILE_PREFIX}/{file_id}/{file_name}
    """
    if not file_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="file_id is required"
        )

    try:
        # 调用 Service 层执行删除逻辑
        # base_document_service.py 中的 delete_file_and_vectors 返回格式为：
        # {"minio_deleted": bool, "milvus_deleted": bool}
        result = await service.delete_file_and_vectors(
            file_id=file_id,
            collection_name=collection_name,
            bucket_name=bucket_name
        )

        minio_deleted = result.get("minio_deleted", False)
        milvus_deleted = result.get("milvus_deleted", False)

        # 根据实际返回的布尔值判断整体成功状态
        # 只要 MinIO 或 Milvus 任意一方执行了删除动作（或确认无需删除），即视为操作完成
        # 如果两者都为 False，可能意味着发生了未捕获的内部错误（尽管 service 层通常会处理异常）
        if not minio_deleted and not milvus_deleted:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Deletion process failed unexpectedly."
            )

        return DeleteResponse(
            success=True,
            message="Document deleted successfully" if (
                        minio_deleted or milvus_deleted) else "No resources found to delete",
            file_id=file_id,
            deleted_from_minio=minio_deleted,
            deleted_from_milvus=milvus_deleted
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting document {file_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error deleting document: {str(e)}"
        )
