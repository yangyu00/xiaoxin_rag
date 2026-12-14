"""Milvus 集合 / 分区的业务服务，以及业务集合的 Schema 定义。"""

import logging
from typing import Any, Dict, List, Optional

from pymilvus import CollectionSchema, DataType, FieldSchema
from pymilvus.milvus_client.index import IndexParams

from app.config import settings
from app.core.milvus_client import MilvusGateway
from app.core.pagination import query_page
from app.errors import BadRequestError, ConflictError, NotFoundError, UpstreamError

logger = logging.getLogger(__name__)


class DocumentSchemaManager:
    """业务文档集合的固定 Schema 与索引定义。"""

    @staticmethod
    def get_schema(vector_dim: int) -> CollectionSchema:
        fields = [
            FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=False),
            FieldSchema(name="file_id", dtype=DataType.VARCHAR, max_length=255, description="业务文件ID"),
            FieldSchema(name="file_path", dtype=DataType.VARCHAR, max_length=500, description="文件minio存储路径"),
            FieldSchema(name="text", dtype=DataType.VARCHAR, max_length=65535),
            FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=vector_dim),
            FieldSchema(name="metadata", dtype=DataType.JSON),
            FieldSchema(name="created_at", dtype=DataType.INT64),
        ]
        return CollectionSchema(
            fields=fields,
            description="Document vector storage for business logic",
            enable_dynamic_field=True,
        )

    @staticmethod
    def get_index_params() -> IndexParams:
        index_params = IndexParams()
        index_params.add_index(
            field_name="embedding",
            index_type="HNSW",
            metric_type="COSINE",
            params={"M": 16, "efConstruction": 200},
        )
        return index_params


