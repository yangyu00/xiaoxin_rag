"""按 ID 取数的兼容策略：把 pymilvus JSON 字段相关的历史包袱隔离在 core 层。

业务服务只依赖 ``IdQueryBackend`` 协议，不感知 ``MILVUS_QUERY_BACKEND`` 分支。
在目标集合的只读模式验证通过、并确认 query 不再返回 null metadata 之后，
可删除 SearchHydrateBackend 与工厂里的 fallback 分支。
"""

import json
import logging
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from app.config import settings
from app.constants import build_search_params
from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.errors import BadRequestError, UpstreamError

logger = logging.getLogger(__name__)

ID_QUERY_FIELDS = ["id", "file_id", "file_path", "text", "metadata", "created_at"]


@runtime_checkable
class IdQueryBackend(Protocol):
    async def fetch(self, ids: List[str], collection: str,
                    partition: Optional[str]) -> List[Dict[str, Any]]:
        ...


def _json_field(value: Any) -> Any:
    """pymilvus 不同版本可能把 JSON 字段返回成 dict、JSON 字符串或 None。"""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


class DirectQueryBackend:
    """单次 query(filter="id in [...]") 精确取回含 JSON 字段在内的全部字段。

    部分 Milvus 集合的历史数据上，``query`` 会把 JSON 列返回成 ``None``（而
    ``get`` / ``search`` 正常）。为避免静默丢数据，``fallback`` 只对这些缺失行
    重新取数；正常路径仍是一次 query。若日志频繁出现该告警，说明当前环境不该
    切到 direct_query，应回到 search_hydrate 并用只读模式复验。
    """

    def __init__(self, milvus: MilvusGateway, fallback: Optional[IdQueryBackend] = None):
        self.milvus = milvus
        self.fallback = fallback

    async def fetch(self, ids: List[str], collection: str,
                    partition: Optional[str]) -> List[Dict[str, Any]]:
        if not ids:
            return []
        try:
            int_ids = [int(i) for i in ids]
        except (TypeError, ValueError) as e:
            raise UpstreamError(f"Invalid id for query filter: {e}") from e

        expr = f"id in [{', '.join(str(i) for i in int_ids)}]"
        try:
            rows = await self.milvus.query(
                collection_name=collection,
                filter=expr,
                output_fields=ID_QUERY_FIELDS,
                partition_names=[partition] if partition else None,
            )
        except Exception as e:
            logger.error("Failed to query from %s: %s", collection, e)
            raise UpstreamError(f"Query operation failed: {e}") from e
        await self._repair_missing_metadata(rows, collection, partition)
        return rows

    async def _repair_missing_metadata(self, rows: List[Dict[str, Any]], collection: str,
                                       partition: Optional[str]) -> None:
        missing = [r for r in rows if not _json_field(r.get("metadata"))]
        if not missing:
            return
        logger.warning(
            "query returned null metadata for %s/%s rows in '%s'; "
            "direct_query may be unsupported on this collection's existing data",
            len(missing), len(rows), collection,
        )
        if self.fallback is None:
            return
        missing_ids = [str(r["id"]) for r in missing if "id" in r]
        if not missing_ids:
            return
        try:
            hydrated = await self.fallback.fetch(
                ids=missing_ids, collection=collection, partition=partition
            )
        except Exception as e:
            logger.error("Fallback hydration failed for '%s': %s", collection, e)
            return
        by_id = {str(r["id"]): r.get("metadata") for r in hydrated if "id" in r}
        for row in missing:
            metadata = by_id.get(str(row.get("id")))
            if metadata:
                row["metadata"] = metadata


class SearchHydrateBackend:
    """get 返回不了完整 JSON 字段时的兼容方案：get + 按需 search 回填 metadata。

    大部分 Milvus / pymilvus 组合上 ``get`` 能直接读回 JSON 列，此时本后端退化为
    一次 get，零次 Embedding 调用、零次 search。只有 ``metadata`` 为空的行才按
    ``text`` 分组做 embedding + search 回填；候选上限由
    ``MILVUS_HYDRATE_SEARCH_LIMIT`` 控制，超出上限的记录可能漏回填。
    """

    def __init__(self, milvus: MilvusGateway, embedding: EmbeddingClient):
        self.milvus = milvus
        self.embedding = embedding

    async def fetch(self, ids: List[str], collection: str,
                    partition: Optional[str]) -> List[Dict[str, Any]]:
        if not ids:
            return []
        try:
            results = await self.milvus.get(
                collection_name=collection,
                ids=ids,
                output_fields=ID_QUERY_FIELDS,
                partition_name=partition,
            )
        except Exception as e:
            logger.error("Failed to query from %s: %s", collection, e)
            raise UpstreamError(f"Query operation failed: {e}") from e
        await self._hydrate_metadata(results, collection)
        return results

    @staticmethod
    def _hit_metadata(hit: Dict[str, Any]) -> Dict[str, Any]:
        # pymilvus 不同版本把输出字段放在 hit 顶层或 entity 子字典里
        entity = hit.get("entity") or {}
        return _json_field(hit.get("metadata")) or _json_field(entity.get("metadata")) or {}

    async def _hydrate_metadata(self, results: List[Dict[str, Any]], collection: str) -> None:
        # get 已返回完整 JSON 的行无需任何外部调用；只对缺失行兜底
        pending = [r for r in results if not _json_field(r.get("metadata"))]
        if not pending:
            return
        by_text: Dict[str, List[Dict[str, Any]]] = {}
        for result in pending:
            text = result.get("text")
            if text:
                by_text.setdefault(text, []).append(result)
        if not by_text:
            return
        logger.info(
            "get returned null metadata for %s/%s rows in '%s'; "
            "hydrating %s distinct texts via search",
            len(pending), len(results), collection, len(by_text),
        )
        # ef 必须 >= limit，否则候选池不足会让目标 id 漏出命中列表、metadata 回填为空
        limit = settings.MILVUS_HYDRATE_SEARCH_LIMIT

        for text, group in by_text.items():
            try:
                embedding = await self.embedding.get_embedding(text)
            except Exception as e:
                logger.error("Failed to get embedding for search query: %s", e)
                raise BadRequestError(f"Embedding generation failed: {e}") from e
            hits = await self.milvus.search(
                collection_name=collection,
                data=[embedding],
                filter="",
                limit=limit,
                output_fields=["metadata"],
                search_params=build_search_params(limit),
            )
            metadata_by_id = {
                str(hit["id"]): self._hit_metadata(hit)
                for hit in (hits[0] if hits else [])
            }
            for result in group:
                hit_metadata = metadata_by_id.get(str(result["id"]))
                if hit_metadata:
                    result["metadata"] = hit_metadata


def build_id_query_backend(milvus: MilvusGateway, embedding: EmbeddingClient,
                           backend: str) -> IdQueryBackend:
    """唯一的后端选择点；业务层不再出现配置分支。"""
    if backend == "direct_query":
        # 兜底只在 query 返回 null metadata 时触发，常规路径仍是一次 query
        return DirectQueryBackend(milvus, fallback=SearchHydrateBackend(milvus, embedding))
    if backend == "search_hydrate":
        return SearchHydrateBackend(milvus, embedding)
    raise ValueError(f"Unknown MILVUS_QUERY_BACKEND: {backend}")
