"""文档业务服务：MinIO 文件检索、文件与向量联动删除、Excel 导入流水线。"""

import asyncio
import logging
from itertools import chain
from typing import Any, Dict, List, Optional

from app.config import settings
from app.constants import EXCEL_CONTENT_TYPE
from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.core.minio_client import AsyncMinioClient
from app.errors import BadRequestError
from app.utils.chunks import iter_chunks
from app.utils.excel import parse_knowledge_sheet
from app.utils.ids import current_timestamp_ms, generate_vector_id

logger = logging.getLogger(__name__)


class DocumentService:
    def __init__(self, minio: AsyncMinioClient, milvus: MilvusGateway, embedding: EmbeddingClient):
        self.minio = minio
        self.milvus = milvus
        self.embedding = embedding

    @staticmethod
    def _root_prefix() -> str:
        return settings.MINIO_FILE_PREFIX.rstrip("/")

    @classmethod
    def object_path(cls, file_id: str, filename: str) -> str:
        return f"{cls._root_prefix()}/{file_id}/{filename}"

    @classmethod
    def file_prefix(cls, file_id: str) -> str:
        return f"{cls._root_prefix()}/{file_id}"

    async def search_files_in_minio(self, filename_query: str,
                                    bucket_name: Optional[str] = None) -> List[Dict[str, Any]]:
        """在业务前缀下列出对象，再按文件名做包含匹配。"""
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        if not effective_bucket:
            raise BadRequestError("Bucket name must be provided either explicitly or via settings.")
        if not filename_query:
            return []

        objects = await self.minio.list_files(
            prefix=f"{self._root_prefix()}/",
            bucket_name=effective_bucket,
            recursive=True,
        )

        needle = filename_query.lower()
        root = self._root_prefix()
        matched = []
        for obj in objects:
            filename = obj.name.split("/")[-1]
            if needle not in filename.lower():
                continue
            file_id = "unknown"
            if obj.name.startswith(root + "/"):
                parts = obj.name[len(root) + 1:].split("/")
                if parts:
                    file_id = parts[0]
            matched.append({
                "file_id": file_id,
                "filename": filename,
                "object_name": obj.name,
                "size": obj.size,
                "last_modified": obj.last_modified,
                "etag": obj.etag,
            })
        return matched

    async def _delete_minio_objects(self, file_id: str, effective_bucket: str) -> bool:
        prefix = self.file_prefix(file_id)
        objects = await self.minio.list_files(
            prefix=prefix, bucket_name=effective_bucket, recursive=True
        )
        if not objects:
            logger.warning("[%s] No objects found in MinIO with prefix %s.", file_id, prefix)
            return True

        deleted = await self.minio.delete_files(
            filenames=[obj.name for obj in objects], bucket_name=effective_bucket
        )
        logger.info("[%s] Successfully deleted %s/%s objects from MinIO.", file_id, deleted, len(objects))
        return deleted == len(objects)

    async def _delete_milvus_vectors(self, file_id: str, target_collection: str) -> bool:
        if not await self.milvus.has_collection(target_collection):
            logger.warning("Collection %s does not exist, skipping Milvus deletion.", target_collection)
            return True

        res = await self.milvus.delete(
            collection_name=target_collection, filter=f'file_id == "{file_id}"'
        )
        delete_count = res.get("delete_count", 0)
        if delete_count > 0:
            logger.info("[%s] Deleted %s vectors from Milvus collection %s.",
                        file_id, delete_count, target_collection)
        else:
            logger.warning("[%s] No vectors found to delete in Milvus collection %s.",
                           file_id, target_collection)
        return True

    async def delete_file_and_vectors(self, file_id: str, bucket_name: Optional[str] = None,
                                      collection_name: Optional[str] = None) -> Dict[str, bool]:
        """按 file_id 清理 MinIO 前缀下对象与 Milvus 中匹配向量；两侧互不依赖，并行执行。"""
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        target_collection = collection_name or settings.MILVUS_DEFAULT_COLLECTION
        if not effective_bucket:
            raise BadRequestError("Bucket name must be provided either explicitly or via settings.")

        outcomes = await asyncio.gather(
            self._delete_minio_objects(file_id, effective_bucket),
            self._delete_milvus_vectors(file_id, target_collection),
            return_exceptions=True,
        )
        result: Dict[str, bool] = {}
        for key, outcome in zip(("minio_deleted", "milvus_deleted"), outcomes):
            if isinstance(outcome, Exception):
                logger.error("[%s] Critical error during deletion process (%s): %s", file_id, key, outcome)
                result[key] = False
            else:
                result[key] = outcome
        return result

    async def _prepare_destination(self, collection: str, partition_name: Optional[str],
                                   region_num: Optional[str]) -> Optional[str]:
        """只在流水线开始前做一次集合/分区检查与创建。"""
        if not await self.milvus.has_collection(collection):
            raise ValueError(f"Collection {collection} does not exist.")
        partition = partition_name or (f"region{region_num}" if region_num else None)
        if partition and not await self.milvus.has_partition(collection, partition):
            await self.milvus.create_partition(collection, partition)
            logger.info("Partition %s created in %s.", partition, collection)
        return partition

    async def _rollback(self, file_id: str, minio_path: str, effective_bucket: str,
                        collection: str, vectors_created: int) -> None:
        """失败时清理已归档文件与已写入的分块向量，避免留下半成品数据。"""
        if minio_path:
            try:
                await self.minio.delete_file(minio_path, effective_bucket)
                logger.warning("[%s] Cleaned up partial MinIO file: %s", file_id, minio_path)
            except Exception as cleanup_err:
                logger.error("[%s] Failed to cleanup MinIO file: %s", file_id, cleanup_err)
        if vectors_created:
            try:
                await self._delete_milvus_vectors(file_id, collection)
                logger.warning("[%s] Cleaned up %s inserted vectors.", file_id, vectors_created)
            except Exception as cleanup_err:
                logger.error("[%s] Failed to cleanup inserted vectors: %s", file_id, cleanup_err)

    async def upload_and_process_excel(
            self,
            file_id: str,
            file_content: bytes,
            filename: str,
            bucket_name: Optional[str] = None,
            region_num: Optional[str] = None,
            collection_name: Optional[str] = None,
            partition_name: Optional[str] = None,
            description: Optional[str] = None,
            tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """归档原始文件 → 惰性解析知识表 → 分块向量化/入库 → 返回结果。

        失败时回滚已归档文件与已写入向量，并抛出异常；不再用 ``success`` 字段表达错误。
        """
        minio_path = ""
        rows_processed = 0
        vectors_created = 0
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        collection = collection_name or settings.MILVUS_DEFAULT_COLLECTION
        if not collection_name:
            logger.info("[%s] Collection name not specified, using default: %s", file_id, collection)

        try:
            # 1. 归档原始文件
            minio_path = self.object_path(file_id, filename)
            logger.info("[%s] Uploading raw file to MinIO: %s", file_id, filename)
            await self.minio.upload_file(
                file_data=file_content,
                filename=minio_path,
                bucket_name=effective_bucket,
                content_type=EXCEL_CONTENT_TYPE,
            )
            logger.info("[%s] File successfully stored at: %s", file_id, minio_path)

            # 2. 解析知识表（rows 为惰性生成器，消费方分块读取）
            logger.info("[%s] Parsing Excel content...", file_id)
            try:
                sheet = await asyncio.to_thread(parse_knowledge_sheet, file_content)
            except Exception as parse_err:
                raise ValueError(f"Failed to parse Excel file: {parse_err}") from parse_err

            chunks = iter_chunks(sheet.rows, settings.EMBEDDING_INSERT_CHUNK_SIZE)
            first_chunk = next(chunks, None)
            if first_chunk is None:
                return {
                    "file_id": file_id,
                    "filename": filename,
                    "minio_path": minio_path,
                    "rows_processed": 0,
                    "vectors_created": 0,
                    "message": "File uploaded but no valid data rows found to process.",
                }

            # 3. 目标检查只做一次
            partition = await self._prepare_destination(collection, partition_name, region_num)
            created_at = current_timestamp_ms()
            base_metadata = {
                "description": description or "",
                "tags": tags or [],
                "source_type": "excel",
                "excel_columns": sheet.columns,
            }

            # 4. 分块流水线：一块算完即入库，峰值内存与在途请求都有上界
            for chunk in chain([first_chunk], chunks):
                vectors = await self.embedding.get_embeddings_batch([row.text for row in chunk])
                if len(vectors) != len(chunk):
                    raise ValueError(f"[{file_id}] Mismatch between rows and vectors.")
                entries = [
                    {
                        "id": int(generate_vector_id()),
                        "file_id": file_id,
                        "file_path": minio_path,
                        "text": row.text,
                        "embedding": vector,
                        "metadata": {**base_metadata, **row.metadata},
                        "created_at": created_at,
                    }
                    for row, vector in zip(chunk, vectors)
                ]
                res = await self.milvus.insert(
                    collection_name=collection, data=entries, partition_name=partition
                )
                ids = res.get("ids", [])
                vectors_created += len(ids)
                rows_processed += len(chunk)
                logger.info("[%s] Inserted %s vectors into %s (partition: %s), total rows: %s",
                            file_id, len(ids), collection, partition, rows_processed)

            return {
                "file_id": file_id,
                "filename": filename,
                "minio_path": minio_path,
                "rows_processed": rows_processed,
                "vectors_created": vectors_created,
                "collection": collection,
                "partition": partition,
                "message": "Excel file processed, embedded, and stored successfully.",
            }

        except Exception as e:
            logger.exception("[%s] Critical failure during processing: %s", file_id, e)
            await self._rollback(file_id, minio_path, effective_bucket, collection, vectors_created)
            raise
