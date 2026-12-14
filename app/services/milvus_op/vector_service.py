from typing import List, Optional, Dict, Any
from datetime import datetime
import logging
import uuid
import json

from app.config import settings
from app.core.milvus_client import MyAsyncMilvusClient
from app.core.embeddings_api import AsyncEmbeddingAPI
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


# --- Pydantic Models (保持不变) ---
class SearchResultItem(BaseModel):
    """搜索结果项"""
    id: str = Field(..., description="向量ID")
    file_id: str = Field(..., description="文件ID")
    file_path: str = Field(..., description="文件路径")
    text: str = Field(..., description="问题")
    content: str = Field(..., description="答案")
    metadata: Optional[Dict[str, Any]] = Field(None, description="元数据")
    similarity_score: float = Field(..., description="相似度分数")
    distance: float = Field(..., description="距离")
    source: str = Field(..., description="所属集合和分区")


class SearchResponseData(BaseModel):
    """搜索响应数据结构"""
    query: str
    results: List[SearchResultItem]
    total: int
    search_time_ms: float


import uuid
import random
from datetime import datetime


def generate_18_digit_id() -> str:
    """
    生成一个 18 位的纯数字唯一 ID。
    格式：14位年月日时分秒 + 4位数字（优先从 UUID 提取，不足则随机补齐）。

    Returns:
        str: 18 位的纯数字字符串 ID
    """
    # 1. 获取年月日时分秒 (14位纯数字)
    time_part = datetime.now().strftime("%Y%m%d%H%M%S")

    # 2. 提取 UUID 中的纯数字
    raw_uuid = uuid.uuid4().hex
    uuid_digits = ''.join(char for char in raw_uuid if char.isdigit())

    # 3. 确保提取的数字至少有 4 位，不足则用随机数补齐
    if len(uuid_digits) < 4:
        needed = 4 - len(uuid_digits)
        uuid_digits += ''.join(str(random.randint(0, 9)) for _ in range(needed))

    # 4. 截取前 4 位，防止提取的数字过多
    uuid_part = uuid_digits[:4]

    # 5. 拼接成 18 位纯数字 ID
    return f"{time_part}{uuid_part}"


