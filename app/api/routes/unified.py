"""唯一对外接口：POST /（统一入口，所有服务通过 action 参数区分）。

/v1/* 保留为内部兼容路径，不再作为对外多接口暴露；统一入口与兼容路径
共用同一套鉴权、参数校验、作业队列与返回信封，行为完全一致。
"""
from __future__ import annotations

import inspect
from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.api.routes import chem, health, jobs, models
from app.errors import AppError

router = APIRouter(tags=["unified"])

# action -> (是否需要请求体, 处理函数)
_GET_ACTIONS = {
    "health": health.health,
    "models": models.list_models,
    "models/available": models.list_available_models,
    "hardware": models.hardware_recommendations,
    "me": jobs.me,
}
_INFER_MODES = ("predict", "search", "feasibility", "forward")
_CHEM_ACTIONS = {
    "chem/parse": (chem.ParseBody, chem.parse),
    "chem/depict": (chem.DepictBody, chem.depict),
    "chem/descriptors": (chem.DescriptorsBody, chem.calc_descriptors),
}


async def _invoke(fn, *args, **kwargs) -> Any:
    res = fn(*args, **kwargs)
    if inspect.isawaitable(res):
        res = await res
    return res


def _job_id(body: Dict[str, Any]) -> str:
    jid = str(body.get("job_id") or "").strip()
    if not jid:
        raise AppError("缺少 job_id", 400, "MISSING_JOB_ID")
    return jid


@router.post("/", summary="统一服务入口（通过 action 参数选择服务）")
async def unified_entry(request: Request) -> Any:
    """唯一对外接口：所有推理、作业、模型、硬件与化学服务均走 `POST /`。

    请求体统一为 JSON 对象：`{"action": "...", ...}`。
    - `action=infer`（默认，可省略）：`mode` 选择 predict / search / feasibility / forward，
      参数与 `/v1/infer` 完全一致，返回统一信封。
    - `action=models/available` / `models` / `hardware` / `health` / `me`：查询服务状态。
    - `action=jobs`：提交异步作业；`action=job` / `job/cancel` / `job/events`：作业查询、取消与 SSE。
    - `action=chem/parse` / `chem/depict` / `chem/descriptors`：化学工具。
    """
    ctype = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in ctype:
        raise AppError("模型服务不处理图片上传；OCR 由云端/前端处理", 400, "BAD_CONTENT_TYPE")

    try:
        body = await request.json()
    except Exception as exc:  # noqa: BLE001
        raise AppError("请求体必须为合法 JSON 对象", 400, "BAD_BODY") from exc
    if not isinstance(body, dict):
        raise AppError("请求体必须为 JSON 对象", 400, "BAD_BODY")

    action = str(body.get("action") or body.get("mode") or "").strip().lower()
    if action in ("infer", ""):
        # 不传 action/mode 时由 infer_mode 按参数自动判定 predict/search/feasibility/forward
        return jobs.infer_sync(body, request)

    if action in _INFER_MODES:
        payload = dict(body)
        payload["mode"] = action
        return jobs.infer_sync(payload, request)

    if action in _GET_ACTIONS:
        return await _invoke(_GET_ACTIONS[action], request)

    if action == "jobs":
        payload = dict(body)
        kind = str(payload.get("kind") or payload.get("mode") or "").strip()
        params = payload.get("params")
        if not isinstance(params, dict):
            params = {k: v for k, v in payload.items() if k not in ("action", "kind", "mode", "model", "client_request_id")}
        try:
            parsed = jobs.JobSubmitBody(
                kind=kind,
                params=params,
                model=payload.get("model"),
                client_request_id=payload.get("client_request_id"),
            )
        except ValidationError as exc:
            raise AppError(f"异步作业参数不合法：{exc.errors()[0]['msg']}", 400, "BAD_PARAM") from exc
        return jobs.submit_job(parsed, request)

    if action == "job":
        return jobs.get_job(_job_id(body), request)
    if action == "job/cancel":
        return jobs.cancel_job(_job_id(body), request)
    if action == "job/events":
        res = jobs.job_events(_job_id(body), request)
        if isinstance(res, StreamingResponse):
            return res
        return await _invoke(lambda: res)

    if action in _CHEM_ACTIONS:
        model_cls, fn = _CHEM_ACTIONS[action]
        try:
            parsed = model_cls.model_validate(body)
        except ValidationError as exc:
            raise AppError(f"化学工具参数不合法：{exc.errors()[0]['msg']}", 400, "BAD_PARAM") from exc
        return await _invoke(fn, parsed, request)

    raise AppError(
        "不支持的 action：" + action + "（支持 infer / predict / search / feasibility / forward / "
        "models/available / models / hardware / health / me / jobs / job / job/cancel / job/events / "
        "chem/parse / chem/depict / chem/descriptors）",
        400,
        "BAD_ACTION",
    )