class CollectionService:
    def __init__(self, milvus: MilvusGateway):
        self.milvus = milvus

    async def initialize_collections(self) -> None:
        """启动时按业务 Schema 创建/加载集合，并确保默认分区存在。"""
        collections = settings.MILVUS_COLLECTION_NAMES
        partitions = settings.MILVUS_PARTITION_NAMES
        logger.info(f"Initializing business collections: {collections}")
        if partitions:
            logger.info(f"Ensuring default partitions exist: {partitions}")

        existing = await self.milvus.list_collections()
        schema = DocumentSchemaManager.get_schema(settings.MILVUS_VECTOR_DIMENSION)
        index_params = DocumentSchemaManager.get_index_params()

        for name in collections:
            if name in existing:
                logger.info(f"Collection '{name}' already exists. Skipping creation.")
            else:
                logger.info(f"Creating new business collection: '{name}' with custom schema...")
                try:
                    await self.milvus.create_collection(
                        collection_name=name, schema=schema, index_params=index_params
                    )
                    logger.info(f"Collection '{name}' created successfully.")
                except Exception as e:
                    logger.error(f"Failed to create collection '{name}': {e}")
                    raise

            try:
                await self.milvus.load_collection(name)
                logger.info(f"Collection '{name}' loaded into memory.")
            except Exception as e:
                logger.warning(f"Could not load collection '{name}' immediately: {e}")

            if partitions:
                await self._ensure_partitions_exist(name, partitions)

    async def _ensure_partitions_exist(self, collection_name: str, partition_names: List[str]) -> None:
        try:
            existing = await self.milvus.list_partitions(collection_name)
            for name in partition_names:
                if name in existing:
                    logger.debug(f"Partition '{name}' in collection '{collection_name}' already exists.")
                else:
                    logger.info(f"Creating partition '{name}' in collection '{collection_name}'...")
                    await self.milvus.create_partition(collection_name=collection_name, partition_name=name)
                    logger.info(f"Partition '{name}' created successfully.")
        except Exception as e:
            logger.error(f"Failed to ensure partitions for collection '{collection_name}': {e}")

    async def list_collections(self) -> List[str]:
        return await self.milvus.list_collections()

    @staticmethod
    def _build_schema(schema_data: Dict[str, Any], description: str) -> CollectionSchema:
        if "fields" not in schema_data:
            raise BadRequestError("Schema must contain 'fields' list")

        fields = []
        for field in schema_data["fields"]:
            dtype_str = field.get("dtype", "VARCHAR").upper()
            dtype = getattr(DataType, dtype_str, None)
            if dtype is None:
                raise BadRequestError(f"Invalid data type: {dtype_str}")

            extra = {}
            if dtype in (DataType.FLOAT_VECTOR, DataType.BINARY_VECTOR):
                if "dim" not in field:
                    raise BadRequestError(f"Vector field '{field['name']}' requires 'dim' parameter")
                extra["dim"] = field["dim"]
            elif dtype == DataType.VARCHAR:
                extra["max_length"] = field.get("max_length", 65535)

            fields.append(FieldSchema(
                name=field["name"],
                dtype=dtype,
                is_primary=field.get("is_primary", False),
                auto_id=field.get("auto_id", False),
                description=field.get("description", ""),
                **extra,
            ))
        return CollectionSchema(
            fields=fields,
            description=schema_data.get("description", description),
            enable_dynamic_field=schema_data.get("enable_dynamic_field", True),
        )

    @staticmethod
    def _build_index_params(index_params_data: Optional[List[Dict[str, Any]]]) -> IndexParams:
        index_params = IndexParams()
        for conf in index_params_data or []:
            field_name = conf.get("field_name")
            if not field_name:
                raise BadRequestError("Index configuration missing 'field_name'")
            index_params.add_index(
                field_name=field_name,
                index_type=conf.get("index_type", "HNSW"),
                metric_type=conf.get("metric_type", "COSINE"),
                params=conf.get("params", {}),
            )
        return index_params

    async def create_collection(self, collection_name: str, schema_data: Dict[str, Any],
                                index_params_data: Optional[List[Dict[str, Any]]] = None,
                                description: str = "") -> Dict[str, str]:
        """按用户提交的字段/索引定义动态建集合。"""
        if collection_name in await self.milvus.list_collections():
            raise ConflictError(f"Collection '{collection_name}' already exists")

        schema = self._build_schema(schema_data, description)
        index_params = self._build_index_params(index_params_data)
        try:
            await self.milvus.create_collection(
                collection_name=collection_name, schema=schema, index_params=index_params
            )
        except Exception as e:
            raise UpstreamError(f"Failed to create collection: {e}")

        try:
            await self.milvus.load_collection(collection_name)
        except Exception as load_err:
            logger.warning(f"Collection '{collection_name}' created but failed to load immediately: {load_err}")

        return {
            "message": f"Collection '{collection_name}' created successfully with custom schema.",
            "schema_fields": [f.name for f in schema.fields],
            "indexes_created": len(index_params_data) if index_params_data else 0,
        }

    async def delete_collection_or_partition(self, collection_name: str,
                                             partition_name: Optional[str] = None,
                                             force: bool = False) -> Dict[str, str]:
        try:
            if partition_name is None:
                if force:
                    await self.milvus.release_collection(collection_name=collection_name)
                await self.milvus.drop_collection(collection_name=collection_name)
                return {"status": "success", "message": f"Collection '{collection_name}' deleted."}

            load_state = await self.milvus.get_load_state(
                collection_name=collection_name, partition_name=partition_name
            )
            if force and load_state.get("state").name == "Loaded":
                await self.milvus.release_partitions(
                    collection_name=collection_name, partition_names=[partition_name]
                )
            await self.milvus.drop_partition(
                collection_name=collection_name, partition_name=partition_name
            )
            return {"status": "success", "message": f"Partition '{partition_name}' deleted."}
        except Exception as e:
            raise UpstreamError(f"An unexpected error occurred: {e}")

    async def get_collection_or_partition_stats(self, collection_name: str,
                                                partition_name: Optional[str] = None) -> Dict[str, Any]:
        try:
            if collection_name not in await self.milvus.list_collections():
                raise NotFoundError(f"Collection '{collection_name}' not found")

            if partition_name:
                if not await self.milvus.has_partition(collection_name, partition_name):
                    raise NotFoundError(f"Partition '{partition_name}' not found")
                stats = await self.milvus.get_partition_stats(collection_name, partition_name)
                return {
                    "exists": True,
                    "type": "partition",
                    "collection_name": collection_name,
                    "partition_name": partition_name,
                    "statistics": stats,
                }

            description = await self.milvus.describe_collection(collection_name)
            stats = await self.milvus.get_collection_stats(collection_name)
            return {
                "exists": True,
                "type": "collection",
                "collection_name": collection_name,
                "description": description,
                "statistics": stats,
            }
        except NotFoundError:
            raise
        except Exception as e:
            raise BadRequestError(str(e))

    async def list_partitions(self, collection_name: str) -> List[str]:
        try:
            if collection_name not in await self.milvus.list_collections():
                raise UpstreamError(f"Failed to list partitions: Collection '{collection_name}' not found")
            return await self.milvus.list_partitions(collection_name)
        except UpstreamError:
            raise
        except Exception as e:
            raise UpstreamError(f"Failed to list partitions: {e}")

    async def query_collection_paginated(self, collection_name: str,
                                         partition_name: Optional[str] = None,
                                         page: int = 1, page_size: int = 100,
                                         output_fields: Optional[List[str]] = None,
                                         expr: str = "") -> Dict[str, Any]:
        try:
            if not await self.milvus.has_collection(collection_name):
                raise BadRequestError(f"Collection '{collection_name}' not found")
            if partition_name and partition_name not in await self.milvus.list_partitions(collection_name):
                raise BadRequestError(
                    f"Partition '{partition_name}' not found in collection '{collection_name}'"
                )

            results = await query_page(
                collection_name=collection_name,
                partition_name=partition_name,
                page=page,
                page_size=page_size,
                output_fields=output_fields or [],
                expr=expr,
            )

            total_count = None
            try:
                stats = await self.get_collection_or_partition_stats(collection_name, partition_name)
                total_count = int(stats.get("statistics", {}).get("row_count", "0"))
            except Exception as stat_err:
                logger.warning(f"Failed to get total count for pagination: {stat_err}")

            has_next = len(results) == page_size
            if not has_next:
                calculated_total = (page - 1) * page_size + len(results)
                if total_count is None or calculated_total > total_count:
                    total_count = calculated_total

            return {
                "data": results,
                "page": page,
                "page_size": page_size,
                "has_next": has_next,
                "total_count": total_count,
                "partition": partition_name,
            }
        except BadRequestError:
            raise
        except Exception as e:
            raise UpstreamError(f"Query failed: {e}")
