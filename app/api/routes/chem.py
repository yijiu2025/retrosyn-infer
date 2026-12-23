"""RSIP v1 化学工具路由（parse / depict / descriptors / ocr）。"""
from __future__ import annotations

from fastapi import APIRouter, File, UploadFile
from pydantic import BaseModel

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
async def parse(body: ParseBody) -> dict:
    """解析 SMILES / MOL / SDF / CDXML。"""
    return chem_toolkit.parse_structure(body.text)


@router.post("/depict")
async def depict(body: DepictBody) -> dict:
    """SMILES → SVG / molfile。"""
    return chem_toolkit.depict(body.smiles, body.format)


@router.post("/descriptors")
async def calc_descriptors(body: DescriptorsBody) -> dict:
    """批量返回 RDKit 确定性描述符。"""
    results = []
    for smiles in body.smiles:
        try:
            results.append(chem_toolkit.descriptors(smiles))
        except Exception as exc:  # noqa: BLE001
            results.append({"smiles": smiles, "error": str(exc)})
    return {"results": results}


@router.post("/ocr")
async def ocr(file: UploadFile = File(...)) -> dict:
    """OCR 识别瓶子标签（可选依赖；未安装时返回明确错误）。"""
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "OCR 引擎未安装（rapidocr-onnxruntime）"}
    data = await file.read()
    engine = RapidOCR()
    result, _ = engine(data)
    lines = [row[1] for row in (result or [])]
    return {"ok": True, "text": "\n".join(lines), "lines": lines}