class VectorService:
    """
    业务服务层：封装向量搜索、插入等业务逻辑
    """

    def __init__(self):
        self.core_client = MyAsyncMilvusClient()
        self.embedding_api = AsyncEmbeddingAPI()

    async def insert_qa(
            self,
            query: str,
            answer: str,
            id: Optional[str],
            region_num: Optional[str],
            collection_name: Optional[str],
            metadata_str: Optional[str]
    ) -> List[int]:
        """
        插入 QA 向量数据到 Milvus

        Args:
            query: 问题文本 (对应 text 字段)
            answer: 回答文本 (存入 metadata 的 content 字段)
            region_num: 区域编号 (用于确定 partition_name，格式为 f"region{region_num}")
            collection_name: 集合名称
            metadata_str: JSON 格式的元数据字符串

        Returns:
            插入数据的 ID 列表
        """
        # 1. 确定集合名称 (Collection Name)
        target_collection = collection_name if collection_name else settings.MILVUS_DEFAULT_COLLECTION

        # 2. 确定分区名称 (Partition Name)
        # 规则：region_num 用来确定 partition_name，具体为 f"region{region_num}"
        # 如果 region_num 为空，则 partition_name 为 None (写入默认分区)
        target_partition = f"region{region_num}" if region_num else None

        # 3. 获取 Embedding
        try:
            query_embedding = await self.embedding_api.get_embedding(query)
        except Exception as e:
            logger.error(f"Failed to get embedding for query: {e}")
            raise ValueError(f"Embedding generation failed: {str(e)}")

        # 4. 准备业务特定字段
        now = datetime.now()
        vector_id = id if id else generate_18_digit_id()
        file_id = f"single_{now.strftime('%Y%m%d%H%M%S')}_{str(uuid.uuid4())[:8]}"
        file_path = "no file"
        created_at = int(now.timestamp() * 1000)

        # 5. 处理 Metadata
        meta_dict = {}
        if metadata_str:
            try:
                meta_dict = json.loads(metadata_str)
                if not isinstance(meta_dict, dict):
                    raise ValueError("Metadata must be a JSON object")
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON format for metadata: {str(e)}")

        # 将 answer 整合进 metadata 的 "content" 字段
        meta_dict["content"] = answer

        # 6. 构建插入数据对象
        # 注意：Milvus insert 通常需要列表，且字段需与 Schema 匹配

        data_entry = {
            "id": int(vector_id),
            "file_id": file_id,
            "file_path": file_path,
            "text": query,
            "embedding": query_embedding,
            "metadata": meta_dict,
            "created_at": created_at
        }

        # 7. 检查集合和分区是否存在
        exists = await self.core_client.has_collection(target_collection)
        if not exists:
            raise ValueError(f"Collection {target_collection} does not exist.")

        partition_exists = await self.core_client.has_partition(target_collection, target_partition)
        if not partition_exists:
            await self.core_client.create_partition(target_collection, target_partition)
            print(f"Partition {target_partition} created.")

        # 8. 执行插入
        # 调用 core_client 的 insert 方法，传入 partition_name 参数
        try:
            res = await self.core_client.insert(
                collection_name=target_collection,
                data=[data_entry],
                partition_name=target_partition
            )

            # insert 方法返回结构通常为 {"insert_count": ..., "ids": [...]}
            ids = res.get("ids", [])

            logger.info(f"Successfully inserted QA vector into {target_collection} "
                        f"(partition: {target_partition}), IDs: {ids}")
            return list(ids)

        except Exception as e:
            logger.error(f"Failed to insert data into {target_collection} (partition: {target_partition}): {e}")
            raise e

    async def upsert_qa(
            self,
            query: str,
            answer: str,
            region_num: Optional[str],
            collection_name: Optional[str],
            metadata_str: Optional[str],
            vector_id: str  # 新增参数：指定要更新的向量ID
    ) -> Dict[str, Any]:
        """
        更新或插入 QA 向量数据到 Milvus。
        注意：如果指定的 ID 不存在，则不会执行任何操作。

        Args:
            query: 问题文本
            answer: 回答文本
            region_num: 区域编号
            collection_name: 集合名称
            metadata_str: JSON 格式的元数据字符串
            vector_id: 要更新的向量记录的 ID

        Returns:
            更新结果统计信息
        """
        # 1. 确定集合和分区名称
        target_collection = collection_name if collection_name else settings.MILVUS_DEFAULT_COLLECTION
        target_partition = f"region{region_num}" if region_num else None

        # 2. 检查集合是否存在
        collection_exists = await self.core_client.has_collection(target_collection)
        if not collection_exists:
            raise ValueError(f"Collection {target_collection} does not exist.")

        # 3. 检查 ID 是否存在 (关键步骤)
        # query_by_ids 通常接受一个 ID 列表，所以我们传入 [vector_id]
        existing_entities = await self.core_client.query_by_ids(
            collection_name=target_collection,
            ids=[vector_id],
            partition_name=target_partition
        )

        # 如果查询结果为空，则指定的 ID 不存在，直接返回或抛出异常
        if not existing_entities:
            logger.info(f"ID {vector_id} not found in collection {target_collection}. Upsert operation cancelled.")
            return {"status": "skipped", "reason": "ID not found", "id": vector_id}

        # 4. ID 存在，准备 Upsert 数据 (复用 insert_qa 的数据准备逻辑)
        try:
            # 获取 Embedding
            query_embedding = await self.embedding_api.get_embedding(query)
        except Exception as e:
            logger.error(f"Failed to get embedding for query: {e}")
            raise ValueError(f"Embedding generation failed: {str(e)}")

        # 处理元数据
        meta_dict = {}
        if metadata_str:
            try:
                meta_dict = json.loads(metadata_str)
                if not isinstance(meta_dict, dict):
                    raise ValueError("Metadata must be a JSON object")
            except json.JSONDecodeError as e:
                raise ValueError(f"Invalid JSON format for metadata: {str(e)}")
        meta_dict["content"] = answer  # 将 answer 整合进 metadata

        # 构建数据对象，注意 upsert 需要包含主键 'id'
        data_entry = {
            "id": int(vector_id),  # Upsert 必须指定 ID
            "file_id": f"single_{datetime.now().strftime('%Y%m%d%H%M%S')}_{str(uuid.uuid4())[:8]}",  # 可选：更新 file_id
            "file_path": "no file",
            "text": query,
            "embedding": query_embedding,
            "metadata": meta_dict,
            "created_at": int(datetime.now().timestamp() * 1000)
        }

        # 5. 执行 Upsert
        try:
            # 假设 core_client 的 upsert 方法接口与 insert 类似
            res = await self.core_client.upsert(
                collection_name=target_collection,
                data=[data_entry],
                partition_name=target_partition
            )
            logger.info(
                f"Successfully upserted QA vector into {target_collection} (partition: {target_partition}), ID: {vector_id}")
            return {"status": "success", "upsert_count": res.get("upsert_count", 0), "id": vector_id}
        except Exception as e:
            logger.error(f"Failed to upsert data into {target_collection}: {e}")
            raise e

    async def delete_qa_by_ids(
            self,
            ids: List[str],
            collection_name: Optional[str] = None,
            region_num: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        根据 IDs 删除向量数据

        Args:
            ids: 要删除的向量 ID 列表 (对应 id主键)
            collection_name: 集合名称
            region_num: 区域编号 (用于指定分区，如果 ID 是全局唯一的可忽略，但指定分区可提高性能)

        Returns:
            删除结果统计
        """
        target_collection = collection_name if collection_name else settings.MILVUS_DEFAULT_COLLECTION
        target_partition = f"region{region_num}" if region_num else None

        # 1. 基础校验
        if not ids:
            raise ValueError("IDs list cannot be empty.")

        # 2. 检查集合是否存在
        collection_exists = await self.core_client.has_collection(target_collection)
        if not collection_exists:
            raise ValueError(f"Collection {target_collection} does not exist.")

        # 3. 调用核心层删除
        try:
            result = await self.core_client.delete_by_ids(
                collection_name=target_collection,
                ids=ids,
                partition_name=target_partition
            )
            return result
        except Exception as e:
            logger.error(f"Business layer deletion failed: {e}")
            raise e

    async def get_qa_by_ids(
            self,
            ids: List[str],
            collection_name: Optional[str] = None,
            region_num: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        业务层：根据 IDs 获取 QA 数据
        """
        target_collection = collection_name if collection_name else settings.MILVUS_DEFAULT_COLLECTION
        target_partition = f"region{region_num}" if region_num else None

        # 1. 校验集合是否存在
        collection_exists = await self.core_client.has_collection(target_collection)
        if not collection_exists:
            raise ValueError(f"Collection {target_collection} does not exist.")

        # 2. 执行查询
        try:
            # 注意：这里传入的 ids 应该是字符串列表，与 Milvus 主键类型保持一致
            results = await self.core_client.query_by_ids(
                collection_name=target_collection,
                ids=ids,
                partition_name=target_partition
            )

            # 绕过pymilvus的bug，操
            for result in results:
                try:
                    query = result["text"]
                    query_embedding = await self.embedding_api.get_embedding(query)
                except Exception as e:
                    logger.error(f"Failed to get embedding for search query: {e}")
                    raise ValueError(f"Embedding generation failed: {str(e)}")

                search_results = await self.core_client.search(
                    collection_name=target_collection,
                    data=[query_embedding],
                    filter="",
                    limit=999,
                    output_fields=["metadata"],  # 需要返回的字段
                    search_params={"metric_type": "COSINE", "params": {"nprobe": 10}}  # 假设使用 COSINE，可根据实际调整
                )
                logger.info("search_results")
                logger.info(search_results)

                # 解析结果
                # results[0] 是当前 query 的匹配列表
                raw_hits = search_results[0] if search_results else []

                for hit in raw_hits:
                    if result["id"] == hit["id"]:
                        result["metadata"] = hit.get('metadata', {})

            return results

        except Exception as e:
            logger.error(f"Business layer query by IDs failed: {e}")
            raise e

    async def semantic_search(
            self,
            query: str,
            top_k: int = 10,
            score_threshold: float = 0.0,
            region_nums: Optional[List[str]] = None,
            collection_name: Optional[str] = None
    ) -> SearchResponseData:
        """
        执行语义搜索

        Args:
            query: 搜索查询文本
            top_k: 返回结果数量
            score_threshold: 相似度分数阈值 (Milvus 返回的是 distance，需根据 metric_type 转换或过滤)
            region_nums: 区域编号列表，用于构建分区过滤或元数据过滤
            collection_name: 集合名称

        Returns:
            SearchResponseData: 格式化的搜索结果
        """
        import time
        start_time = time.time()

        # 1. 确定集合名称
        target_collection = collection_name if collection_name else settings.MILVUS_DEFAULT_COLLECTION

        # 2. 获取查询向量
        try:
            query_embedding = await self.embedding_api.get_embedding(query)
        except Exception as e:
            logger.error(f"Failed to get embedding for search query: {e}")
            raise ValueError(f"Embedding generation failed: {str(e)}")

        # 3. 构建过滤表达式 (Filter Expression)
        # 假设分区是按 region_num 命名的 (如 "region1", "region2")
        # 如果指定了 region_nums，我们可以在 partition_names 中指定，或者通过 metadata 过滤
        # 这里假设使用 partition_names 进行物理隔离加速，如果 region_nums 为空则搜索全量
        partition_names = None
        expr = ""

        if region_nums:
            # 构造分区名列表
            partition_names = [f"region{num}" for num in region_nums]

        # 4. 执行搜索
        try:
            # 调用 core_client.search
            # 注意：search 方法通常返回 List[List[dict]]，外层列表对应多个向量查询（这里只有一个），内层是结果列表
            results = await self.core_client.search(
                collection_name=target_collection,
                data=[query_embedding],
                filter=expr if expr else "",
                limit=top_k,
                output_fields=["file_id", "file_path", "text", "metadata", "created_at"],  # 需要返回的字段
                partition_names=partition_names,
                search_params={"metric_type": "COSINE", "params": {"nprobe": 10}}  # 假设使用 COSINE，可根据实际调整
            )

            # 解析结果
            # results[0] 是当前 query 的匹配列表
            raw_hits = results[0] if results else []

            search_results = []
            for hit in raw_hits:
                # hit 结构通常为 {'id': ..., 'distance': ..., 'entity': {...}}
                entity = hit.get('entity', {})
                distance = hit.get('distance', 0.0)
                metadata = hit.get('metadata', {})
                similarity_score = distance

                # 如果使用了其他距离类型 (如 L2)，逻辑需调整。此处按常规 COSINE 处理。
                # 如果阈值过滤在应用层做：
                if similarity_score < score_threshold:
                    continue

                search_results.append(SearchResultItem(
                    id=str(hit['id']),
                    file_id=entity.get('file_id', ''),
                    file_path=entity.get('file_path', ''),
                    text=entity.get('text', ''),
                    content=metadata.get('content', ''),
                    metadata=entity.get('metadata'),
                    similarity_score=round(similarity_score, 4),
                    distance=round(distance, 4),
                    source=f"{target_collection}" + (
                        f"/{partition_names[0]}" if partition_names and len(partition_names) == 1 else "")
                ))

        except Exception as e:
            logger.error(f"Search failed in collection {target_collection}: {e}")
            raise e

        elapsed_time = (time.time() - start_time) * 1000

        return SearchResponseData(
            query=query,
            results=search_results,
            total=len(search_results),
            search_time_ms=round(elapsed_time, 2),
        )
