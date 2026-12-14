from fastapi import APIRouter, HTTPException, status, Depends
from typing import Optional, List, Dict, Any
import logging

from app.services.milvus_op.vector_service import VectorService, SearchResponseData
from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)
router = APIRouter()


# --- Request Models ---
class InsertQaRequest(BaseModel):
    query: str = Field(..., description="问题文本，必填")
    answer: str = Field(..., description="回答文本，必填")
    id: Optional[str] = Field(None, description="指定id")
    region_num: Optional[str] = Field(None, description="区域编号，用于确定分区名 (partition_name)")
    collection_name: Optional[str] = Field(None, description="集合名称，若未指定默认为 'region'")
    metadata: Optional[str] = Field(None, description="JSON 格式的元数据字符串")

    @field_validator('metadata')
    @classmethod
    def validate_metadata_json(cls, v):
        if v is None:
            return v
        import json
        try:
            parsed = json.loads(v)
            if not isinstance(parsed, dict):
                raise ValueError("Metadata must be a JSON object")
        except json.JSONDecodeError:
            raise ValueError("Invalid JSON format")
        return v


class UpdateQaRequest(BaseModel):
    """
    更新 QA 对的请求模型。
    注意：只有当指定的 ID 存在时，更新操作才会执行。
    """
    id: str = Field(..., description="要更新的向量记录的唯一ID")
    query: str = Field(..., description="新的问题文本")
    answer: str = Field(..., description="新的回答文本")
    region_num: Optional[str] = Field(None, description="区域编号，用于确定分区名 (partition_name)")
    collection_name: Optional[str] = Field(None, description="集合名称，若未指定默认为 'region'")
    metadata: Optional[str] = Field(None, description="新的 JSON 格式的元数据字符串")

    @field_validator('metadata')
    @classmethod
    def validate_metadata_json(cls, v):
        if v is None:
            return v
        import json
        try:
            parsed = json.loads(v)
            if not isinstance(parsed, dict):
                raise ValueError("Metadata must be a JSON object")
        except json.JSONDecodeError:
            raise ValueError("Invalid JSON format")
        return v


class DeleteRequest(BaseModel):
    ids: List[str] = Field(..., description="要删除的向量 ID 列表", min_items=1)
    collection_name: Optional[str] = Field(None, description="集合名称，默认为 'region'")
    region_num: Optional[str] = Field(None, description="区域编号，用于指定分区以提高删除效率")


class QueryByIdsRequest(BaseModel):
    """查询请求模型"""
    ids: List[str] = Field(..., description="要查询的向量 ID 列表", min_items=1)
    collection_name: Optional[str] = Field(None, description="集合名称，默认为 'region'")
    region_num: Optional[str] = Field(None, description="区域编号，用于指定分区")


class SearchRequest(BaseModel):
    """搜索请求模型"""
    query: str = Field(..., description="搜索查询文本")
    top_k: Optional[int] = Field(10, ge=1, le=100, description="返回结果数量")
    score_threshold: Optional[float] = Field(0.0, ge=0.0, le=1.0, description="相似度阈值")
    region_nums: Optional[List[str]] = Field(None, description="区域编号列表")
    collection_name: Optional[str] = Field(None, description="搜索集合名称")


# --- Dependency Injection ---
def get_vector_service() -> VectorService:
    """获取 VectorService 实例"""
    return VectorService()


