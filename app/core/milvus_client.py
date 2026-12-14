"""Milvus SDK 适配层：只做连接、健康检查与通用 SDK 调用封装。"""

import logging
import time
from typing import Any, Dict, List, Optional

from pymilvus import AsyncMilvusClient

from app.config import settings
from app.errors import UpstreamError

logger = logging.getLogger(__name__)


class MilvusGateway(AsyncMilvusClient):
    """继承 AsyncMilvusClient，复用其全部底层能力，仅补充应用级健康检查。"""

    def __init__(self):
        super().__init__(uri=settings.MILVUS_URI)
        logger.info(f"MyAsyncMilvusClient initialized and connected to {settings.MILVUS_URI}")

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
            logger.error(f"Failed to delete from {collection_name}: {e}")
            raise UpstreamError(f"Delete operation failed: {e}")

    async def query_by_ids(
            self,
            collection_name: str,
            ids: list,
            partition_name: Optional[str] = None,
            output_fields: Optional[List[str]] = None,
            timeout: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if not ids:
            return []
        try:
            return await super().get(
                collection_name=collection_name,
                ids=ids,
                output_fields=output_fields or ["file_id", "file_path", "text", "metadata", "created_at"],
                partition_name=partition_name,
                timeout=timeout,
            )
        except Exception as e:
            logger.error(f"Failed to query from {collection_name}: {e}")
            raise UpstreamError(f"Query operation failed: {e}")

    async def query_by_filter(
            self,
            collection_name: str,
            ids: list,
            partition_name: Optional[str] = None,
            output_fields: Optional[List[str]] = None,
            timeout: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """按主键列表做一次标量查询，精确取回含 JSON 字段在内的所有字段。

        与 query_by_ids(get) 的区别：走 query(filter=...) 而非 get(ids=...)，
        用于绕开部分 pymilvus 版本 get 返回 JSON 字段不完整的问题。
        id 强制转 int，既匹配 INT64 主键，也避免表达式注入。
        """
        if not ids:
            return []
        try:
            int_ids = [int(i) for i in ids]
        except (TypeError, ValueError) as e:
            raise UpstreamError(f"Invalid id for query filter: {e}")

        expr = f"id in [{', '.join(str(i) for i in int_ids)}]"
        try:
            return await super().query(
                collection_name=collection_name,
                filter=expr,
                output_fields=output_fields or [
                    "id", "file_id", "file_path", "text", "metadata", "created_at"
                ],
                partition_names=[partition_name] if partition_name else None,
                timeout=timeout,
            )
        except Exception as e:
            logger.error(f"Failed to query from {collection_name}: {e}")
            raise UpstreamError(f"Query operation failed: {e}")

    async def health_check(self) -> Dict[str, Any]:
        try:
            start_time = time.time()
            collections = await self.list_collections()
            return {
                "status": "healthy",
                "response_time_ms": round((time.time() - start_time) * 1000, 2),
                "collections_count": len(collections),
                "uri": settings.MILVUS_URI,
            }
        except Exception as e:
            logger.warning(f"Milvus health check failed: {e}")
            return {"status": "unhealthy", "error": str(e)}

    async def close(self):
        await super().close()
        logger.info("Milvus connection closed.")
