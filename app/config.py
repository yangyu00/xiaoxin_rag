from pydantic_settings import BaseSettings
from typing import Optional, List


class Settings(BaseSettings):
    # ========== MinIO 配置 ==========
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_SECURE: bool = False
    MINIO_BUCKET_NAME: str = "yybucket"
    MINIO_REGION: Optional[str] = None
    MINIO_FILE_PREFIX: str = "uploaded_files"

    # ========== Milvus 配置 ==========
    MILVUS_URI: str = "http://localhost:19530"
    MILVUS_COLLECTION_NAMES: list = ["region", "region_test"]
    MILVUS_PARTITION_NAMES: list = ["region999", "region531", "region532", "region533", "region534",
                                    "region535", "region536", "region537", "region538", "region539",
                                    "region530", "region543", "region546", "region631", "region632",
                                    "region633", "region634", "region635"]
    MILVUS_DEFAULT_COLLECTION: str = "region_test"
    MILVUS_VECTOR_DIMENSION: int = 1024  # 根据外部 API 调整
    MILVUS_SEARCH_PARAM: dict = {"metric_type": "COSINE", "params": {"ef": 64}}

    # ========== Embedding API 配置 ==========
    EMBEDDING_API_URL: str = "http://134.84.148.13:11434/v1/embeddings"
    EMBEDDING_API_KEY: Optional[str] = None
    EMBEDDING_API_TIMEOUT: int = 120
    EMBEDDING_API_BATCH_SIZE: int = 10
    EMBEDDING_MODEL: str = "text-embedding-ada-002"  # 或其他模型名称
    EMBEDDING_MAX_RETRIES: int = 3
    EMBEDDING_RETRY_DELAY: int = 1

    # ========== 应用配置 ==========
    APP_TITLE: str = "FastAPI MinIO Milvus Service"
    APP_VERSION: str = "1.0.0"
    API_PREFIX: str = "/api/v1"

    # ========== 上传限制 ==========
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024  # 50MB
    ALLOWED_EXTENSIONS: List[str] = ["xlsx", "csv"]
    MAX_ROWS_PER_FILE: int = 10000
    MAX_CONCURRENT_REQUESTS: int = 10  # Embedding API 并发请求限制

    # ========== 向量搜索配置 ==========
    SEARCH_TOP_K: int = 5
    SEARCH_SCORE_THRESHOLD: float = 0.5

    # ========== 线程池配置 ==========
    MAX_WORKERS: int = 20  # 增加线程池大小以处理更多并发请求
    THREAD_POOL_EXECUTOR_WORKERS: int = 10
    MILVUS_TIMEOUT: int = 30

    class Config:
        env_file = ".env"
        case_sensitive = True
        env_file_encoding = 'utf-8'


settings = Settings()