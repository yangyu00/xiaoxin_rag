"""外部 Embedding API 客户端（OpenAI 兼容 /v1/embeddings）。"""

import asyncio
import logging
import socket
import time
from typing import Any, Dict, List, Optional

import aiohttp
import backoff

from app.config import settings
from app.constants import MAX_EMBEDDING_TEXT_LENGTH

logger = logging.getLogger(__name__)


class EmbeddingClient:
    """aiohttp 会话 + 信号量并发控制 + 指数退避重试，由 lifespan 管理生命周期。"""

    def __init__(self):
        self.api_url = settings.EMBEDDING_API_URL
        self.api_key = settings.EMBEDDING_API_KEY
        self.timeout = aiohttp.ClientTimeout(total=settings.EMBEDDING_API_TIMEOUT)
        self.batch_size = settings.EMBEDDING_API_BATCH_SIZE
        self.model = settings.EMBEDDING_MODEL
        self.semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_REQUESTS)
        self._session: Optional[aiohttp.ClientSession] = None

    async def get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(
                limit_per_host=settings.MAX_CONCURRENT_REQUESTS,
                resolver=aiohttp.DefaultResolver(),
                family=socket.AF_INET,
                ttl_dns_cache=300,
                use_dns_cache=True,
                ssl=False,
            )
            self._session = aiohttp.ClientSession(
                connector=connector, timeout=self.timeout, headers=self._get_headers()
            )
            logger.debug("Created new aiohttp.ClientSession for EmbeddingAPI")
        return self._session

    def _get_headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"FastAPI-Milvus-Service/{settings.APP_VERSION}",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    @backoff.on_exception(
        backoff.expo,
        (aiohttp.ClientError, asyncio.TimeoutError),
        max_tries=settings.EMBEDDING_MAX_RETRIES,
        max_time=30,
    )
    async def _make_request(self, text: str) -> List[float]:
        async with self.semaphore:
            session = await self.get_session()
            try:
                start_time = time.time()
                async with session.post(self.api_url, json={"input": text, "model": self.model}) as response:
                    if response.status != 200:
                        error_text = await response.text()
                        logger.error(f"Embedding API error: {response.status} - {error_text}")
                        raise Exception(f"Embedding API error: {response.status} - {error_text}")
                    data = await response.json()
                    logger.debug(f"Embedding API request completed in {time.time() - start_time:.2f}s")
                    return data["data"][0]["embedding"]
            except asyncio.TimeoutError:
                logger.error(f"Embedding API timeout for text: {text[:50]}...")
                raise
            except Exception as e:
                logger.error(f"Embedding API request failed: {e}")
                raise

    async def get_embedding(self, text: str) -> List[float]:
        try:
            cleaned_text = text.strip()
            if not cleaned_text:
                raise ValueError("Text cannot be empty")
            if len(cleaned_text) > MAX_EMBEDDING_TEXT_LENGTH:
                cleaned_text = cleaned_text[:MAX_EMBEDDING_TEXT_LENGTH]
                logger.warning(f"Text truncated to {MAX_EMBEDDING_TEXT_LENGTH} characters")

            embedding = await self._make_request(cleaned_text)
            if len(embedding) != settings.MILVUS_VECTOR_DIMENSION:
                logger.warning(
                    f"Embedding dimension mismatch: expected {settings.MILVUS_VECTOR_DIMENSION}, "
                    f"got {len(embedding)}"
                )
            return embedding
        except Exception as e:
            logger.error(f"Failed to get embedding for text: {e}")
            raise

    async def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """分批并发生成向量；单条失败时以零向量占位，保证与输入等长。"""
        cleaned_texts = []
        for text in texts:
            cleaned = text.strip()
            if cleaned:
                cleaned_texts.append(cleaned[:MAX_EMBEDDING_TEXT_LENGTH])
        if not cleaned_texts:
            return []

        all_embeddings: List[List[float]] = []
        total_batches = (len(cleaned_texts) - 1) // self.batch_size + 1
        for batch_index, start in enumerate(range(0, len(cleaned_texts), self.batch_size), start=1):
            batch = cleaned_texts[start:start + self.batch_size]
            results = await asyncio.gather(
                *(self.get_embedding(text) for text in batch), return_exceptions=True
            )
            for offset, result in enumerate(results):
                if isinstance(result, Exception):
                    logger.error(f"Failed to get embedding for text {start + offset}: {result}")
                    all_embeddings.append([0.0] * settings.MILVUS_VECTOR_DIMENSION)
                else:
                    all_embeddings.append(result)
            logger.info(f"Processed batch {batch_index}/{total_batches}")
        return all_embeddings

    async def get_model_info(self) -> Dict[str, Any]:
        try:
            start_time = time.perf_counter()
            embedding = await self.get_embedding("test")
            logger.info(f"embedding模型测试时长: {time.perf_counter() - start_time}")
            return {
                "api_url": self.api_url,
                "model": self.model,
                "vector_dimension": len(embedding),
                "batch_size": self.batch_size,
                "max_concurrent": settings.MAX_CONCURRENT_REQUESTS,
                "available": True,
            }
        except Exception as e:
            logger.error(f"Failed to get model info: {e}")
            return {
                "api_url": self.api_url,
                "model": self.model,
                "vector_dimension": settings.MILVUS_VECTOR_DIMENSION,
                "available": False,
                "error": str(e),
            }

    async def health_check(self) -> Dict[str, Any]:
        try:
            start_time = time.time()
            embedding_model_info = await self.get_model_info()
            return {
                "status": "healthy" if embedding_model_info.get("available", False) else "unhealthy",
                "response_time_ms": (time.time() - start_time) * 1000,
                "embedding_model_info": embedding_model_info,
            }
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
            logger.info("EmbeddingAPI session closed")
