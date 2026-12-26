"""RSIP v1 化学工具路由（parse / depict / descriptors / ocr）。"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, File, Request, UploadFile
from pydantic import BaseModel

from app import config
from app.api.deps import require_api_user
from app.errors import AppError
from app.services import chem_toolkit

router = APIRouter(prefix="/v1/chem", tags=["chem"])


class ParseBody(BaseModel):
    text: str
    format: str | None = None


class DepictBody(BaseModel):
    smiles: str
    format: str = "svg"


class DescriptorsBody(BaseModel):
    smiles: list[str]


@router.post("/parse")
async def parse(body: ParseBody, request: Request) -> dict:
    """解析 SMILES / MOL / SDF / CDXML。"""
    require_api_user(request)
    return chem_toolkit.parse_structure(body.text)


@router.post("/depict")
async def depict(body: DepictBody, request: Request) -> dict:
    """SMILES → SVG / molfile。"""
    require_api_user(request)
    return chem_toolkit.depict(body.smiles, body.format)


@router.post("/descriptors")
async def calc_descriptors(body: DescriptorsBody, request: Request) -> dict:
    """批量返回 RDKit 确定性描述符。"""
    require_api_user(request)
    results = []
    for smiles in body.smiles:
        try:
            results.append(chem_toolkit.descriptors(smiles))
        except Exception as exc:  # noqa: BLE001
            results.append({"smiles": smiles, "error": str(exc)})
    return {"ok": True, "results": results}


_ocr_engine = None


@router.post("/ocr")
async def ocr(request: Request, file: UploadFile = File(...)) -> dict:
    """OCR 识别瓶子标签（可选依赖；未安装时返回明确错误）。"""
    require_api_user(request)
    if not config.ocr_enabled():
        raise AppError("OCR 已关闭（RETROSIN_OCR_ENABLED=false）", 503, "OCR_DISABLED")
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
    except Exception:  # noqa: BLE001
        raise AppError("OCR 引擎未安装（rapidocr-onnxruntime）", 503, "OCR_UNAVAILABLE")
    global _ocr_engine
    max_mb = max(1, config.env_int("RETROSIN_OCR_MAX_MB", 10))
    limit = max_mb * 1024 * 1024
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 256)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise AppError(f"图片过大（上限 {max_mb} MB）", 413, "FILE_TOO_LARGE")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise AppError("上传文件为空", 400, "EMPTY_FILE")
    try:
        if _ocr_engine is None:
            _ocr_engine = RapidOCR()
        result, _ = _ocr_engine(data)
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"OCR 识别失败：{exc}", 500, "OCR_FAILED") from exc
    lines = [row[1] for row in (result or [])]
    return {"ok": True, "text": "\n".join(lines), "lines": lines}
