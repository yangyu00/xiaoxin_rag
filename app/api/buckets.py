"""存储桶接口。"""

from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from app.dependencies import get_bucket_service
from app.schemas.minio import BucketInfo
from app.services.buckets import BucketService

router = APIRouter()


@router.get("/", response_model=List[BucketInfo])
async def list_buckets(service: BucketService = Depends(get_bucket_service)):
    return await service.list_buckets()


@router.get("/names", response_model=List[str])
async def get_bucket_names(service: BucketService = Depends(get_bucket_service)):
    return await service.get_bucket_names()


@router.post("/{bucket_name}")
async def create_bucket(
    bucket_name: str,
    location: Optional[str] = Query(None, description="存储桶区域"),
    service: BucketService = Depends(get_bucket_service)
):
    return await service.create_bucket(bucket_name, location)


@router.delete("/{bucket_name}")
async def delete_bucket(
    bucket_name: str,
    force: bool = Query(False, description="强制删除（即使存储桶不为空）"),
    service: BucketService = Depends(get_bucket_service)
):
    return await service.delete_bucket(bucket_name, force)


@router.put("/{bucket_name}/ensure")
async def ensure_bucket(
    bucket_name: str,
    service: BucketService = Depends(get_bucket_service)
):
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
    exists = await service.bucket_exists(bucket_name)
    return {"bucket_name": bucket_name, "exists": exists}
