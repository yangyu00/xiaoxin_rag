"""Milvus SDK 适配层：只做连接、健康检查与通用 SDK 调用封装。"""

import logging
import time
from typing import Any, Dict, Optional

from pymilvus import AsyncMilvusClient

from app.config import settings
from app.errors import UpstreamError

logger = logging.getLogger(__name__)


class MilvusGateway(AsyncMilvusClient):
    """继承 AsyncMilvusClient，复用其全部底层能力，仅补充应用级健康检查。"""

    def __init__(self):
        super().__init__(uri=settings.MILVUS_URI)
        logger.info("MilvusGateway initialized and connected to %s", settings.MILVUS_URI)

    async def delete_by_ids(
            self,
            collection_name: str,
            ids: list,
            partition_name: Optional[str] = None,
            timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        if not ids:
            return {"deleted_count": 0, "message": "No IDs provided to delete."}
        try:
            res = await super().delete(
                collection_name=collection_name,
                ids=ids,
                partition_name=partition_name,
                timeout=timeout,
            )
            deleted_count = res.get("delete_count", len(ids)) if isinstance(res, dict) else len(ids)
            return {"deleted_count": deleted_count, "ids": ids, "message": "Deletion successful"}
        except Exception as e:
            logger.error("Failed to delete from %s: %s", collection_name, e)
            raise UpstreamError(f"Delete operation failed: {e}") from e

    async def health_check(self) -> Dict[str, Any]:
        try:
            start_time = time.perf_counter()
            collections = await self.list_collections()
            return {
                "status": "healthy",
                "response_time_ms": round((time.perf_counter() - start_time) * 1000, 2),
                "collections_count": len(collections),
                "uri": settings.MILVUS_URI,
            }
        except Exception as e:
            logger.warning("Milvus health check failed: %s", e)
            return {"status": "unhealthy", "error": str(e)}

    async def close(self):
        await super().close()
        logger.info("Milvus connection closed.")
