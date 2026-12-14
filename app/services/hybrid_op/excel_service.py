import traceback
import logging
import uuid
import random

import pandas as pd
import io
from typing import List, Dict, Any, Optional
from datetime import datetime

# 引入基础类
from .base_document_service import BaseDocumentService
from app.core.embeddings_api import AsyncEmbeddingAPI
from app.config import settings

logger = logging.getLogger(__name__)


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

class ExcelUploadService(BaseDocumentService):
    """
    Excel 业务服务层：
    继承自 BaseDocumentService，复用文件检索和删除逻辑。
    专注于 Excel 文件的上传、解析、向量化及存储逻辑。
    """

    def __init__(self):
        # 调用父类初始化，获取 minio_client 和 milvus_client
        super().__init__()
        # 初始化 Excel 特有的组件
        self.embedding_api = AsyncEmbeddingAPI()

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
            tags: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        完整业务流程：
        1. 确定集合（缺省 MILVUS_DEFAULT_COLLECTION）
        2. 上传原始文件到 MinIO
        3. 使用 Pandas 解析 Excel 内容
        4. 调用 Embedding API 分批生成向量
        5. 检查集合存在性，按 partition_name 或 region_num 确保分区存在
        6. 组装 milvus_data_entries 批量 insert
        """
        minio_path = ""
        rows_processed = 0
        vectors_created = 0
        effective_bucket = bucket_name or settings.MINIO_BUCKET_NAME

        try:
            if not collection_name:
                collection_name = settings.MILVUS_DEFAULT_COLLECTION
                logger.info(f"[{file_id}] Collection name not specified, using default: {collection_name}")

            # --- Step 1: 上传原始文件到 MinIO ---
            logger.info(f"[{file_id}] Uploading raw file to MinIO: {filename}")
            minio_path = f"{settings.MINIO_FILE_PREFIX}/{file_id}/{filename}"

            await self.minio_client.upload_file(
                file_data=file_content,
                filename=minio_path,
                bucket_name=effective_bucket,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
            logger.info(f"[{file_id}] File successfully stored at: {minio_path}")

            # --- Step 2: 解析 Excel 内容 ---
            logger.info(f"[{file_id}] Parsing Excel content...")
            try:
                df = pd.read_excel(io.BytesIO(file_content))
                df = df.dropna(how='all')
                df = df.fillna("")

                rows_data = []
                for index, row in df.iterrows():
                    if all(str(v).strip() == "" for v in row.values):
                        continue

                    if "*标准问题" not in df.columns:
                        logger.warning(f"[{file_id}] Column '*标准问题' not found in row {index}, skipping.")
                        continue

                    text_content = str(row["*标准问题"]).strip()

                    if not text_content:
                        continue

                    meta_dict = {}
                    for col in df.columns:
                        if col == "*标准问题":
                            continue

                        val = row[col]
                        if col == "*答案":
                            meta_dict["content"] = str(val) if val != "" else ""
                        else:
                            meta_dict[col] = str(val) if val != "" else ""

                    rows_data.append({
                        "text": text_content,
                        "metadata": meta_dict
                    })

                rows_processed = len(rows_data)
                logger.info(f"[{file_id}] Parsed {rows_processed} valid rows from Excel.")

            except Exception as parse_err:
                raise ValueError(f"Failed to parse Excel file: {str(parse_err)}")

            if rows_processed == 0:
                return {
                    "success": True,
                    "file_id": file_id,
                    "filename": filename,
                    "minio_path": minio_path,
                    "rows_processed": 0,
                    "vectors_created": 0,
                    "message": "File uploaded but no valid data rows found to process."
                }

            # --- Step 3: 生成 Embeddings ---
            logger.info(f"[{file_id}] Generating embeddings for {rows_processed} rows...")
            texts_to_embed = [item["text"] for item in rows_data]

            embeddings_result = await self.embedding_api.get_embeddings_batch(texts_to_embed)

            vector_list = []
            if isinstance(embeddings_result, list):
                vector_list = embeddings_result
            elif isinstance(embeddings_result, dict):
                if embeddings_result.get("error"):
                    raise Exception(f"Embedding generation failed: {embeddings_result['error']}")
                vector_list = embeddings_result.get("data", [])

            if len(vector_list) != len(rows_data):
                logger.warning(f"[{file_id}] Mismatch between rows and vectors.")
                raise Exception(f"[{file_id}] Mismatch between rows and vectors.")

            # --- Step 4: 存入 Milvus ---
            logger.info(f"[{file_id}] Inserting {len(vector_list)} vectors into Milvus...")

            exists = await self.milvus_client.has_collection(collection_name)
            if not exists:
                raise ValueError(f"Collection {collection_name} does not exist.")

            if not partition_name:
                if region_num:
                    partition_name = f"region{region_num}"

            if partition_name:
                partition_exists = await self.milvus_client.has_partition(collection_name, partition_name)
                if not partition_exists:
                    await self.milvus_client.create_partition(collection_name, partition_name)
                    logger.info(f"[{file_id}] Partition {partition_name} created in {collection_name}.")

            now = datetime.now()
            created_at = int(now.timestamp() * 1000)

            milvus_data_entries = []
            for i, vec in enumerate(vector_list):
                row_info = rows_data[i]

                final_metadata = {
                    "description": description or "",
                    "tags": tags or [],
                    "source_type": "excel",
                    "excel_columns": list(df.columns)
                }

                final_metadata.update(row_info["metadata"])
                vector_id = generate_18_digit_id()

                data_entry = {
                    "id": int(vector_id),
                    "file_id": file_id,
                    "file_path": minio_path,
                    "text": row_info["text"],
                    "embedding": vec,
                    "metadata": final_metadata,
                    "created_at": created_at
                }
                milvus_data_entries.append(data_entry)

            try:
                res = await self.milvus_client.insert(
                    collection_name=collection_name,
                    data=milvus_data_entries,
                    partition_name=partition_name
                )

                ids = res.get("ids", [])
                vectors_created = len(ids)

                logger.info(f"[{file_id}] Successfully inserted {vectors_created} vectors into {collection_name} "
                            f"(partition: {partition_name}), IDs: {ids[:5]}...")

                return {
                    "success": True,
                    "file_id": file_id,
                    "filename": filename,
                    "minio_path": minio_path,
                    "rows_processed": rows_processed,
                    "vectors_created": vectors_created,
                    "collection": collection_name,
                    "partition": partition_name,
                    "message": "Excel file processed, embedded, and stored successfully."
                }

            except Exception as e:
                logger.error(f"[{file_id}] Failed to insert data into Milvus: {e}")
                raise e

        except Exception as e:
            error_msg = f"[{file_id}] Critical failure during processing: {str(e)}\n{traceback.format_exc()}"
            logger.error(error_msg)

            if minio_path:
                try:
                    # 调用继承自父类的方法
                    await self.minio_client.delete_file(minio_path, effective_bucket)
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
                "message": error_msg
            }
