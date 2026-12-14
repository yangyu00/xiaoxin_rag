"""标识符生成：文件 ID 与 Milvus 主键原本在两个服务里各写了一份，此处统一。"""

import random
import uuid
from datetime import datetime


def generate_file_id() -> str:
    """上传时间戳 + UUID 前八位，例如 20261214103000_a1b2c3d4。"""
    return f"{datetime.now():%Y%m%d%H%M%S}_{uuid.uuid4().hex[:8]}"


def generate_vector_id() -> str:
    """18 位纯数字主键：14 位时间戳 + 4 位 UUID 数字（不足随机补齐）。"""
    time_part = datetime.now().strftime("%Y%m%d%H%M%S")
    digits = "".join(char for char in uuid.uuid4().hex if char.isdigit())
    if len(digits) < 4:
        digits += "".join(str(random.randint(0, 9)) for _ in range(4 - len(digits)))
    return f"{time_part}{digits[:4]}"


def generate_single_file_id() -> str:
    """单条 QA 的 file_id。"""
    return f"single_{datetime.now():%Y%m%d%H%M%S}_{uuid.uuid4().hex[:8]}"


def current_timestamp_ms() -> int:
    return int(datetime.now().timestamp() * 1000)
