"""分页查询适配器。

同步 ORM 的 Collection.query 支持 offset 分页，而异步客户端未提供等价能力；
因此把这段必要的同步调用单独隔离到线程中，避免业务服务夹杂两套并发模型。
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)


def _sync_query(collection_name: str, partition_name: Optional[str],
                page: int, page_size: int, output_fields: List[str], expr: str) -> List[Dict[str, Any]]:
    from pymilvus import Collection, connections

    try:
        connections.connect(alias="default", uri=settings.MILVUS_URI)
    except Exception as conn_err:
        if "connected" not in str(conn_err).lower():
            raise Exception(f"Connection failed: {conn_err}")

    col = Collection(collection_name)
    try:
        col.load(partition_names=[partition_name] if partition_name else None)
    except Exception as load_err:
        logger.warning(f"Load collection/partition warning: {load_err}")

    return col.query(
        expr=expr,
        partition_names=[partition_name] if partition_name else None,
        output_fields=output_fields,
        limit=page_size,
        offset=(page - 1) * page_size,
    )


async def query_page(
        collection_name: str,
        partition_name: Optional[str] = None,
        page: int = 1,
        page_size: int = 100,
        output_fields: Optional[List[str]] = None,
        expr: str = "",
) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(
        _sync_query,
        collection_name,
        partition_name,
        page,
        page_size,
        output_fields or [],
        expr,
    )
