"""上传任务状态（进程内内存）与后台处理编排。

显式对象替代原先散落在路由模块的全局字典：语义不变，但状态归属清晰，
后续替换为 Redis 只需实现同一组方法。
"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from app.errors import NotFoundError
from app.schemas.documents import UploadStatusEnum
from app.services.documents import DocumentService


class UploadTaskStore:
    def __init__(self):
        self._tasks: Dict[str, Dict[str, Any]] = {}

    def create(self, file_id: str, filename: str) -> None:
        self._tasks[file_id] = {
            "status": UploadStatusEnum.PENDING,
            "message": "Task queued for processing",
            "progress": 0,
            "filename": filename,
            "created_at": datetime.now(),
            "result": None,
            "error": None,
        }

    def update(self, file_id: str, **changes: Any) -> None:
        self._tasks[file_id].update(changes)

    def get(self, file_id: str) -> Dict[str, Any]:
        if file_id not in self._tasks:
            raise NotFoundError(f"No task found for file_id: {file_id}")
        return self._tasks[file_id]

    def list(self, limit: int = 20, skip: int = 0) -> Dict[str, Any]:
        sorted_items = sorted(
            self._tasks.items(),
            key=lambda item: item[1].get("created_at", datetime.min),
            reverse=True,
        )
        paginated = sorted_items[skip:skip + limit]
        return {
            "total": len(self._tasks),
            "limit": limit,
            "skip": skip,
            "tasks": [
                {
                    "file_id": fid,
                    "filename": info.get("filename"),
                    "status": info["status"],
                    "progress": info["progress"],
                    "created_at": info["created_at"],
                }
                for fid, info in paginated
            ],
        }


async def run_excel_upload_task(
        *,
        store: UploadTaskStore,
        service: DocumentService,
        file_id: str,
        filename: str,
        file_content: bytes,
        description: Optional[str],
        tags: List[str],
        region_num: Optional[str],
        collection_name: Optional[str],
        partition_name: Optional[str],
        bucket_name: Optional[str],
) -> None:
    """后台任务：执行解析 / 向量化 / 入库，并把结果写回任务状态。"""
    try:
        store.update(file_id, status=UploadStatusEnum.PROCESSING,
                     message="Parsing Excel and generating embeddings...", progress=30)

        result = await service.upload_and_process_excel(
            file_id=file_id,
            filename=filename,
            file_content=file_content,
            bucket_name=bucket_name,
            region_num=region_num,
            collection_name=collection_name,
            partition_name=partition_name,
            description=description,
            tags=tags,
        )

        if result["success"]:
            store.update(file_id, status=UploadStatusEnum.COMPLETED, progress=100,
                         message=result["message"], result={
                             "minio_path": result["minio_path"],
                             "rows_processed": result["rows_processed"],
                             "vectors_created": result["vectors_created"],
                         })
        else:
            store.update(file_id, status=UploadStatusEnum.FAILED, progress=0,
                         message="Processing failed", error=result.get("error", "Unknown error"))
    except Exception as e:
        store.update(file_id, status=UploadStatusEnum.FAILED, progress=0,
                     message="System error in background task", error=str(e))
