"""向量域的请求/响应模型。"""

import json
from typing import Annotated, Any, Dict, List, Optional

from pydantic import AfterValidator, BaseModel, Field


def _validate_metadata_json(value: str) -> str:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        raise ValueError("Invalid JSON format")
    if not isinstance(parsed, dict):
        raise ValueError("Metadata must be a JSON object")
    return value


MetadataJson = Optional[Annotated[str, AfterValidator(_validate_metadata_json)]]


class InsertQaRequest(BaseModel):
    query: str = Field(..., description="问题文本，必填")
    answer: str = Field(..., description="回答文本，必填")
    id: Optional[str] = Field(None, description="指定id")
    region_num: Optional[str] = Field(None, description="区域编号，用于确定分区名 (partition_name)")
    collection_name: Optional[str] = Field(None, description="集合名称，若未指定默认为 'region'")
    metadata: MetadataJson = Field(None, description="JSON 格式的元数据字符串")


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
    metadata: MetadataJson = Field(None, description="新的 JSON 格式的元数据字符串")


class DeleteRequest(BaseModel):
    ids: List[str] = Field(..., min_length=1, description="要删除的向量 ID 列表")
    collection_name: Optional[str] = Field(None, description="集合名称，默认为 'region'")
    region_num: Optional[str] = Field(None, description="区域编号，用于指定分区以提高删除效率")


class QueryByIdsRequest(BaseModel):
    """查询请求模型"""
    ids: List[str] = Field(..., min_length=1, description="要查询的向量 ID 列表")
    collection_name: Optional[str] = Field(None, description="集合名称，默认为 'region'")
    region_num: Optional[str] = Field(None, description="区域编号，用于指定分区")


class SearchRequest(BaseModel):
    """搜索请求模型"""
    query: str = Field(..., description="搜索查询文本")
    top_k: Optional[int] = Field(10, ge=1, le=100, description="返回结果数量")
    score_threshold: Optional[float] = Field(0.0, ge=0.0, le=1.0,
                                            description="COSINE 相似度下限，越大越相似；低于该值的结果被过滤")
    region_nums: Optional[List[str]] = Field(None, description="区域编号列表")
    collection_name: Optional[str] = Field(None, description="搜索集合名称")


class SearchResultItem(BaseModel):
    """搜索结果项"""
    id: str = Field(..., description="向量ID")
    file_id: str = Field(..., description="文件ID")
    file_path: str = Field(..., description="文件路径")
    text: str = Field(..., description="问题")
    content: str = Field(..., description="答案")
    metadata: Optional[Dict[str, Any]] = Field(None, description="元数据")
    similarity_score: float = Field(..., description="COSINE 相似度分数（[-1,1]，越大越相似）")
    distance: float = Field(..., description="余弦距离 = 1 - similarity_score（[0,2]，越小越近）；距离升序等价于相似度降序")
    source: str = Field(..., description="所属集合和分区")


class SearchResponseData(BaseModel):
    """搜索响应数据结构"""
    query: str
    results: List[SearchResultItem]
    total: int
    search_time_ms: float
