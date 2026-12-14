import logging
from typing import List, Dict, Any, Optional
from app.core.minio_client import AsyncMinioClient
from app.core.milvus_client import MyAsyncMilvusClient
from app.config import settings

logger = logging.getLogger(__name__)


class BaseDocumentService:
    """
    基础文档服务类：
    提供通用的 MinIO 文件检索和删除、Milvus 向量删除等基础能力。
    """

    def __init__(self):
        self.minio_client = AsyncMinioClient()
        self.milvus_client = MyAsyncMilvusClient()

    async def search_files_in_minio(
            self,
            filename_query: str,
            bucket_name: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        根据文件名关键词模糊匹配 MinIO 中的文件。
        逻辑：
        1. 确定搜索根前缀 (通常为 MINIO_FILE_PREFIX)。
        2. 列出该前缀下所有文件。
        3. 在内存中过滤：检查 file_name 是否包含 filename_query。
        """
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME

        if not effective_bucket:
            raise ValueError("Bucket name must be provided either explicitly or via settings.")

        if not filename_query:
            # 如果查询为空，根据业务需求决定是返回空列表还是所有文件。
            # 这里假设空查询不返回任何结果，避免列出全量文件导致性能问题。
            return []

        matched_files = []

        # 我们搜索的根路径是配置中的前缀，例如 "uploaded_file"
        # 这样能确保只搜索用户上传的文件，而不搜索系统其他文件
        search_prefix = f"{settings.MINIO_FILE_PREFIX.rstrip('/')}/"

        try:
            # 1. 获取该前缀下的所有文件对象
            # 注意：如果文件数量极大（数万+），这种全量列出再过滤的方式会有性能瓶颈。
            # 优化方案：如果 filename_query 较短，可尝试用 filename_query 做 prefix 初步筛选，
            # 但无法覆盖 "中间匹配" 的情况。此处按需求实现全量过滤。
            file_objects = await self.minio_client.list_files(
                prefix=search_prefix,
                bucket_name=effective_bucket,
                recursive=True
            )

            for obj in file_objects:
                object_name = obj.name

                # 提取文件名 (最后一部分)
                filename = object_name.split("/")[-1]

                # 核心逻辑：模糊匹配文件名
                if filename_query.lower() not in filename.lower():
                    continue

                # 提取 file_id (基于路径结构: {MINIO_FILE_PREFIX}/{file_id}/{file_name})
                file_id = "unknown"
                prefix_part = settings.MINIO_FILE_PREFIX.rstrip('/')

                if object_name.startswith(prefix_part + "/"):
                    remaining_path = object_name[len(prefix_part) + 1:]
                    sub_parts = remaining_path.split("/")
                    if len(sub_parts) >= 1:
                        file_id = sub_parts[0]

                matched_files.append({
                    "file_id": file_id,
                    "filename": filename,
                    "object_name": object_name,
                    "size": obj.size,
                    "last_modified": obj.last_modified,
                    "etag": obj.etag
                })

            return matched_files

        except Exception as e:
            logger.error(f"Failed to search files in MinIO with query '{filename_query}': {e}")
            raise e

    async def delete_file_and_vectors(
            self,
            file_id: str,
            bucket_name: Optional[str] = None,
            collection_name: Optional[str] = None
    ) -> Dict[str, bool]:
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME
        target_collection = collection_name or settings.MILVUS_DEFAULT_COLLECTION

        if not effective_bucket:
            raise ValueError("Bucket name must be provided either explicitly or via settings.")

        minio_deleted = False
        milvus_deleted = False

        object_prefix = f"{settings.MINIO_FILE_PREFIX.rstrip('/')}/{file_id}"

        try:
            objects_to_delete = await self.minio_client.list_files(
                prefix=object_prefix,
                bucket_name=effective_bucket,
                recursive=True
            )

            if objects_to_delete:
                delete_count = 0
                for obj in objects_to_delete:
                    try:
                        await self.minio_client.delete_file(
                            filename=obj.name,
                            bucket_name=effective_bucket
                        )
                        delete_count += 1
                    except Exception as del_err:
                        logger.error(f"Failed to delete specific object {obj.name}: {del_err}")

                logger.info(
                    f"[{file_id}] Successfully deleted {delete_count}/{len(objects_to_delete)} objects from MinIO.")
                if delete_count == len(objects_to_delete):
                    minio_deleted = True
            else:
                logger.warning(f"[{file_id}] No objects found in MinIO with prefix {object_prefix}.")
                minio_deleted = True  # 如果没有找到文件，也视为MinIO部分成功（无需删除）

            # --- Milvus 删除逻辑  ---
            # 使用动态确定的 target_collection
            if await self.milvus_client.has_collection(target_collection):
                expr = f'file_id == "{file_id}"'
                try:
                    res = await self.milvus_client.delete(
                        collection_name=target_collection,
                        filter=expr
                    )
                    delete_count = res.get("delete_count", 0)
                    if delete_count > 0:
                        logger.info(
                            f"[{file_id}] Deleted {delete_count} vectors from Milvus collection {target_collection}.")
                        milvus_deleted = True
                    else:
                        logger.warning(
                            f"[{file_id}] No vectors found to delete in Milvus collection {target_collection}.")
                        milvus_deleted = True
                except Exception as milvus_err:
                    logger.error(f"[{file_id}] Failed to delete from Milvus: {milvus_err}")
                    raise milvus_err
            else:
                logger.warning(f"Collection {target_collection} does not exist, skipping Milvus deletion.")
                milvus_deleted = True

            return {
                "minio_deleted": minio_deleted,
                "milvus_deleted": milvus_deleted
            }

        except Exception as e:
            logger.error(f"[{file_id}] Critical error during deletion process: {e}")
            # 发生异常时返回当前状态，由上层决定如何处理错误响应
            return {
                "minio_deleted": minio_deleted,
                "milvus_deleted": milvus_deleted
            }
