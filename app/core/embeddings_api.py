import asyncio
import socket

import aiohttp
import time
from typing import List, Optional, Dict, Any
import backoff
import logging

from app.config import settings

logger = logging.getLogger(__name__)


class AsyncEmbeddingAPI:
    """
    异步 Embedding API 客户端 (单例模式)
    模仿 MinIO 和 Milvus 客户端构造，适用于依赖注入
    """

    _instance = None
    _session: Optional[aiohttp.ClientSession] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        # 确保初始化逻辑只执行一次
        if not hasattr(self, '_initialized'):
            self._initialized = True

            self.api_url = settings.EMBEDDING_API_URL
            self.api_key = settings.EMBEDDING_API_KEY
            self.timeout = aiohttp.ClientTimeout(total=settings.EMBEDDING_API_TIMEOUT)
            self.max_retries = settings.EMBEDDING_MAX_RETRIES
            self.batch_size = settings.EMBEDDING_API_BATCH_SIZE
            self.model = settings.EMBEDDING_MODEL

            # 信号量用于控制并发请求数
            self.semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_REQUESTS)

            # 延迟初始化 session，避免在同步 init 中处理异步逻辑
            self._session = None
            logger.info("AsyncEmbeddingAPI instance initialized (Singleton)")

    async def get_session(self) -> aiohttp.ClientSession:
        """获取或创建 aiohttp 会话"""
        # 方案 A: 强制使用系统默认解析器 (通常更稳定，行为更接近 requests)
        resolver = aiohttp.DefaultResolver()

        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(
                limit_per_host=settings.MAX_CONCURRENT_REQUESTS,
                resolver=resolver,
                family=socket.AF_INET,
                ttl_dns_cache=300,  # 启用 DNS 缓存
                use_dns_cache=True,
                ssl=False
            )

            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=self.timeout,
                headers=self._get_headers()
            )
            logger.debug("Created new aiohttp.ClientSession for EmbeddingAPI")
        return self._session

    def _get_headers(self) -> Dict[str, str]:
        """获取请求头"""
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"FastAPI-Milvus-Service/{settings.APP_VERSION}"
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @backoff.on_exception(
        backoff.expo,
        (aiohttp.ClientError, asyncio.TimeoutError),
        max_tries=settings.EMBEDDING_MAX_RETRIES,
        max_time=30
    )
    async def _make_request(self, text: str) -> List[float]:
        """发送单个文本的 Embedding 请求"""
        async with self.semaphore:
            session = await self.get_session()
            try:
                payload = {
                    "input": text,
                    "model": self.model
                }

                start_time = time.time()
                async with session.post(self.api_url, json=payload) as response:
                    if response.status == 200:
                        data = await response.json()
                        embedding = data["data"][0]["embedding"]

                        elapsed = time.time() - start_time
                        logger.debug(f"Embedding API request completed in {elapsed:.2f}s")

                        return embedding
                    else:
                        error_text = await response.text()
                        logger.error(f"Embedding API error: {response.status} - {error_text}")
                        raise Exception(f"Embedding API error: {response.status} - {error_text}")
            except asyncio.TimeoutError:
                logger.error(f"Embedding API timeout for text: {text[:50]}...")
                raise
            except Exception as e:
                logger.error(f"Embedding API request failed: {e}")
                raise

    async def get_embedding(self, text: str) -> List[float]:
        """获取单个文本的嵌入向量"""
        try:
            # 清理文本
            cleaned_text = text.strip()
            if len(cleaned_text) == 0:
                raise ValueError("Text cannot be empty")

            # 截断过长的文本
            max_length = 8000
            if len(cleaned_text) > max_length:
                cleaned_text = cleaned_text[:max_length]
                logger.warning(f"Text truncated to {max_length} characters")

            embedding = await self._make_request(cleaned_text)

            # 验证向量维度
            if len(embedding) != settings.MILVUS_VECTOR_DIMENSION:
                logger.warning(
                    f"Embedding dimension mismatch: expected {settings.MILVUS_VECTOR_DIMENSION}, got {len(embedding)}")

            return embedding
        except Exception as e:
            logger.error(f"Failed to get embedding for text: {e}")
            raise

    async def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """批量获取嵌入向量"""
        try:
            # 清理和验证文本
            cleaned_texts = []
            for text in texts:
                cleaned = text.strip()
                if cleaned:
                    if len(cleaned) > 8000:
                        cleaned = cleaned[:8000]
                    cleaned_texts.append(cleaned)

            if not cleaned_texts:
                return []

            all_embeddings = []

            # 分批处理
            for i in range(0, len(cleaned_texts), self.batch_size):
                batch_texts = cleaned_texts[i:i + self.batch_size]

                # 创建异步任务
                tasks = [self.get_embedding(text) for text in batch_texts]

                # 并发执行
                batch_embeddings = await asyncio.gather(*tasks, return_exceptions=True)

                # 处理结果
                for idx, result in enumerate(batch_embeddings):
                    if isinstance(result, Exception):
                        logger.error(f"Failed to get embedding for text {i + idx}: {result}")
                        # 返回零向量作为占位符
                        all_embeddings.append([0.0] * settings.MILVUS_VECTOR_DIMENSION)
                    else:
                        all_embeddings.append(result)

                logger.info(
                    f"Processed batch {i // self.batch_size + 1}/{(len(cleaned_texts) - 1) // self.batch_size + 1}")

            return all_embeddings
        except Exception as e:
            logger.error(f"Failed to get embeddings batch: {e}")
            raise

    async def get_model_info(self) -> Dict[str, Any]:
        """获取模型信息"""
        try:
            test_text = "test"
            start_time = time.perf_counter()

            embedding = await self.get_embedding(test_text)

            end_time = time.perf_counter()
            elapsed_time = end_time - start_time
            logger.info(f"embedding模型测试时长: {elapsed_time}")

            return {
                "api_url": self.api_url,
                "model": self.model,
                "vector_dimension": len(embedding),
                "batch_size": self.batch_size,
                "max_concurrent": settings.MAX_CONCURRENT_REQUESTS,
                "available": True
            }
        except Exception as e:
            logger.error(f"Failed to get model info: {e}")
            return {
                "api_url": self.api_url,
                "model": self.model,
                "vector_dimension": settings.MILVUS_VECTOR_DIMENSION,
                "available": False,
                "error": str(e)
            }

    async def health_check(self) -> Dict[str, Any]:
        """健康检查"""
        try:
            start_time = time.time()
            embedding_model_info = await self.get_model_info()
            elapsed = time.time() - start_time

            return {
                "status": "healthy" if embedding_model_info.get("available", False) else "unhealthy",
                "response_time_ms": elapsed * 1000,
                "embedding_model_info": embedding_model_info
            }
        except Exception as e:
            return {
                "status": "unhealthy",
                "error": str(e)
            }

    async def close(self):
        """关闭连接资源 (类似 minio_client 和 milvus_client 的 close 方法)"""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
            logger.info("✅ EmbeddingAPI session closed")
