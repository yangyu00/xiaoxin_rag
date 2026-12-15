"""Milvus 集合域的请求/响应模型。"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class FieldDefinition(BaseModel):
    name: str
    dtype: str
    is_primary: bool = False
    auto_id: bool = False
    description: str = ""
    dim: Optional[int] = None
    max_length: Optional[int] = None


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
    include_total: bool = Field(True, description="是否额外查询统计信息以返回 total_count；设为 false 可省掉该往返")


class QueryResponse(BaseModel):
    data: List[Dict[str, Any]]
    page: int
    page_size: int
    has_next: bool
    total_count: Optional[int] = None
    partition: Optional[str] = None
