"""集合与分区接口。"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, status

from app.dependencies import get_collection_service
from app.schemas.milvus import CollectionCreateRequest, MessageResponse, QueryRequest, QueryResponse
from app.services.collections import CollectionService

router = APIRouter()


@router.get("/", response_model=List[str])
async def list_collections(service: CollectionService = Depends(get_collection_service)):
    return await service.list_collections()


@router.post("/", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def create_collection(
        request: CollectionCreateRequest,
        service: CollectionService = Depends(get_collection_service)
):
    """
    动态创建集合
    允许用户自定义 Schema 字段和索引参数
    """
    schema_data = {
        "fields": [field.model_dump(exclude_none=True) for field in request.fields],
        "description": request.description,
        "enable_dynamic_field": request.enable_dynamic_field,
    }
    index_params_data = (
        [index.model_dump(exclude_none=True) for index in request.indexes]
        if request.indexes else None
    )
    return await service.create_collection(
        collection_name=request.name,
        schema_data=schema_data,
        index_params_data=index_params_data,
    )


@router.delete("/{collection_name}", response_model=MessageResponse)
async def delete_collection_or_partition(
        collection_name: str,
        partition_name: Optional[str] = Query(None, description="Partition name to delete. If omitted, "
                                                                "deletes the whole collection."),
        force: bool = Query(False, description="Force delete by releasing first"),
        service: CollectionService = Depends(get_collection_service)
):
    """
    删除集合或特定分区。
    如果不提供 partition_name，则删除整个集合。
    """
    return await service.delete_collection_or_partition(
        collection_name=collection_name, partition_name=partition_name, force=force
    )


@router.get("/{collection_name}/stats", response_model=Dict[str, Any])
async def get_collection_or_partition_stats(
        collection_name: str,
        partition_name: Optional[str] = Query(None, description="Partition name to get stats for. If omitted, "
                                                                "gets collection stats."),
        service: CollectionService = Depends(get_collection_service)
):
    """
    获取集合或特定分区的统计信息。
    """
    return await service.get_collection_or_partition_stats(
        collection_name=collection_name, partition_name=partition_name
    )


@router.get("/{collection_name}/partitions", response_model=List[str])
async def list_partitions(
        collection_name: str,
        service: CollectionService = Depends(get_collection_service)
):
    """
    列出集合下的所有分区。
    """
    return await service.list_partitions(collection_name=collection_name)


@router.post("/{collection_name}/query", response_model=QueryResponse)
async def query_collection_data(
        collection_name: str,
        request: QueryRequest,
        service: CollectionService = Depends(get_collection_service)
):
    """
    分页获取 Collection 或 Partition 中的数据。
    支持指定返回字段 (id, text, metadata 等)。
    如果不指定 output_fields，默认只返回主键。
    """
    return await service.query_collection_paginated(
        collection_name=collection_name,
        partition_name=request.partition_name,
        page=request.page,
        page_size=request.page_size,
        output_fields=request.output_fields,
        expr=request.expr or "",
        include_total=request.include_total,
    )
