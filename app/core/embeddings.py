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
        self._session_lock = asyncio.Lock()

    async def get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # 批量请求会并发进入，加锁保证整个生命周期只创建一个会话
            async with self._session_lock:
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
        max_time=settings.EMBEDDING_RETRY_MAX_TIME,
    )
    async def _request_batch(self, texts: List[str]) -> List[List[float]]:
        """一次 POST 向量化整批文本，按响应 index 还原成与输入等长、同序的列表。"""
        if not texts:
            return []
        async with self.semaphore:
            session = await self.get_session()
            start_time = time.perf_counter()
            async with session.post(self.api_url, json={"input": texts, "model": self.model}) as response:
                if response.status != 200:
                    error_text = await response.text()
                    logger.error("Embedding API error: %s - %s", response.status, error_text)
                    if response.status >= 500:
                        # ClientResponseError 属于 aiohttp.ClientError，可触发退避重试
                        raise aiohttp.ClientResponseError(
                            response.request_info,
                            response.history,
                            status=response.status,
                            message=error_text,
                        )
                    raise ValueError(f"Embedding API error {response.status}: {error_text}")
                data = await response.json()
            logger.debug(
                "Embedding API batch (%s texts) completed in %.2fs",
                len(texts), time.perf_counter() - start_time,
            )

        items = data["data"]
        # OpenAI 兼容接口不保证 data 按 index 有序，必须显式还原
        by_index = {item["index"]: item["embedding"] for item in items}
        if len(by_index) != len(texts) or set(by_index) != set(range(len(texts))):
            raise ValueError(
                f"Embedding API returned {len(items)} vectors with invalid indices "
                f"for {len(texts)} inputs"
            )
        vectors = [by_index[i] for i in range(len(texts))]

        bad_dim = next((len(v) for v in vectors if len(v) != settings.MILVUS_VECTOR_DIMENSION), None)
        if bad_dim is not None:
            logger.warning(
                "Embedding dimension mismatch: expected %s, got at least one vector with %s",
                settings.MILVUS_VECTOR_DIMENSION, bad_dim,
            )
        return vectors

    async def _make_request(self, text: str) -> List[float]:
        """单条向量入口，复用批量请求。"""
        return (await self._request_batch([text]))[0]

    async def get_embedding(self, text: str) -> List[float]:
        cleaned_text = text.strip()
        if not cleaned_text:
            raise ValueError("Text cannot be empty")
        if len(cleaned_text) > MAX_EMBEDDING_TEXT_LENGTH:
            cleaned_text = cleaned_text[:MAX_EMBEDDING_TEXT_LENGTH]
            logger.warning("Text truncated to %s characters", MAX_EMBEDDING_TEXT_LENGTH)
        return await self._make_request(cleaned_text)

    async def _fallback_batch(self, batch: List[str]) -> List[List[float]]:
        """整批失败时降级为逐条；单条仍失败以零向量占位，保证与输入等长。"""
        results = await asyncio.gather(
            *(self._make_request(text) for text in batch), return_exceptions=True
        )
        # 只读占位：下游仅用于写入 Milvus，不会被原地修改，无需逐条复制 1024 个 float
        zero = [0.0] * settings.MILVUS_VECTOR_DIMENSION
        vectors: List[List[float]] = []
        for offset, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error("Failed to get embedding for text %s: %s", offset, result)
                vectors.append(zero)
            else:
                vectors.append(result)
        return vectors

    async def get_embeddings_batch(self, texts: List[str]) -> List[List[float]]:
        """分批并发生成向量。

        返回与「清洗后非空文本」等长、同序的列表：空文本会被过滤，超长文本被截断；
        单条失败时以零向量占位。调用方按相同清洗规则分块传入即可对齐行数。
        """
        cleaned_texts = [
            cleaned for cleaned in (text.strip()[:MAX_EMBEDDING_TEXT_LENGTH] for text in texts)
            if cleaned
        ]
        if not cleaned_texts:
            return []

        batches = [
            cleaned_texts[i:i + self.batch_size]
            for i in range(0, len(cleaned_texts), self.batch_size)
        ]
        results = await asyncio.gather(
            *(self._request_batch(batch) for batch in batches), return_exceptions=True
        )

        all_embeddings: List[List[float]] = []
        for batch_index, (batch, result) in enumerate(zip(batches, results), start=1):
            if isinstance(result, Exception):
                logger.warning(
                    "Batch %s/%s failed (%s), falling back to per-text requests",
                    batch_index, len(batches), result,
                )
                all_embeddings.extend(await self._fallback_batch(batch))
            else:
                all_embeddings.extend(result)
        logger.debug("Processed %s embedding batches (%s texts)", len(batches), len(cleaned_texts))
        return all_embeddings

    async def get_model_info(self) -> Dict[str, Any]:
        try:
            start_time = time.perf_counter()
            embedding = await self.get_embedding("test")
            logger.info("embedding模型测试时长: %.2fs", time.perf_counter() - start_time)
            return {
                "api_url": self.api_url,
                "model": self.model,
                "vector_dimension": len(embedding),
                "batch_size": self.batch_size,
                "max_concurrent": settings.MAX_CONCURRENT_REQUESTS,
                "available": True,
            }
        except Exception as e:
            logger.error("Failed to get model info: %s", e)
            return {
                "api_url": self.api_url,
                "model": self.model,
                "vector_dimension": settings.MILVUS_VECTOR_DIMENSION,
                "available": False,
                "error": str(e),
            }

    async def health_check(self) -> Dict[str, Any]:
        try:
            start_time = time.perf_counter()
            embedding_model_info = await self.get_model_info()
            return {
                "status": "healthy" if embedding_model_info.get("available", False) else "unhealthy",
                "response_time_ms": (time.perf_counter() - start_time) * 1000,
                "embedding_model_info": embedding_model_info,
            }
        except Exception as e:
            return {"status": "unhealthy", "error": str(e)}

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
            logger.info("EmbeddingAPI session closed")
