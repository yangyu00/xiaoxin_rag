"""上传任务状态（进程内内存）与后台处理编排。

状态由 UploadTaskStore 集中持有，按同一组方法读写；终态任务按时间有界淘汰。
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.config import settings
from app.errors import NotFoundError
from app.schemas.documents import UploadStatusEnum
from app.services.documents import DocumentService

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({UploadStatusEnum.COMPLETED, UploadStatusEnum.FAILED})


class UploadTaskStore:
    def __init__(self, max_size: int = settings.TASK_STORE_MAX_SIZE):
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._max_size = max_size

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
        self._prune()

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

    def _prune(self) -> None:
        """只淘汰最旧的终态任务，进行中任务永不淘汰；因此条目数有软上限。"""
        excess = len(self._tasks) - self._max_size
        if excess <= 0:
            return
        terminal = sorted(
            (info["created_at"], fid)
            for fid, info in self._tasks.items()
            if info["status"] in TERMINAL_STATUSES
        )
        for _, fid in terminal[:excess]:
            del self._tasks[fid]
        logger.debug("Pruned %s terminal upload tasks", min(excess, len(terminal)))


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
    """后台任务：执行解析 / 向量化 / 入库，并把结果写回任务状态。

    服务层以异常表达失败，这里集中翻译成 FAILED 状态，不再解析 ``success`` 字段。
    """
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
    except Exception as e:
        logger.error("[%s] Background upload task failed: %s", file_id, e)
        store.update(file_id, status=UploadStatusEnum.FAILED, progress=0,
                     message="Processing failed", error=str(e))
    else:
        store.update(file_id, status=UploadStatusEnum.COMPLETED, progress=100,
                     message=result["message"], result={
                         "minio_path": result["minio_path"],
                         "rows_processed": result["rows_processed"],
                         "vectors_created": result["vectors_created"],
                     })
