"""Excel 上传任务、任务状态、文件名检索与联动删除接口。"""

import os
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.config import settings
from app.dependencies import get_document_service, get_task_store
from app.schemas.documents import (
    DeleteResponse,
    FileListResponse,
    MinioFileInfo,
    TaskStatusResponse,
    UploadResponse,
    UploadStatusEnum,
)
from app.services.documents import DocumentService
from app.services.tasks import UploadTaskStore, run_excel_upload_task
from app.utils.excel import parse_tags_string, validate_excel_file
from app.utils.ids import generate_file_id

router = APIRouter()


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
        service: DocumentService = Depends(get_document_service),
        store: UploadTaskStore = Depends(get_task_store),
):
    """
    上传 Excel 文件，异步进行解析、向量化和存储。
    逻辑完全内聚在 Service 层，Router 仅负责调度。
    """
    if not validate_excel_file(file.filename):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file type. Only .xlsx and .xls are allowed."
        )

    try:
        file_content = await file.read()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read file: {e}")
    if not file_content:
        raise HTTPException(status_code=400, detail="File is empty")

    file_id = generate_file_id()
    real_filename = os.path.basename(file.filename)
    store.create(file_id, real_filename)

    background_tasks.add_task(
        run_excel_upload_task,
        store=store,
        service=service,
        file_id=file_id,
        filename=real_filename,
        file_content=file_content,
        description=description,
        tags=parse_tags_string(tags),
        region_num=region_num,
        collection_name=collection_name,
        partition_name=partition_name,
        bucket_name=bucket_name,
    )

    return UploadResponse(
        file_id=file_id,
        filename=real_filename,
        status=UploadStatusEnum.PENDING,
        message="File uploaded successfully. Processing started in background."
    )


@router.get("/status/{file_id}", response_model=TaskStatusResponse)
async def get_task_status(file_id: str, store: UploadTaskStore = Depends(get_task_store)):
    """查询特定文件的处理状态"""
    task = store.get(file_id)
    return TaskStatusResponse(
        file_id=file_id,
        status=task["status"],
        progress=task["progress"],
        message=task["message"],
        result=task["result"],
        error=task["error"],
    )


@router.get("/tasks")
async def list_tasks(limit: int = 20, skip: int = 0,
                     store: UploadTaskStore = Depends(get_task_store)):
    """列出最近的上传任务"""
    return store.list(limit=limit, skip=skip)


@router.get("/documents_search", response_model=FileListResponse)
async def search_files_by_filename(
        filename_query: str,
        bucket_name: Optional[str] = Form(None),
        service: DocumentService = Depends(get_document_service)
):
    """
    根据文件名模糊匹配 MinIO 中的文件。
    支持文件名任意位置包含查询字符。
    """
    if not filename_query:
        raise HTTPException(status_code=400, detail="filename_query parameter is required")

    matched_files = await service.search_files_in_minio(
        filename_query=filename_query,
        bucket_name=bucket_name or settings.MINIO_BUCKET_NAME,
    )
    file_list = [
        MinioFileInfo(
            file_id=item.get("file_id", "unknown"),
            filename=item.get("filename", item.get("object_name")),
            object_name=item.get("object_name"),
            size=item.get("size", 0),
            last_modified=item.get("last_modified", datetime.now()),
        )
        for item in matched_files
    ]
    return FileListResponse(query=filename_query, count=len(file_list), files=file_list)


@router.delete("/{file_id}", response_model=DeleteResponse)
async def delete_document_by_id(
        file_id: str,
        collection_name: Optional[str] = Query(None),
        bucket_name: str = Query(None),
        service: DocumentService = Depends(get_document_service)
):
    """
    根据 file_id 删除 MinIO 中的文件和 Milvus 中的对应数据。
    路径结构：{MINIO_FILE_PREFIX}/{file_id}/{file_name}
    """
    if not file_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="file_id is required")

    result = await service.delete_file_and_vectors(
        file_id=file_id, collection_name=collection_name, bucket_name=bucket_name
    )
    minio_deleted = result.get("minio_deleted", False)
    milvus_deleted = result.get("milvus_deleted", False)
    if not minio_deleted and not milvus_deleted:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Deletion process failed unexpectedly."
        )

    return DeleteResponse(
        success=True,
        message="Document deleted successfully" if (minio_deleted or milvus_deleted)
        else "No resources found to delete",
        file_id=file_id,
        deleted_from_minio=minio_deleted,
        deleted_from_milvus=milvus_deleted,
    )
