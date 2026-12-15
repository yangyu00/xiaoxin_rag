"""惰性迭代工具：把任意可迭代对象切成有界大小的块，避免全量物化。"""

from itertools import islice
from typing import Iterable, Iterator, List, TypeVar

T = TypeVar("T")


def iter_chunks(iterable: Iterable[T], size: int) -> Iterator[List[T]]:
    """逐块产出，返回空块时停止；``size`` 必须为正整数。"""
    if size < 1:
        raise ValueError("chunk size must be positive")
    iterator = iter(iterable)
    while chunk := list(islice(iterator, size)):
        yield chunk
