import asyncio
from typing import List, Optional, Dict, Any
from pymilvus import Collection, CollectionSchema, FieldSchema, DataType, MilvusException
from pymilvus.milvus_client.index import IndexParams
import logging

from app.core.milvus_client import MyAsyncMilvusClient
from app.config import settings

logger = logging.getLogger(__name__)


class DocumentSchemaManager:
    """
    业务层：定义文档向量的具体 Schema 结构
    """

    @staticmethod
    def get_schema(vector_dim: int) -> CollectionSchema:
        fields = [
            FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=False),
            # --- 业务特定字段 ---
            FieldSchema(name="file_id", dtype=DataType.VARCHAR, max_length=255, description="业务文件ID"),
            FieldSchema(name="file_path", dtype=DataType.VARCHAR, max_length=500, description="文件minio存储路径"),
            # --- 文本、向量与元数据 ---
            FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=vector_dim),
            FieldSchema(name="metadata", dtype=DataType.JSON),
            FieldSchema(name="created_at", dtype=DataType.INT64)
        ]

        return CollectionSchema(
            fields=fields,
            description="Document vector storage for business logic",
            enable_dynamic_field=True
        )

    @staticmethod
    def get_index_params() -> IndexParams:
        index_params = IndexParams()
        index_params.add_index(
            field_name="embedding",
            index_type="HNSW",
            metric_type="COSINE",
            params={"M": 16, "efConstruction": 200}
        )
        return index_params


