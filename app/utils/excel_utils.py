import uuid
import os
from datetime import datetime
from typing import Optional, List


def generate_file_id() -> str:
    """
    生成唯一的文件标识符: 年月日时分秒_uuid前八位
    """
    # 获取当前时间字符串
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")

    # 生成UUID并取前8位
    uuid_part = str(uuid.uuid4()).split('-')[0]

    return f"{timestamp}_{uuid_part}"


def validate_excel_file(filename: Optional[str]) -> bool:
    """
    验证文件扩展名是否为合法的 Excel 格式
    """
    if not filename:
        return False
    valid_extensions = ['.xlsx', '.xls']
    _, ext = os.path.splitext(filename.lower())
    return ext in valid_extensions


def parse_tags_string(tags_str: Optional[str]) -> List[str]:
    """
    将逗号分隔的标签字符串解析为列表
    """
    if not tags_str:
        return []
    return [t.strip() for t in tags_str.split(",") if t.strip()]