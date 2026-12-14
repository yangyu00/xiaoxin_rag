from typing import List, Optional, Any, Dict
from fastapi import APIRouter, HTTPException, status, Depends, Query
from pydantic import BaseModel, Field

from app.services.milvus_op.collection_service import CollectionService

router = APIRouter()


# --- Pydantic Models for Request Validation ---

class FieldDefinition(BaseModel):
    name: str
    dtype: str  # e.g., "INT64", "FLOAT_VECTOR", "VARCHAR"
    is_primary: bool = False
    auto_id: bool = False
    description: str = ""
    dim: Optional[int] = None  # Only for vectors
    max_length: Optional[int] = None  # Only for VARCHAR


class IndexDefinition(BaseModel):
    field_name: str
    index_type: str = "HNSW"
    metric_type: str = "COSINE"
    params: Dict[str, Any] = Field(default_factory=dict)


class CollectionCreateRequest(BaseModel):
    name: str
    description: str = ""
    fields: List[FieldDefinition]
    indexes: Optional[List[IndexDefinition]] = None
    enable_dynamic_field: bool = True


class MessageResponse(BaseModel):
    message: str
    schema_fields: Optional[List[str]] = None
    indexes_created: Optional[int] = None


class QueryRequest(BaseModel):
    partition_name: Optional[str] = Field(None, description="Target partition name")
    page: int = Field(1, ge=1, description="Page number (starts from 1)")
    page_size: int = Field(100, ge=1, le=1000, description="Items per page (max 1000)")
    output_fields: Optional[List[str]] = Field(None, description="Fields to return, e.g. ['id', 'text', 'metadata']")
    expr: Optional[str] = Field("", description="Filter expression, e.g. \"file_id == '123'\"")


class QueryResponse(BaseModel):
    data: List[Dict[str, Any]]
    page: int
    page_size: int
    has_next: bool
    total_count: Optional[int] = None
    partition: Optional[str] = None


def to_dict(model_instance):
    # 如果有 model_dump (v2)，就用它；否则用 dict (v1)
    if hasattr(model_instance, 'model_dump'):
        return model_instance.model_dump(exclude_none=True)
    return model_instance.dict(exclude_none=True)


# --- Dependency Injection ---
def get_collection_service() -> CollectionService:
    return CollectionService()


# --- Routes ---
@router.get("/", response_model=List[str])
async def list_collections(service: CollectionService = Depends(get_collection_service)):
    try:
        return await service.list_collections()
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def create_collection(
        request: CollectionCreateRequest,
        service: CollectionService = Depends(get_collection_service)
):
    """
    动态创建集合
    允许用户自定义 Schema 字段和索引参数
    """
    # 转换 Pydantic 模型为字典供 Service 层使用
    schema_data = {
        "fields": [to_dict(f) for f in request.fields],
        "description": request.description,
        "enable_dynamic_field": request.enable_dynamic_field
    }

    index_params_data = None
    if request.indexes:
        index_params_data = [to_dict(idx) for idx in request.indexes]

    try:
        result = await service.create_collection(
            collection_name=request.name,
            schema_data=schema_data,
            index_params_data=index_params_data
        )
        return result
    except ValueError as ve:
        # 409 Conflict (已存在) 或 400 Bad Request (参数错误)
        status_code = status.HTTP_409_CONFLICT if "already exists" in str(ve) else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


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
    try:
        # 显式传递 partition_name (可能为 None) 和 force
        result = await service.delete_collection_or_partition(
            collection_name=collection_name,
            partition_name=partition_name,
            force=force
        )
        return result
    except ValueError as ve:
        status_code = status.HTTP_404_NOT_FOUND if "not found" in str(ve).lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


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
    try:
        # 显式传递 partition_name (可能为 None)
        return await service.get_collection_or_partition_stats(
            collection_name=collection_name,
            partition_name=partition_name
        )
    except ValueError as ve:
        status_code = status.HTTP_404_NOT_FOUND if "not found" in str(ve).lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/{collection_name}/partitions", response_model=List[str])
async def list_partitions(
        collection_name: str,
        service: CollectionService = Depends(get_collection_service)
):
    """
    列出集合下的所有分区。
    """
    try:
        # 调用业务层方法
        return await service.list_partitions(collection_name=collection_name)
    except ValueError as ve:
        status_code = status.HTTP_404_NOT_FOUND if "not found" in str(ve).lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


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
    try:
        result = await service.query_collection_paginated(
            collection_name=collection_name,
            partition_name=request.partition_name,
            page=request.page,
            page_size=request.page_size,
            output_fields=request.output_fields,
            expr=request.expr or ""
        )
        return result
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
