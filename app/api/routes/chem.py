"""RSIP v1 化学工具路由（parse / depict / descriptors；OCR 由云端/前端处理，不在模型服务）"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.deps import require_api_user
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


