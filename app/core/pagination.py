"""分页查询适配器。

同步 ORM 的 Collection.query 支持 offset 分页，而异步客户端未提供等价能力；
因此把这段必要的同步调用单独隔离到线程中，避免业务服务夹杂两套并发模型。
连接与集合加载在启动期预热一次，分页热路径不再重复 load。
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)


def _ensure_connected(connections) -> None:
    """同步 ORM 使用全局 alias 连接，跨线程共享；仅在缺失时建立。"""
    if not connections.has_connection("default"):
        connections.connect(alias="default", uri=settings.MILVUS_URI)


def _warmup(collection_names: List[str]) -> None:
    from pymilvus import Collection, connections

    _ensure_connected(connections)
    for name in collection_names:
        try:
            Collection(name).load()
            logger.info("Pagination backend warmed up collection '%s'", name)
        except Exception as e:
            # 自检失败不阻断启动，与 lifespan 的宽松初始化保持一致
            logger.warning("Could not load collection '%s' during warmup: %s", name, e)


async def warmup(collection_names: List[str]) -> None:
    """启动时在线程内建立同步连接并一次性加载集合。"""
    await asyncio.to_thread(_warmup, collection_names)


def _sync_query(collection_name: str, partition_name: Optional[str],
                page: int, page_size: int, output_fields: List[str], expr: str) -> List[Dict[str, Any]]:
    from pymilvus import Collection, connections

    _ensure_connected(connections)
    return Collection(collection_name).query(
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
