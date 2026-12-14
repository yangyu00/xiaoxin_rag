"""QA 向量维护与语义检索的业务服务。"""

import json
import logging
import time
from typing import Any, Dict, List, Optional

from app.config import settings
from app.constants import QA_FILE_PATH, build_search_params
from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.errors import BadRequestError
from app.schemas.vectors import SearchResponseData, SearchResultItem
from app.utils.ids import current_timestamp_ms, generate_single_file_id, generate_vector_id

logger = logging.getLogger(__name__)


class VectorService:
    def __init__(self, milvus: MilvusGateway, embedding: EmbeddingClient):
        self.milvus = milvus
        self.embedding = embedding

    @staticmethod
    def _collection(collection_name: Optional[str]) -> str:
        return collection_name or settings.MILVUS_DEFAULT_COLLECTION

    @staticmethod
    def _partition(region_num: Optional[str]) -> Optional[str]:
        return f"region{region_num}" if region_num else None

    @staticmethod
    def _parse_metadata(metadata_str: Optional[str]) -> Dict[str, Any]:
        if not metadata_str:
            return {}
        try:
            parsed = json.loads(metadata_str)
        except json.JSONDecodeError as e:
            raise BadRequestError(f"Invalid JSON format for metadata: {e}")
        if not isinstance(parsed, dict):
            raise BadRequestError("Metadata must be a JSON object")
        return parsed

    async def _embed(self, query: str) -> List[float]:
        try:
            return await self.embedding.get_embedding(query)
        except Exception as e:
            logger.error(f"Failed to get embedding for query: {e}")
            raise BadRequestError(f"Embedding generation failed: {e}")

    async def _require_collection(self, collection_name: str) -> None:
        if not await self.milvus.has_collection(collection_name):
            raise BadRequestError(f"Collection {collection_name} does not exist.")

    async def _ensure_partition(self, collection_name: str, partition_name: str) -> None:
        if not await self.milvus.has_partition(collection_name, partition_name):
            await self.milvus.create_partition(collection_name, partition_name)
            logger.info(f"Partition {partition_name} created.")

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
        try:
            res = await self.milvus.insert(
                collection_name=collection, data=[entry], partition_name=partition
            )
            ids = list(res.get("ids", []))
            logger.info(f"Successfully inserted QA vector into {collection} (partition: {partition}), IDs: {ids}")
            return ids
        except Exception as e:
            logger.error(f"Failed to insert data into {collection} (partition: {partition}): {e}")
            raise

    async def upsert_qa(self, query: str, answer: str, region_num: Optional[str],
                        collection_name: Optional[str], metadata_str: Optional[str],
                        vector_id: str) -> Dict[str, Any]:
        """指定 ID 存在时更新；不存在则跳过（保持原有语义）。"""
        collection = self._collection(collection_name)
        partition = self._partition(region_num)
        await self._require_collection(collection)

        existing = await self.milvus.query_by_ids(
            collection_name=collection, ids=[vector_id], partition_name=partition
        )
        if not existing:
            logger.info(f"ID {vector_id} not found in collection {collection}. Upsert operation cancelled.")
            return {"status": "skipped", "reason": "ID not found", "id": vector_id}

        entry = self._entry(
            vector_id=vector_id,
            query=query,
            answer=answer,
            metadata_str=metadata_str,
            embedding=await self._embed(query),
            file_id=generate_single_file_id(),
        )
        try:
            res = await self.milvus.upsert(
                collection_name=collection, data=[entry], partition_name=partition
            )
            logger.info(f"Successfully upserted QA vector into {collection} (partition: {partition}), ID: {vector_id}")
            return {"status": "success", "upsert_count": res.get("upsert_count", 0), "id": vector_id}
        except Exception as e:
            logger.error(f"Failed to upsert data into {collection}: {e}")
            raise

    async def delete_qa_by_ids(self, ids: List[str], collection_name: Optional[str] = None,
                               region_num: Optional[str] = None) -> Dict[str, Any]:
        if not ids:
            raise BadRequestError("IDs list cannot be empty.")
        collection = self._collection(collection_name)
        await self._require_collection(collection)
        try:
            return await self.milvus.delete_by_ids(
                collection_name=collection,
                ids=ids,
                partition_name=self._partition(region_num),
            )
        except Exception as e:
            logger.error(f"Business layer deletion failed: {e}")
            raise

    async def get_qa_by_ids(self, ids: List[str], collection_name: Optional[str] = None,
                            region_num: Optional[str] = None) -> List[Dict[str, Any]]:
        collection = self._collection(collection_name)
        partition = self._partition(region_num)
        await self._require_collection(collection)
        try:
            if settings.MILVUS_QUERY_BACKEND == "direct_query":
                # 单次精确查询：无需 embedding、无 search、无 999 候选上限。
                # 切换前需经 tools/verify_query_backend.py 真机确认 JSON 字段完整。
                return await self.milvus.query_by_filter(
                    collection_name=collection, ids=ids, partition_name=partition
                )
            results = await self.milvus.query_by_ids(
                collection_name=collection, ids=ids, partition_name=partition
            )
            # pymilvus 的 get 不返回 JSON 字段完整内容，沿用原有的 search 回填 metadata 方案
            await self._hydrate_metadata(results, collection)
            return results
        except Exception as e:
            logger.error(f"Business layer query by IDs failed: {e}")
            raise

    async def _hydrate_metadata(self, results: List[Dict[str, Any]], collection: str) -> None:
        # pymilvus 的 get 不返回完整 JSON 字段，仍需一次 search 回填；
        # ef 必须 >= limit(999)，否则候选池不足会让目标 id 漏出命中列表、metadata 回填为空。
        hits_cache: Dict[str, List[Dict[str, Any]]] = {}
        for result in results:
            text = result["text"]
            if text not in hits_cache:
                try:
                    embedding = await self.embedding.get_embedding(text)
                except Exception as e:
                    logger.error(f"Failed to get embedding for search query: {e}")
                    raise BadRequestError(f"Embedding generation failed: {e}")

                hits = await self.milvus.search(
                    collection_name=collection,
                    data=[embedding],
                    filter="",
                    limit=999,
                    output_fields=["metadata"],
                    search_params=build_search_params(999),
                )
                hits_cache[text] = hits[0] if hits else []

            for hit in hits_cache[text]:
                if result["id"] == hit["id"]:
                    result["metadata"] = hit.get("metadata", {})

    async def semantic_search(self, query: str, top_k: int = 10, score_threshold: float = 0.0,
                              region_nums: Optional[List[str]] = None,
                              collection_name: Optional[str] = None) -> SearchResponseData:
        start_time = time.time()
        collection = self._collection(collection_name)
        embedding = await self._embed(query)
        partition_names = [f"region{num}" for num in region_nums] if region_nums else None

        try:
            results = await self.milvus.search(
                collection_name=collection,
                data=[embedding],
                filter="",
                limit=top_k,
                output_fields=["file_id", "file_path", "text", "metadata", "created_at"],
                partition_names=partition_names,
                search_params=build_search_params(top_k),
            )
        except Exception as e:
            logger.error(f"Search failed in collection {collection}: {e}")
            raise

        search_results = []
        for hit in results[0] if results else []:
            entity = hit.get("entity", {})
            # COSINE 索引返回的 distance 实际是余弦相似度：[-1, 1] 且越大越相似，
            # 因此 score_threshold 是相似度下限（过滤方向与原实现一致）。
            similarity = hit.get("distance", 0.0)
            metadata = hit.get("metadata", {})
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
                metadata=entity.get("metadata"),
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
            search_time_ms=round((time.time() - start_time) * 1000, 2),
        )
