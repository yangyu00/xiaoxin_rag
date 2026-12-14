import asyncio
from typing import List, Optional, Dict, Any
from pymilvus import AsyncMilvusClient, CollectionSchema, MilvusException
from pymilvus.milvus_client.index import IndexParams
import time
import logging

from app.config import settings

logger = logging.getLogger(__name__)


class MyAsyncMilvusClient(AsyncMilvusClient):
    """
    核心层：基于 AsyncMilvusClient 的单例封装
    直接继承 AsyncMilvusClient，复用其所有底层方法 (create_collection, search, insert 等)。
    通过单例模式保证全局唯一实例，减少连接开销。
    """

    _instance: Optional["MyAsyncMilvusClient"] = None
    _initialized: bool = False

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if self._initialized:
            return

        super().__init__(uri=settings.MILVUS_URI)

        self._initialized = True
        logger.info(f"✅ MyAsyncMilvusClient singleton initialized and connected to {settings.MILVUS_URI}")

    async def create_collection(
            self,
            collection_name: str,
            schema: Optional[CollectionSchema] = None,
            dimension: Optional[int] = None,
            index_params: Optional[IndexParams] = None,
            **kwargs
    ):
        logger.info(f"Creating collection '{collection_name}'...")
        # 调用父类方法
        await super().create_collection(
            collection_name=collection_name,
            schema=schema,
            dimension=dimension,
            index_params=index_params,
            **kwargs
        )
        logger.info(f"✅ Collection '{collection_name}' created successfully.")

    # --- 新增/补完功能开始 ---

    async def delete_collection_or_partition(
            self,
            collection_name: str,
            partition_name: Optional[str] = None,
            force: bool = False
    ) -> Dict[str, str]:
        """
        删除集合或分区
        :param collection_name: 集合名称
        :param partition_name: 分区名称 (如果为 None，则删除集合)
        :param force: 是否强制删除 (先释放再删除)
        """
        try:
            # 检查集合是否存在
            all_cols = await super().list_collections()
            if collection_name not in all_cols:
                raise ValueError(f"Collection '{collection_name}' not found")

            if partition_name:
                # --- 删除分区逻辑 ---
                # 检查分区是否存在
                has_part = await super().has_partition(collection_name, partition_name)
                if not has_part:
                    raise ValueError(f"Partition '{partition_name}' not found in collection '{collection_name}'")

                # 如果 force=True，尝试释放分区 (Milvus 通常 release 是针对 collection 或 partition list)
                if force:
                    try:
                        await super().release_partitions(collection_name, [partition_name])
                    except Exception:
                        pass  # 忽略释放错误，继续删除

                await super().drop_partition(collection_name, partition_name)
                return {
                    "message": f"Partition '{partition_name}' in collection '{collection_name}' deleted successfully"}

            else:
                # --- 删除集合逻辑 ---
                if force:
                    try:
                        await super().release_collection(collection_name)
                    except Exception:
                        pass

                await super().drop_collection(collection_name)
                return {"message": f"Collection '{collection_name}' deleted successfully"}

        except ValueError:
            raise
        except Exception as e:
            raise MilvusException(message=f"Failed to delete: {str(e)}")

    async def get_collection_or_partition_stats(
            self,
            collection_name: str,
            partition_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        获取集合或分区的统计信息
        :param collection_name: 集合名称
        :param partition_name: 分区名称 (如果为 None，则获取集合统计)
        """
        try:
            # 检查集合是否存在
            all_cols = await super().list_collections()
            if collection_name not in all_cols:
                return {"exists": False, "error": f"Collection '{collection_name}' not found"}

            if partition_name:
                # --- 获取分区统计 ---
                has_part = await super().has_partition(collection_name, partition_name)
                if not has_part:
                    return {"exists": False, "error": f"Partition '{partition_name}' not found"}

                stats = await super().get_partition_stats(collection_name, partition_name)
                return {
                    "exists": True,
                    "type": "partition",
                    "collection_name": collection_name,
                    "partition_name": partition_name,
                    "statistics": stats
                }
            else:
                # --- 获取集合统计 ---
                # 复用已有的增强版 get_collection_stats 逻辑
                desc = await super().describe_collection(collection_name)
                stats = await super().get_collection_stats(collection_name)
                return {
                    "exists": True,
                    "type": "collection",
                    "collection_name": collection_name,
                    "description": desc,
                    "statistics": stats
                }
        except Exception as e:
            return {"exists": False, "error": str(e)}

    async def list_partitions(
            self, collection_name: str, timeout: Optional[float] = None, **kwargs
    ) -> List[str]:
        """
        列出集合中的所有分区
        """
        try:
            # 检查集合是否存在
            all_cols = await super().list_collections()
            if collection_name not in all_cols:
                raise ValueError(f"Collection '{collection_name}' not found")

            # 调用父类方法
            return await super().list_partitions(collection_name)
        except Exception as e:
            raise MilvusException(message=f"Failed to list partitions: {str(e)}")

    async def delete_by_ids(
            self,
            collection_name: str,
            ids: list,
            partition_name: Optional[str] = None,
            timeout: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        根据 IDs 删除数据
        :param collection_name: 集合名称
        :param ids: 要删除的主键 ID 列表
        :param partition_name: 分区名称 (可选)
        :param timeout: 超时时间
        :return: 删除结果统计
        """
        try:
            if not ids:
                return {"deleted_count": 0, "message": "No IDs provided to delete."}

            logger.info(
                f"Deleting {len(ids)} items from collection '{collection_name}' (partition: {partition_name})... {ids}")

            # 调用父类 AsyncMilvusClient 的 delete 方法
            # 注意：pymilvus 的 delete 方法通常接受 ids 或 filter
            res = await super().delete(
                collection_name=collection_name,
                ids=ids,
                partition_name=partition_name,
                timeout=timeout
            )

            # 兼容不同版本的返回结构，通常包含 delete_count
            deleted_count = res.get("delete_count", len(ids)) if isinstance(res, dict) else len(ids)

            logger.info(f"✅ Successfully deleted {deleted_count} items from '{collection_name}'.")
            return {
                "deleted_count": deleted_count,
                "ids": ids,  # 返回被删除的 ID 以便确认
                "message": "Deletion successful"
            }

        except Exception as e:
            logger.error(f"❌ Failed to delete from {collection_name}: {str(e)}")
            raise MilvusException(message=f"Delete operation failed: {str(e)}")

    async def query_by_ids(
            self,
            collection_name: str,
            ids: list,
            partition_name: Optional[str] = None,
            output_fields: Optional[List[str]] = None,
            timeout: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """
        根据 IDs 列表查询数据
        """
        try:
            if not ids:
                return []

            logger.info(f"Querying {len(ids)} items from collection '{collection_name}'...")

            # 如果未指定输出字段，至少获取主键和基本字段
            if output_fields is None:
                output_fields = ["file_id", "file_path", "text", "metadata", "created_at"]

            # 执行查询
            results = await super().get(
                collection_name=collection_name,
                ids=ids,
                output_fields=output_fields,
                partition_name=partition_name,
                timeout=timeout
            )

            logger.info(f"✅ Successfully queried {len(results)} items.")
            return results

        except Exception as e:
            logger.error(f"❌ Failed to query from {collection_name}: {str(e)}")
            raise MilvusException(message=f"Query operation failed: {str(e)}")

    async def health_check(self) -> Dict[str, Any]:
        """健康检查"""
        try:
            start_time = time.time()
            collections = await self.list_collections()
            elapsed = time.time() - start_time

            return {
                "status": "healthy",
                "response_time_ms": round(elapsed * 1000, 2),  # 保留两位小数
                "collections_count": len(collections),
                "uri": settings.MILVUS_URI
            }
        except Exception as e:
            logger.warning(f"Milvus health check failed: {e}")
            return {
                "status": "unhealthy",
                "error": str(e)
            }

    async def close(self):
        """关闭连接"""
        if self._initialized:
            await super().close()
            logger.info("🔌 Milvus connection closed.")
