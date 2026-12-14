"""Excel 文件名校验、标签解析与知识表解析（纯函数，无外部服务依赖）。"""

import io
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import pandas as pd

from app.constants import EXCEL_ANSWER_COLUMN, EXCEL_STANDARD_QUESTION_COLUMN

VALID_EXCEL_EXTENSIONS = (".xlsx", ".xls")


def validate_excel_file(filename: Optional[str]) -> bool:
    if not filename:
        return False
    _, ext = os.path.splitext(filename.lower())
    return ext in VALID_EXCEL_EXTENSIONS


def parse_tags_string(tags_str: Optional[str]) -> List[str]:
    if not tags_str:
        return []
    return [tag.strip() for tag in tags_str.split(",") if tag.strip()]


@dataclass
class ExcelRow:
    text: str
    metadata: Dict[str, Any]


@dataclass
class ExcelSheet:
    columns: List[str] = field(default_factory=list)
    rows: List[ExcelRow] = field(default_factory=list)


def parse_knowledge_sheet(content: bytes) -> ExcelSheet:
    """解析上传的 Excel：以「*标准问题」列为向量化文本，其余列进 metadata。"""
    df = pd.read_excel(io.BytesIO(content)).dropna(how="all").fillna("")
    columns = list(df.columns)
    sheet = ExcelSheet(columns=columns)

    if EXCEL_STANDARD_QUESTION_COLUMN not in columns:
        return sheet

    for row in df.itertuples(index=False, name=None):
        if all(str(value).strip() == "" for value in row):
            continue

        record = dict(zip(columns, row))
        text = str(record[EXCEL_STANDARD_QUESTION_COLUMN]).strip()
        if not text:
            continue

        metadata = {
            ("content" if column == EXCEL_ANSWER_COLUMN else column): (
                str(value) if value != "" else ""
            )
            for column, value in record.items()
            if column != EXCEL_STANDARD_QUESTION_COLUMN
        }
        sheet.rows.append(ExcelRow(text=text, metadata=metadata))

    return sheet