# --- Routes ---
@router.post("/insert_qa", response_model=Dict[str, Any])
async def insert_qa(
        request: InsertQaRequest,
        service: VectorService = Depends(get_vector_service)
):
    """
    插入 QA 对向量数据
    - **query**: 问题内容 (必填)
    - **answer**: 回答内容 (必填)
    - **region_num**: 区域号 (可选，用于生成 partition_name: f"region{region_num}")
    - **collection_name**: 集合名 (可选)
    - **metadata**: JSON 字符串形式的额外元数据 (可选)
    """
    try:
        inserted_ids = await service.insert_qa(
            query=request.query,
            answer=request.answer,
            id=request.id,
            region_num=request.region_num,
            collection_name=request.collection_name,
            metadata_str=request.metadata
        )

        return {
            "status": "success",
            "message": "QA vector inserted successfully",
            "ids": inserted_ids,
            "count": len(inserted_ids)
        }

    except ValueError as e:
        logger.warning(f"Bad request: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.exception(f"Internal server error during insertion: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Insertion failed: {str(e)}")


@router.post("/delete_qa")
async def delete_qa_by_ids(
        request: DeleteRequest,
        service: VectorService = Depends(get_vector_service)
):
    """
    根据 IDs 删除向量数据
    - **ids**: 必须，要删除的 ID 列表
    - **collection_name**: 可选，集合名
    - **region_num**: 可选，区域号 (指定分区)
    """
    try:
        result = await service.delete_qa_by_ids(
            ids=request.ids,
            collection_name=request.collection_name,
            region_num=request.region_num
        )

        return {
            "status": "success",
            "message": "Vectors deleted successfully",
            "data": result
        }
    except ValueError as e:
        logger.warning(f"Bad request for deletion: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.exception(f"Internal server error during deletion: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Deletion failed: {str(e)}"
        )


@router.post("/query_by_ids", response_model=Dict[str, Any])
async def query_vectors_by_ids(
        request: QueryByIdsRequest,
        service: VectorService = Depends(get_vector_service)
):
    """
    根据 IDs 列表查询向量数据
    - **ids**: 必填，主键 ID 列表
    - **collection_name**: 可选，集合名
    - **region_num**: 可选，区域号 (指定分区)
    """
    try:
        results = await service.get_qa_by_ids(
            ids=request.ids,
            collection_name=request.collection_name,
            region_num=request.region_num
        )
        return {
            "status": "success",
            "message": "Query completed",
            "data": results,
            "count": len(results)
        }
    except ValueError as e:
        logger.warning(f"Bad request for query: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.exception(f"Internal server error during query: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Query failed: {str(e)}"
        )


@router.post("/update_qa", response_model=Dict[str, Any])
async def update_qa(
        request: UpdateQaRequest,
        service: VectorService = Depends(get_vector_service)
):
    """
    更新指定 ID 的 QA 向量数据。
    注意：如果指定的 ID 不存在，该操作将被取消且不会报错（根据 upsert_qa 的逻辑）。

    - **id**: 必填，要更新的记录 ID
    - **query**: 新的问题内容
    - **answer**: 新的回答内容
    - **region_num**: 可选，区域号
    - **collection_name**: 可选，集合名
    - **metadata**: 可选，新的元数据 JSON 字符串
    """
    try:
        result = await service.upsert_qa(
            query=request.query,
            answer=request.answer,
            region_num=request.region_num,
            collection_name=request.collection_name,
            metadata_str=request.metadata,
            vector_id=request.id  # 将请求中的 id 传递给服务层
        )
        return {
            "status": "success",
            "message": "QA vector updated successfully",
            "data": result
        }
    except ValueError as e:
        logger.warning(f"Bad request: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.exception(f"Internal server error during update: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Update failed: {str(e)}")


@router.post("/semantic_search", response_model=SearchResponseData)
async def semantic_search(
        request: SearchRequest,
        service: VectorService = Depends(get_vector_service)
):
    """
    语义搜索接口
    - **query**: 搜索文本 (必填)
    - **top_k**: 返回结果数量 (默认 10)
    - **score_threshold**: 相似度阈值 (默认 0.0)
    - **region_nums**: 限制搜索的区域编号列表 (可选)
    - **collection_name**: 指定搜索集合 (可选)
    """
    try:
        results = await service.semantic_search(
            query=request.query,
            top_k=request.top_k,
            score_threshold=request.score_threshold,
            region_nums=request.region_nums,
            collection_name=request.collection_name
        )
        return results
    except ValueError as e:
        logger.warning(f"Bad request in semantic_search: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.exception(f"Internal server error during semantic_search: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Search failed: {str(e)}"
        )
