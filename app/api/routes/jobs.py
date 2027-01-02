"""RSIP v1 推理路由：统一入口 /v1/infer、兼容别名 /v1/predict、/v1/search、
异步作业 /v1/jobs 与 SSE 进度流 /v1/jobs/{id}/events。
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Dict, Optional

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.deps import quota_precheck, require_api_user
from app.errors import AppError
from app.schemas.infer import infer_mode, normalize_params
from app.services import access, job_manager, key_credits, model_manager, runtime_config, store

router = APIRouter(prefix="/v1", tags=["inference"])


def _str(body: Dict[str, Any], key: str, default: str = "") -> str:
    value = body.get(key, default)
    return str(value).strip() if value is not None else default


def _run_sync(
    kind: str,
    params: Dict[str, Any],
    model: Optional[str],
    user: Dict[str, Any],
    client_request_id: Optional[str],
) -> Dict[str, Any]:
    """同步执行并提交到作业队列；返回统一信封。"""
    quota_precheck(user)
    key_credits.precheck(user)
    started = time.time()
    job = job_manager.jobs.submit(
        kind,
        params,
        model=model,
        source="sync",
        user=user,
        client_request_id=client_request_id,
        wait=True,
    )
    # 等待时长：懒加载模型需要额外时间；search 为 time_limit + 余量
    if kind == "search":
        try:
            wait_s = min(float(params.get("time_limit") or 120), 600.0) + 420.0
        except (TypeError, ValueError):
            wait_s = 540.0
    else:
        wait_s = 420.0
    job = job_manager.jobs.wait(job, timeout=wait_s)
    elapsed_ms = round((time.time() - started) * 1000.0, 1)
    if job.status != "done":
        if job.status in ("queued", "running"):
            job_manager.jobs.cancel(job.job_id)
            err = AppError(f"请求超时（>{int(wait_s)}s），作业 {job.job_id[:8]} 已取消", 504, "TIMEOUT")
            err.detail = {"job_id": job.job_id}
            raise err
        err = AppError(
            job.error or "执行失败",
            503 if job.status == "failed" else 400,
            job.error_code or "JOB_FAILED",
        )
        err.detail = {
            "job_id": job.job_id,
            "status": job.status,
            "available_models": access.local_models(),
            "lazy_models": access.lazy_models(),
        }
        raise err
    # Key 积分只在调用成功后扣一次：失败/超时/取消不扣费
    credit_balance = key_credits.consume(user, note=f"{kind} {job.job_id[:8]}", ref=job.job_id)
    result = job.result
    if kind == "predict":
        body: Any = {"model": job.model, "reactions": (result or {}).get("reactions", [])}
    elif isinstance(result, dict):
        body = dict(result)
        body["model"] = job.model
    else:
        body = {"model": job.model, "result": result}
    slot = model_manager.manager.slots.get(job.model)
    load_seconds = round(float(slot.load_seconds), 1) if slot else 0.0
    queue_ms = round(max(0.0, (job.started_at - job.created_at)) * 1000.0, 1) if job.started_at else 0.0
    return {
        "ok": True,
        "mode": kind,
        "model": job.model,
        "job_id": job.job_id,
        "elapsed_ms": elapsed_ms,
        "call_ms": elapsed_ms,
        "queue_ms": queue_ms,
        "load_seconds": load_seconds,
        "result": body,
        "credits": credit_balance,
    }


def _compat_predict(env: Dict[str, Any]) -> Dict[str, Any]:
    """兼容旧 /v1/predict 返回形状（无 mode / result 信封）。"""
    return {
        "ok": True,
        "model": env["model"],
        "reactions": (env["result"] or {}).get("reactions", []),
        "job_id": env["job_id"],
        "elapsed_ms": env["elapsed_ms"],
    }


def _compat_search(env: Dict[str, Any]) -> Dict[str, Any]:
    """兼容旧 /v1/search 返回形状（结果字段平铺在顶层）。"""
    out: Dict[str, Any] = {"ok": True, "job_id": env["job_id"], "elapsed_ms": env["elapsed_ms"]}
    if isinstance(env["result"], dict):
        out.update(env["result"])
        out["model"] = env["model"]
    else:
        out["result"] = env["result"]
        out["model"] = env["model"]
    return out


@router.post("/infer")
def infer_sync(body: Dict[str, Any], request: Request) -> dict:
    """统一推理入口：单步 / 多步 / 正向预测 / 路线可行性共用同一 API，用 mode 与参数区分。

    请求体：`{model?, mode?: "predict"|"search"|"feasibility"|"forward", ...}`
    先调 `GET /v1/models/available` 获取可用模型，再用 `model` 参数选择其中之一；
    开启懒加载时未启动但可运行模型会在入队后自动加载，关闭时未启动模型直接报错。
    不传 `mode` 时按参数自动判定（steps → feasibility；仅 reactants → forward；
    reactants + smiles → feasibility；带搜索参数 → search；否则 predict）。
    返回统一信封：`{ok, mode, model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result}`。
    """
    user = require_api_user(request)
    mode = infer_mode(body)
    params, model, client_request_id = normalize_params(mode, body)
    return _run_sync(mode, params, model, user, client_request_id)


@router.post("/predict")
def predict_sync(body: Dict[str, Any], request: Request) -> dict:
    """同步单步逆合成预测（兼容别名，等价于 `/v1/infer` 的 `mode="predict"`）。

    请求体：`{model?, smiles, num_results?}` → `{ok, model, reactions[], job_id, elapsed_ms}`
    """
    user = require_api_user(request)
    params, model, client_request_id = normalize_params("predict", body)
    return _compat_predict(_run_sync("predict", params, model, user, client_request_id))


@router.post("/search")
def search_sync(body: Dict[str, Any], request: Request) -> dict:
    """同步多步路线搜索（兼容别名，等价于 `/v1/infer` 的 `mode="search"`）。"""
    user = require_api_user(request)
    params, model, client_request_id = normalize_params("search", body)
    return _compat_search(_run_sync("search", params, model, user, client_request_id))


@router.post("/forward")
def forward_sync(body: Dict[str, Any], request: Request) -> dict:
    """独立正向预测（等价于 `/v1/infer` 的 `mode="forward"`）。

    请求体：`{reactants: "A.B" | ["A", "B"], top_k?: 5, product?: "目标产物SMILES"}`
    返回 `result.products: [{smiles, probability}]`；传 `product` 时附带
    `matched` / `score` / `status` 命中校验。
    """
    user = require_api_user(request)
    params, model, client_request_id = normalize_params("forward", body)
    return _run_sync("forward", params, model, user, client_request_id)


@router.get("/me")
def me(request: Request) -> dict:
    """当前 Key 归属与用量。"""
    user = require_api_user(request)
    if user.get("id") is None:
        return {
            "ok": True,
            "user": {"id": None, "name": user.get("name"), "role": user.get("role"), "source": user.get("source")},
            "quota": {"daily": 0, "today": 0, "unlimited": True},
            "credits": {"enabled": False, "balance": None, "cost": 0},
            "usage": store.usage_totals_for_period("today"),
        }
    detail = store.get_user(int(user["id"]))
    return {
        "ok": True,
        "user": {
            "id": detail["id"],
            "name": detail["name"],
            "role": detail["role"],
            "key_prefix": detail["keyPrefix"],
            "key_hint": detail["keyHint"],
            "disabled": detail["disabled"],
            "created_at": detail["createdAt"],
            "last_used_at": detail["lastUsedAt"],
        },
        "quota": {
            "daily": detail["quotaDaily"],
            "today": detail["todayCount"],
            "unlimited": not detail["quotaDaily"],
        },
        "credits": {
            "enabled": key_credits.enabled() and bool(detail.get("creditLimited")),
            "limited": bool(detail.get("creditLimited")),
            "balance": int(detail.get("credits") or 0),
            "cost": key_credits.cost(),
        },
        "usage": {
            "today_count": detail["todayCount"],
            "today_done": detail["todayDone"],
            "total_count": detail["totalCount"],
            "total_done": detail["totalDone"],
        },
    }


# ---------------------------------------------------------------------------
# 异步作业
# ---------------------------------------------------------------------------
class JobSubmitBody(BaseModel):
    kind: str
    params: dict = {}
    model: Optional[str] = None
    client_request_id: Optional[str] = None


@router.post("/jobs")
def submit_job(body: JobSubmitBody, request: Request) -> dict:
    """提交 predict/search/feasibility/forward 异步作业。

    请求体：`{kind:"predict"|"search"|"feasibility"|"forward", params:{...}, model?, client_request_id?}`。
    兼容 CoreFlow：`model` 也可放在 `params.model`。
    """
    user = require_api_user(request)
    quota_precheck(user)
    key_credits.precheck(user)
    if body.kind not in ("predict", "search", "feasibility", "forward"):
        raise AppError("kind 仅支持 predict / search / feasibility / forward", 400, "BAD_KIND")
    job = job_manager.jobs.submit(
        body.kind,
        body.params,
        model=body.model,
        source="api",
        user=user,
        client_request_id=body.client_request_id,
    )
    # 异步作业：提交即预扣（防止并发提交刷爆余额），失败/取消时在 job_manager 内退费
    charged = key_credits.consume(user, note=f"{body.kind} {job.job_id[:8]}", ref=job.job_id)
    if charged is not None:
        job.credit_charged = key_credits.cost()
    elif key_credits.enabled() and key_credits.applies(user) and key_credits.cost() > 0:
        # 并发下余额被其他请求抢先用完：撤销已入队的作业，避免不扣费白执行
        job_manager.jobs.cancel(job.job_id)
        raise AppError(
            f"Key 积分不足：余额已被并发请求用完，本次调用需 {key_credits.cost()}。请充值后重试",
            402,
            "INSUFFICIENT_CREDITS",
        )
    return {
        "ok": True,
        "job_id": job.job_id,
        "status": job.status,
        "model": job.model,
        "kind": job.kind,
    }


def _sse(event: str, event_id: int, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"id: {event_id}\nevent: {event}\ndata: {payload}\n\n"


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request):
    """SSE 作业进度流（单点对多点，单向推送，比 WebSocket 轻量）。

    事件：`snapshot` / `progress` / `log` / `done` / `failed` / `cancelled`。
    支持 `Last-Event-ID` 请求头（或 `?last_event_id=`）断点续传：重连时收到
    当前完整快照，随后只推状态变化，终态事件发完即关闭连接。
    """
    require_api_user(request)
    job = job_manager.jobs.get(job_id)
    if job is None:
        raise AppError("作业不存在或已过期", 404, "JOB_NOT_FOUND")
    raw_last = request.headers.get("last-event-id") or request.query_params.get("last_event_id") or ""
    try:
        last_id = int(raw_last)
    except (TypeError, ValueError):
        last_id = -1

    async def _stream():
        seq = last_id
        last_sig = None
        seen_logs = 0
        deadline = time.time() + 900.0
        try:
            while time.time() < deadline:
                # 🔴 不要在这里 `await request.is_disconnected()`：Starlette 的实现会
                #    挂起等待下一条 ASGI 消息（GET 无 body 时就是 http.disconnect），
                #    于是首帧之后直接卡死到连接超时。客户端断开时 uvicorn 会取消
                #    StreamingResponse 的生成器（CancelledError），由下面的 except 收尾。
                snap = job.snapshot()
                status = snap["status"]
                progress = snap["progress"]
                logs = snap["logs"]
                sig = (status, progress.get("phase"), progress.get("percent"), len(logs))
                terminal = status in ("done", "failed", "cancelled")

                if seq == last_id:
                    # 首帧（含重连）总是完整快照
                    seq += 1
                    yield _sse("snapshot", seq, snap)
                    last_sig = sig
                    seen_logs = len(logs)
                    if terminal:
                        seq += 1
                        yield _sse(status, seq, snap)
                        return
                elif sig != last_sig and not terminal:
                    seq += 1
                    if len(logs) > seen_logs:
                        yield _sse("progress", seq, {"status": status, "progress": progress, "logs": logs[-5:]})
                    else:
                        yield _sse("progress", seq, {"status": status, "progress": progress})
                    last_sig = sig
                    seen_logs = len(logs)

                if terminal:
                    seq += 1
                    yield _sse(status, seq, snap)
                    return
                await asyncio.sleep(0.4)
        except asyncio.CancelledError:
            return

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/jobs/{job_id}")
def get_job(job_id: str, request: Request) -> dict:
    """查询作业状态 / 进度 / 结果 / 错误。"""
    require_api_user(request)
    job = job_manager.jobs.get(job_id)
    if job is None:
        raise AppError("作业不存在或已过期", 404, "JOB_NOT_FOUND")
    return job.snapshot()


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    """取消作业。"""
    require_api_user(request)
    job = job_manager.jobs.cancel(job_id)
    if job is None:
        raise AppError("作业不存在或已过期", 404, "JOB_NOT_FOUND")
    return {"ok": True, "job_id": job.job_id, "status": job.status}
