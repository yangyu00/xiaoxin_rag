"""QA 向量维护与语义检索的业务服务。"""

import json
import logging
import time
from typing import Any, Dict, List, Optional

from app.config import settings
from app.constants import QA_FILE_PATH, build_search_params
from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.core.query_backends import IdQueryBackend
from app.errors import BadRequestError
from app.schemas.vectors import SearchResponseData, SearchResultItem
from app.utils.ids import current_timestamp_ms, generate_single_file_id, generate_vector_id

logger = logging.getLogger(__name__)


class VectorService:
    def __init__(self, milvus: MilvusGateway, embedding: EmbeddingClient,
                 id_query_backend: IdQueryBackend):
        self.milvus = milvus
        self.embedding = embedding
        self.id_query_backend = id_query_backend

    @staticmethod
    def _collection(collection_name: Optional[str]) -> str:
        return collection_name or settings.MILVUS_DEFAULT_COLLECTION

    @staticmethod
    def _partition(region_num: Optional[str]) -> Optional[str]:
        return f"region{region_num}" if region_num else None

    @staticmethod
    def _parse_metadata(metadata_str: Optional[str]) -> Dict[str, Any]:
        # 请求模型 MetadataJson 已保证是合法 JSON 对象，这里只做反序列化
        return json.loads(metadata_str) if metadata_str else {}

    async def _embed(self, query: str) -> List[float]:
        try:
            return await self.embedding.get_embedding(query)
        except Exception as e:
            logger.error("Failed to get embedding for query: %s", e)
            raise BadRequestError(f"Embedding generation failed: {e}") from e

    async def _require_collection(self, collection_name: str) -> None:
        if not await self.milvus.has_collection(collection_name):
            raise BadRequestError(f"Collection {collection_name} does not exist.")

    async def _ensure_partition(self, collection_name: str, partition_name: str) -> None:
        if not await self.milvus.has_partition(collection_name, partition_name):
            await self.milvus.create_partition(collection_name, partition_name)
            logger.info("Partition %s created.", partition_name)

    @staticmethod
    def _entry(vector_id: str, query: str, answer: str, metadata_str: Optional[str],
               embedding: List[float], file_id: str) -> Dict[str, Any]:
        metadata = VectorService._parse_metadata(metadata_str)
        metadata["content"] = answer
        return {
            "id": int(vector_id),
            "file_id": file_id,
            "file_path": QA_FILE_PATH,
            "text": query,
            "embedding": embedding,
            "metadata": metadata,
            "created_at": current_timestamp_ms(),
        }

    async def insert_qa(self, query: str, answer: str, id: Optional[str],
                        region_num: Optional[str], collection_name: Optional[str],
                        metadata_str: Optional[str]) -> List[int]:
        collection = self._collection(collection_name)
        partition = self._partition(region_num)
        embedding = await self._embed(query)
        entry = self._entry(
            vector_id=id or generate_vector_id(),
            query=query,
            answer=answer,
            metadata_str=metadata_str,
            embedding=embedding,
            file_id=generate_single_file_id(),
        )

        await self._require_collection(collection)
        if partition:
            await self._ensure_partition(collection, partition)
        res = await self.milvus.insert(
            collection_name=collection, data=[entry], partition_name=partition
        )
        ids = list(res.get("ids", []))
        logger.info("Successfully inserted QA vector into %s (partition: %s), IDs: %s",
                    collection, partition, ids)
        return ids

    async def upsert_qa(self, query: str, answer: str, region_num: Optional[str],
                        collection_name: Optional[str], metadata_str: Optional[str],
                        vector_id: str) -> Dict[str, Any]:
        """指定 ID 存在时更新；不存在则跳过。"""
        collection = self._collection(collection_name)
        partition = self._partition(region_num)
        await self._require_collection(collection)

        existing = await self.milvus.get(
            collection_name=collection, ids=[vector_id],
            output_fields=["id"], partition_name=partition,
        )
        if not existing:
            logger.info("ID %s not found in collection %s. Upsert operation cancelled.",
                        vector_id, collection)
            return {"status": "skipped", "reason": "ID not found", "id": vector_id}

        entry = self._entry(
            vector_id=vector_id,
            query=query,
            answer=answer,
            metadata_str=metadata_str,
            embedding=await self._embed(query),
            file_id=generate_single_file_id(),
        )
        res = await self.milvus.upsert(
            collection_name=collection, data=[entry], partition_name=partition
        )
        logger.info("Successfully upserted QA vector into %s (partition: %s), ID: %s",
                    collection, partition, vector_id)
        return {"status": "success", "upsert_count": res.get("upsert_count", 0), "id": vector_id}

    async def delete_qa_by_ids(self, ids: List[str], collection_name: Optional[str] = None,
                               region_num: Optional[str] = None) -> Dict[str, Any]:
        if not ids:
            raise BadRequestError("IDs list cannot be empty.")
        collection = self._collection(collection_name)
        await self._require_collection(collection)
        return await self.milvus.delete_by_ids(
            collection_name=collection,
            ids=ids,
            partition_name=self._partition(region_num),
        )

    async def get_qa_by_ids(self, ids: List[str], collection_name: Optional[str] = None,
                            region_num: Optional[str] = None) -> List[Dict[str, Any]]:
        collection = self._collection(collection_name)
        await self._require_collection(collection)
        return await self.id_query_backend.fetch(
            ids=ids, collection=collection, partition=self._partition(region_num)
        )

    async def semantic_search(self, query: str, top_k: int = 10, score_threshold: float = 0.0,
                              region_nums: Optional[List[str]] = None,
                              collection_name: Optional[str] = None) -> SearchResponseData:
        start_time = time.perf_counter()
        collection = self._collection(collection_name)
        embedding = await self._embed(query)
        partition_names = [f"region{num}" for num in region_nums] if region_nums else None

        results = await self.milvus.search(
            collection_name=collection,
            data=[embedding],
            filter="",
            limit=top_k,
            output_fields=["file_id", "file_path", "text", "metadata", "created_at"],
            partition_names=partition_names,
            search_params=build_search_params(top_k),
        )

        search_results = []
        for hit in results[0] if results else []:
            entity = hit.get("entity") or {}
            # COSINE 索引返回的 distance 实际是余弦相似度：[-1, 1] 且越大越相似，
            # 因此 score_threshold 是相似度下限。
            similarity = hit.get("distance", 0.0)
            # 输出字段在 pymilvus 不同版本可能位于 hit 顶层或 entity 子字典，统一以一处为准
            metadata = entity.get("metadata") or hit.get("metadata") or {}
            if similarity < score_threshold:
                continue
            # 先定精度再互补换算，保证展示上 similarity_score + distance 严格等于 1
            score = round(similarity, 4)
            search_results.append(SearchResultItem(
                id=str(hit["id"]),
                file_id=entity.get("file_id", ""),
                file_path=entity.get("file_path", ""),
                text=entity.get("text", ""),
                content=metadata.get("content", ""),
                metadata=metadata,
                similarity_score=score,
                # 余弦距离：1 - 余弦相似度，[0, 2] 且越小越近
                distance=round(1.0 - score, 4),
                source=f"{collection}" + (
                    f"/{partition_names[0]}" if partition_names and len(partition_names) == 1 else ""
                ),
            ))

        return SearchResponseData(
            query=query,
            results=search_results,
            total=len(search_results),
            search_time_ms=round((time.perf_counter() - start_time) * 1000, 2),
        )
