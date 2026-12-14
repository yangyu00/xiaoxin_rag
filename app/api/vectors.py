"""QA 向量与语义检索接口。"""

from typing import Any, Dict

from fastapi import APIRouter, Depends

from app.dependencies import get_vector_service
from app.schemas.vectors import (
    DeleteRequest,
    InsertQaRequest,
    QueryByIdsRequest,
    SearchRequest,
    SearchResponseData,
    UpdateQaRequest,
)
from app.services.vectors import VectorService

router = APIRouter()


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
    inserted_ids = await service.insert_qa(
        query=request.query,
        answer=request.answer,
        id=request.id,
        region_num=request.region_num,
        collection_name=request.collection_name,
        metadata_str=request.metadata,
    )
    return {
        "status": "success",
        "message": "QA vector inserted successfully",
        "ids": inserted_ids,
        "count": len(inserted_ids),
    }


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
    result = await service.delete_qa_by_ids(
        ids=request.ids,
        collection_name=request.collection_name,
        region_num=request.region_num,
    )
    return {"status": "success", "message": "Vectors deleted successfully", "data": result}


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
    results = await service.get_qa_by_ids(
        ids=request.ids,
        collection_name=request.collection_name,
        region_num=request.region_num,
    )
    return {"status": "success", "message": "Query completed", "data": results, "count": len(results)}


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
    result = await service.upsert_qa(
        query=request.query,
        answer=request.answer,
        region_num=request.region_num,
        collection_name=request.collection_name,
        metadata_str=request.metadata,
        vector_id=request.id,
    )
    return {"status": "success", "message": "QA vector updated successfully", "data": result}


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
    return await service.semantic_search(
        query=request.query,
        top_k=request.top_k,
        score_threshold=request.score_threshold,
        region_nums=request.region_nums,
        collection_name=request.collection_name,
    )