class CollectionService:
    """
    业务服务层：封装基于特定 Schema 的业务操作及初始化逻辑
    """

    def __init__(self):
        self.core_client = MyAsyncMilvusClient()

    async def initialize_collections(self):
        """
        【关键方法】项目启动时调用
        根据配置确保所有业务集合存在，并按业务 Schema 初始化
        """
        # 1. 获取配置的集合名称列表
        collection_config = settings.MILVUS_COLLECTION_NAMES
        # 2. 获取配置的分区名称列表
        partition_config = getattr(settings, 'MILVUS_PARTITION_NAMES', [])

        if isinstance(collection_config, str):
            target_collections = [collection_config]
        elif isinstance(collection_config, list):
            target_collections = collection_config
        else:
            logger.error("Invalid MILVUS_COLLECTION_NAMES config")
            return

        logger.info(f"🚀 Initializing business collections: {target_collections}")

        if partition_config:
            logger.info(f"📂 Ensuring default partitions exist: {partition_config}")

        existing_collections = await self.core_client.list_collections()

        schema = DocumentSchemaManager.get_schema(settings.MILVUS_VECTOR_DIMENSION)
        index_params = DocumentSchemaManager.get_index_params()

        for col_name in target_collections:
            if col_name in existing_collections:
                logger.info(f"✅ Collection '{col_name}' already exists. Skipping creation.")
                # 可选：在这里可以添加逻辑检查现有 Schema 是否与当前业务 Schema 一致
            else:
                logger.info(f"⚙️ Creating new business collection: '{col_name}' with custom schema...")
                try:
                    # 调用核心层的通用方法，但传入业务层定义的 Schema
                    await self.core_client.create_collection(
                        collection_name=col_name,
                        schema=schema,
                        index_params=index_params
                    )
                    logger.info(f"✅ Collection '{col_name}' created successfully.")
                except Exception as e:
                    logger.error(f"❌ Failed to create collection '{col_name}': {e}")
                    raise

            # 确保加载
            try:
                await self.core_client.load_collection(col_name)
                logger.info(f"📦 Collection '{col_name}' loaded into memory.")
            except Exception as e:
                logger.warning(f"⚠️ Could not load collection '{col_name}' immediately: {e}")

            if partition_config:
                await self._ensure_partitions_exist(col_name, partition_config)

    async def _ensure_partitions_exist(self, collection_name: str, partition_names: List[str]):
        """
        辅助方法：检查并创建指定的分区
        """
        try:
            # 获取当前集合已有的分区
            existing_partitions = await self.core_client.list_partitions(collection_name)

            for p_name in partition_names:
                if p_name in existing_partitions:
                    logger.debug(f"✅ Partition '{p_name}' in collection '{collection_name}' already exists.")
                else:
                    logger.info(f"⚙️ Creating partition '{p_name}' in collection '{collection_name}'...")
                    await self.core_client.create_partition(collection_name=collection_name, partition_name=p_name)
                    logger.info(f"✅ Partition '{p_name}' created successfully.")

        except Exception as e:
            logger.error(f"❌ Failed to ensure partitions for collection '{collection_name}': {e}")

    async def list_collections(self) -> List[str]:
        """列出所有集合"""
        try:
            return await self.core_client.list_collections()
        except Exception as e:
            raise Exception(f"Failed to list collections: {str(e)}")

    async def create_collection(
            self,
            collection_name: str,
            schema_data: Dict[str, Any],
            index_params_data: Optional[List[Dict[str, Any]]] = None,
            description: str = ""
    ) -> Dict[str, str]:
        """
        动态创建集合
        :param collection_name: 集合名称
        :param schema_data: 用户传入的 Schema 定义 (字典格式)
        :param index_params_data: 用户传入的索引参数列表 (列表格式)
        :param description: 集合描述
        """

        try:
            # 1. 检查集合是否存在
            existing_collections = await self.core_client.list_collections()
            if collection_name in existing_collections:
                raise ValueError(f"Collection '{collection_name}' already exists")

            # 2. 构建 CollectionSchema 对象
            # 假设 schema_data 格式为: {"fields": [...], "description": "..."}

            fields = []
            if "fields" not in schema_data:
                raise ValueError("Schema must contain 'fields' list")

            for field in schema_data["fields"]:
                # 将字典转换为 FieldSchema 对象
                # 注意：DataType 需要从字符串映射，例如 "FLOAT_VECTOR" -> DataType.FLOAT_VECTOR
                dtype_str = field.get("dtype", "VARCHAR").upper()
                dtype = getattr(DataType, dtype_str, None)

                if dtype is None:
                    raise ValueError(f"Invalid data type: {dtype_str}")

                # 处理特殊类型参数
                extra_params = {}
                if dtype == DataType.FLOAT_VECTOR or dtype == DataType.BINARY_VECTOR:
                    if "dim" not in field:
                        raise ValueError(f"Vector field '{field['name']}' requires 'dim' parameter")
                    extra_params["dim"] = field["dim"]
                elif dtype == DataType.VARCHAR:
                    if "max_length" not in field:
                        # 默认最大长度，防止报错
                        extra_params["max_length"] = 65535
                    else:
                        extra_params["max_length"] = field["max_length"]

                fs = FieldSchema(
                    name=field["name"],
                    dtype=dtype,
                    is_primary=field.get("is_primary", False),
                    auto_id=field.get("auto_id", False),
                    description=field.get("description", ""),
                    **extra_params
                )
                fields.append(fs)

            schema = CollectionSchema(
                fields=fields,
                description=schema_data.get("description", description),
                enable_dynamic_field=schema_data.get("enable_dynamic_field", True)
            )

            # 3. 构建 IndexParams 对象
            index_params = IndexParams()
            if index_params_data:
                for idx_conf in index_params_data:
                    field_name = idx_conf.get("field_name")
                    index_type = idx_conf.get("index_type", "HNSW")
                    metric_type = idx_conf.get("metric_type", "COSINE")
                    params = idx_conf.get("params", {})

                    if not field_name:
                        raise ValueError("Index configuration missing 'field_name'")

                    index_params.add_index(
                        field_name=field_name,
                        index_type=index_type,
                        metric_type=metric_type,
                        params=params
                    )

            # 4. 调用核心层创建
            await self.core_client.create_collection(
                collection_name=collection_name,
                schema=schema,
                index_params=index_params
            )

            # 5. 尝试加载集合 (可选，视业务需求而定，动态创建后通常立即加载以便写入)
            try:
                await self.core_client.load_collection(collection_name)
                logger.info(f"Collection '{collection_name}' created and loaded successfully.")
            except Exception as load_err:
                logger.warning(f"Collection '{collection_name}' created but failed to load immediately: {load_err}")

            return {
                "message": f"Collection '{collection_name}' created successfully with custom schema.",
                "schema_fields": [f.name for f in fields],
                "indexes_created": len(index_params_data) if index_params_data else 0
            }

        except ValueError as ve:
            logger.warning(f"Validation error for collection '{collection_name}': {ve}")
            raise ve  # 抛出给路由层处理为 400/409
        except MilvusException as me:
            logger.error(f"Milvus error creating collection '{collection_name}': {me}")
            raise Exception(f"Milvus operation failed: {me.message}")
        except Exception as e:
            logger.error(f"Unexpected error creating collection '{collection_name}': {e}")
            raise Exception(f"Failed to create collection: {str(e)}")

    async def delete_collection_or_partition(
            self,
            collection_name: str,
            partition_name: Optional[str] = None,
            force: bool = False
    ) -> Dict[str, str]:
        """
        删除集合或分区。
        如果删除分区，会先检查其加载状态，若已加载则先释放再删除。
        """
        try:
            # 情况一：删除整个集合
            if partition_name is None:
                if force:
                    await self.core_client.release_collection(collection_name=collection_name)
                await self.core_client.drop_collection(collection_name=collection_name)
                return {"status": "success", "message": f"Collection '{collection_name}' deleted."}

            # 情况二：删除指定分区
            else:
                # 1. 检查分区的加载状态
                load_state = await self.core_client.get_load_state(
                    collection_name=collection_name,
                    partition_name=partition_name
                )

                # 2. 如果分区已加载，则先释放它
                # load_state 是一个字典，例如 {'state': <LoadState: Loaded>}
                if force and load_state.get('state').name == 'Loaded':
                    await self.core_client.release_partitions(
                        collection_name=collection_name,
                        partition_names=[partition_name]
                    )

                # 3. 执行删除分区操作
                await self.core_client.drop_partition(
                    collection_name=collection_name,
                    partition_name=partition_name
                )

                return {"status": "success", "message": f"Partition '{partition_name}' deleted."}

        except MilvusException as e:
            # 捕获 Milvus 特有的异常，以便更清晰地处理
            raise Exception(f"Milvus operation failed: {e.message}") from e
        except Exception as e:
            # 捕获其他未知异常
            raise Exception(f"An unexpected error occurred: {str(e)}") from e

    async def get_collection_or_partition_stats(
            self,
            collection_name: str,
            partition_name: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        业务层：获取集合或分区统计
        """
        result = await self.core_client.get_collection_or_partition_stats(
            collection_name=collection_name,
            partition_name=partition_name
        )

        if not result.get("exists", False):
            error_msg = result.get("error", "Not found")
            raise ValueError(error_msg)

        return result

    async def list_partitions(self, collection_name: str) -> List[str]:
        """
        业务层：列出分区
        """
        try:
            return await self.core_client.list_partitions(collection_name)
        except Exception as e:
            raise Exception(f"Failed to list partitions: {str(e)}")

    async def query_collection_paginated(
            self,
            collection_name: str,
            partition_name: Optional[str] = None,
            page: int = 1,
            page_size: int = 100,
            output_fields: Optional[List[str]] = None,
            expr: str = ""
    ) -> Dict[str, Any]:
        """
        分页查询 Collection 或 Partition 中的数据
        """
        try:
            # 1. 检查集合是否存在
            if not await self.core_client.has_collection(collection_name):
                raise ValueError(f"Collection '{collection_name}' not found")

            # 2. 如果指定了分区，检查分区是否存在
            if partition_name:
                partitions = await self.core_client.list_partitions(collection_name)
                if partition_name not in partitions:
                    raise ValueError(f"Partition '{partition_name}' not found in collection '{collection_name}'")

            # 3. 确定输出字段
            fields_to_return = output_fields if output_fields else []

            # 4. 计算 offset
            offset = (page - 1) * page_size

            # 5. 执行查询 (使用同步 Collection 对象在线程中运行)
            def _sync_query():
                from pymilvus import connections, Collection

                # 确保在同步线程中存在有效连接
                # 尝试获取默认连接，如果不存在则尝试连接 (假设配置在 settings 中)
                try:
                    # 检查是否有活跃的连接，如果没有则创建一个
                    # 注意：这里需要知道 Milvus 的地址。通常从 settings 获取。
                    # 如果 MyAsyncMilvusClient 已经管理了连接，最好复用其 alias。
                    # 假设 MyAsyncMilvusClient 使用的是 'default' 别名或者需要在当前线程重新连接

                    # 方案 A: 如果 MyAsyncMilvusClient 内部使用了特定的 alias，这里需要一致
                    # 方案 B (通用): 尝试连接，如果已连接则忽略异常
                    from app.config import settings  # 假设你有 settings 模块存储 MILVUS_URI

                    uri = getattr(settings, 'MILVUS_URI', 'http://localhost:19530')

                    # 尝试连接，如果已存在则 catch 异常
                    try:
                        connections.connect(alias="default", uri=uri)
                    except Exception as conn_err:
                        # 如果是因为 "Connecting to connected alias" 之类的错误，可以忽略
                        if "connected" not in str(conn_err).lower():
                            raise conn_err

                except Exception as e:
                    logger.error(f"Failed to establish milvus connection in thread: {e}")
                    raise Exception(f"Connection failed: {str(e)}")

                col = Collection(collection_name)

                try:
                    col.load(partition_names=[partition_name] if partition_name else None)
                except Exception as load_err:
                    logger.warning(f"Load collection/partition warning: {load_err}")

                res = col.query(
                    expr=expr,
                    partition_names=[partition_name] if partition_name else None,
                    output_fields=fields_to_return,
                    limit=page_size,
                    offset=offset
                )
                return res

            # 在线程池中运行同步查询
            results = await asyncio.to_thread(_sync_query)

            # 6. 获取总条数
            total_count = None
            try:
                stats_result = await self.core_client.get_collection_or_partition_stats(
                    collection_name=collection_name,
                    partition_name=partition_name
                )
                if stats_result.get("exists"):
                    stats_data = stats_result.get("statistics", {})
                    row_count_str = stats_data.get("row_count", "0")
                    total_count = int(row_count_str)
            except Exception as stat_err:
                logger.warning(f"Failed to get total count for pagination: {stat_err}")

            has_next = len(results) == page_size

            if not has_next:
                calculated_total = offset + len(results)
                # 只有当计算出的总数大于 stats 返回的总数时，才使用计算值（防止 stats 因其他原因偏大，虽然罕见）
                if total_count is None or calculated_total > total_count:
                    total_count = calculated_total

            return {
                "data": results,
                "page": page,
                "page_size": page_size,
                "has_next": has_next,
                "total_count": total_count,
                "partition": partition_name
            }

        except Exception as e:
            logger.error(f"Error querying collection {collection_name}: {e}")
            raise Exception(f"Query failed: {str(e)}")
