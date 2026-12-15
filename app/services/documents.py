"""文档业务服务：MinIO 文件检索、文件与向量联动删除、Excel 导入流水线。

"""

import asyncio
import logging
import traceback
from typing import Any, Dict, List, Optional

from app.config import settings
from app.constants import EXCEL_CONTENT_TYPE
from app.core.embeddings import EmbeddingClient
from app.core.milvus_client import MilvusGateway
from app.core.minio_client import AsyncMinioClient
from app.errors import BadRequestError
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

        try:
            objects = await self.minio.list_files(
                prefix=f"{self._root_prefix()}/",
                bucket_name=effective_bucket,
                recursive=True,
            )
        except Exception as e:
            logger.error(f"Failed to search files in MinIO with query '{filename_query}': {e}")
            raise

        matched = []
        for obj in objects:
            filename = obj.name.split("/")[-1]
            if filename_query.lower() not in filename.lower():
                continue

            file_id = "unknown"
            root = self._root_prefix()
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
            logger.warning(f"[{file_id}] No objects found in MinIO with prefix {prefix}.")
            return True

        deleted = await self.minio.delete_files(
            filenames=[obj.name for obj in objects], bucket_name=effective_bucket
        )
        logger.info(f"[{file_id}] Successfully deleted {deleted}/{len(objects)} objects from MinIO.")
        return deleted == len(objects)

    async def _delete_milvus_vectors(self, file_id: str, target_collection: str) -> bool:
        if not await self.milvus.has_collection(target_collection):
            logger.warning(f"Collection {target_collection} does not exist, skipping Milvus deletion.")
            return True

        res = await self.milvus.delete(
            collection_name=target_collection, filter=f'file_id == "{file_id}"'
        )
        delete_count = res.get("delete_count", 0)
        if delete_count > 0:
            logger.info(f"[{file_id}] Deleted {delete_count} vectors from Milvus collection {target_collection}.")
        else:
            logger.warning(f"[{file_id}] No vectors found to delete in Milvus collection {target_collection}.")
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
                logger.error(f"[{file_id}] Critical error during deletion process ({key}): {outcome}")
                result[key] = False
            else:
                result[key] = outcome
        return result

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
        """归档原始文件 → 解析知识表 → 批量向量化 → 写入 Milvus。失败时回滚已归档文件。"""
        minio_path = ""
        rows_processed = 0
        vectors_created = 0
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        collection = collection_name or settings.MILVUS_DEFAULT_COLLECTION
        if not collection_name:
            logger.info(f"[{file_id}] Collection name not specified, using default: {collection}")

        try:
            # 1. 归档原始文件
            minio_path = self.object_path(file_id, filename)
            logger.info(f"[{file_id}] Uploading raw file to MinIO: {filename}")
            await self.minio.upload_file(
                file_data=file_content,
                filename=minio_path,
                bucket_name=effective_bucket,
                content_type=EXCEL_CONTENT_TYPE,
            )
            logger.info(f"[{file_id}] File successfully stored at: {minio_path}")

            # 2. 解析知识表
            logger.info(f"[{file_id}] Parsing Excel content...")
            try:
                sheet = await asyncio.to_thread(parse_knowledge_sheet, file_content)
            except Exception as parse_err:
                raise ValueError(f"Failed to parse Excel file: {parse_err}")
            rows_processed = len(sheet.rows)
            logger.info(f"[{file_id}] Parsed {rows_processed} valid rows from Excel.")

            if rows_processed == 0:
                return {
                    "success": True,
                    "file_id": file_id,
                    "filename": filename,
                    "minio_path": minio_path,
                    "rows_processed": 0,
                    "vectors_created": 0,
                    "message": "File uploaded but no valid data rows found to process.",
                }

            # 3. 批量向量化
            logger.info(f"[{file_id}] Generating embeddings for {rows_processed} rows...")
            vectors = await self.embedding.get_embeddings_batch([row.text for row in sheet.rows])
            if len(vectors) != rows_processed:
                raise Exception(f"[{file_id}] Mismatch between rows and vectors.")

            # 4. 写入 Milvus
            logger.info(f"[{file_id}] Inserting {len(vectors)} vectors into Milvus...")
            if not await self.milvus.has_collection(collection):
                raise ValueError(f"Collection {collection} does not exist.")

            partition = partition_name or (f"region{region_num}" if region_num else None)
            if partition and not await self.milvus.has_partition(collection, partition):
                await self.milvus.create_partition(collection, partition)
                logger.info(f"[{file_id}] Partition {partition} created in {collection}.")

            created_at = current_timestamp_ms()
            base_metadata = {
                "description": description or "",
                "tags": tags or [],
                "source_type": "excel",
                "excel_columns": sheet.columns,
            }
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
                for row, vector in zip(sheet.rows, vectors)
            ]

            res = await self.milvus.insert(
                collection_name=collection, data=entries, partition_name=partition
            )
            ids = res.get("ids", [])
            vectors_created = len(ids)
            logger.info(f"[{file_id}] Successfully inserted {vectors_created} vectors into {collection} "
                        f"(partition: {partition}), IDs: {ids[:5]}...")

            return {
                "success": True,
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
            error_msg = f"[{file_id}] Critical failure during processing: {e}\n{traceback.format_exc()}"
            logger.error(error_msg)
            if minio_path:
                try:
                    await self.minio.delete_file(minio_path, effective_bucket)
                    logger.warning(f"[{file_id}] Cleaned up partial MinIO file: {minio_path}")
                except Exception as cleanup_err:
                    logger.error(f"[{file_id}] Failed to cleanup MinIO file: {cleanup_err}")
            return {
                "success": False,
                "file_id": file_id,
                "filename": filename,
                "rows_processed": rows_processed,
                "vectors_created": vectors_created,
                "error": str(e),
                "message": error_msg,
            }
