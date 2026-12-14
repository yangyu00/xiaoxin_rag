"""存储桶接口。"""

from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from app.dependencies import get_bucket_service
from app.schemas.minio import BucketInfo
from app.services.buckets import BucketService

router = APIRouter()


@router.get("/", response_model=List[BucketInfo])
async def list_buckets(service: BucketService = Depends(get_bucket_service)):
    """
    列出所有存储桶
    直接调用服务层方法，返回 BucketInfo 列表
    """
    return await service.list_buckets()


@router.get("/names", response_model=List[str])
async def get_bucket_names(service: BucketService = Depends(get_bucket_service)):
    """
    仅获取所有存储桶名称列表
    对应服务层的 get_bucket_names 方法
    """
    return await service.get_bucket_names()


@router.post("/{bucket_name}")
async def create_bucket(
    bucket_name: str,
    location: Optional[str] = Query(None, description="存储桶区域"),
    service: BucketService = Depends(get_bucket_service)
):
    """
    创建存储桶
    委托给服务层处理命名验证和存在性检查
    """
    return await service.create_bucket(bucket_name, location)


@router.delete("/{bucket_name}")
async def delete_bucket(
    bucket_name: str,
    force: bool = Query(False, description="强制删除（即使存储桶不为空）"),
    service: BucketService = Depends(get_bucket_service)
):
    """
    删除存储桶
    委托给服务层处理存在性检查和删除逻辑
    """
    return await service.delete_bucket(bucket_name, force)


@router.put("/{bucket_name}/ensure")
async def ensure_bucket(
    bucket_name: str,
    service: BucketService = Depends(get_bucket_service)
):
    """
    确保存储桶存在（不存在则创建）
    对应服务层的 ensure_bucket 方法
    """
    exists = await service.ensure_bucket(bucket_name)
    return {
        "bucket_name": bucket_name,
        "already_exists": exists,
        "message": "Bucket exists" if exists else "Bucket created"
    }


@router.get("/{bucket_name}/exists")
async def check_bucket_exists(
    bucket_name: str,
    service: BucketService = Depends(get_bucket_service)
):
    """
    检查存储桶是否存在
    """
    exists = await service.bucket_exists(bucket_name)
    return {"bucket_name": bucket_name, "exists": exists}
