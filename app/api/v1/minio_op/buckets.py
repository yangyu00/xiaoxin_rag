from typing import List, Optional
from fastapi import APIRouter, HTTPException, status, Depends, Query

from app.core.minio_client import BucketInfo
from app.services.minio_op.bucket_service import BucketService


router = APIRouter()


# --- Dependency Injection ---
def get_bucket_service() -> BucketService:
    return BucketService()


# --- Routes ---
@router.get("/", response_model=List[BucketInfo])
async def list_buckets(service: BucketService = Depends(get_bucket_service)):
    """
    列出所有存储桶
    直接调用服务层方法，返回 BucketInfo 列表
    """
    try:
        return await service.list_buckets()
    except Exception as e:
        # 根据业务需求，可以将特定异常转换为 HTTPException
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.get("/names", response_model=List[str])
async def get_bucket_names(service: BucketService = Depends(get_bucket_service)):
    """
    仅获取所有存储桶名称列表
    对应服务层的 get_bucket_names 方法
    """
    try:
        return await service.get_bucket_names()
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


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
    try:
        result = await service.create_bucket(bucket_name, location)
        # 服务层已返回包含 message 和 created 状态的字典
        if not result.get("created"):
            # 如果已存在，根据业务需求可返回 200 或 409，这里沿用服务层逻辑返回成功信息
            pass
        return result
    except ValueError as e:
        # 捕获参数验证错误 (如桶名无效)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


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
    try:
        result = await service.delete_bucket(bucket_name, force)
        return result
    except ValueError as e:
        # 捕获桶不存在或校验失败
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.put("/{bucket_name}/ensure")
async def ensure_bucket(
    bucket_name: str,
    service: BucketService = Depends(get_bucket_service)
):
    """
    确保存储桶存在（不存在则创建）
    对应服务层的 ensure_bucket 方法
    """
    try:
        exists = await service.ensure_bucket(bucket_name)
        return {
            "bucket_name": bucket_name,
            "already_exists": exists,
            "message": "Bucket exists" if exists else "Bucket created"
        }
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )


@router.get("/{bucket_name}/exists")
async def check_bucket_exists(
    bucket_name: str,
    service: BucketService = Depends(get_bucket_service)
):
    """
    检查存储桶是否存在
    """
    try:
        exists = await service.bucket_exists(bucket_name)
        return {"bucket_name": bucket_name, "exists": exists}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )
