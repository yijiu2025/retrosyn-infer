"""RSIP v1 作业路由（predict / search）。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import job_manager

router = APIRouter(prefix="/v1", tags=["jobs"])


class JobSubmitBody(BaseModel):
    kind: str
    params: dict
    client_request_id: Optional[str] = None


@router.post("/jobs")
async def submit_job(body: JobSubmitBody) -> dict:
    """提交 predict/search 作业。"""
    if body.kind not in ("predict", "search"):
        raise HTTPException(status_code=400, detail="kind 仅支持 predict/search")
    return job_manager.submit(body.kind, body.params, body.client_request_id)


@router.get("/jobs/{job_id}")
async def get_job(job_id: str) -> dict:
    """查询作业状态/进度/结果。"""
    job = job_manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    return job


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict:
    """取消作业。"""
    job = job_manager.cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="作业不存在")
    return {"ok": True, "status": job.get("status")}
