"""本地 Key 积分：开关、单价、预检、扣费与退费。

仅作用于「本地发布并管理的 API Key」（user.source == "key" 且 user.id 非空）：
- 云端设备令牌（device）、本机匿名（anonymous）、管理调试（admin）、社区任务（community）一律不计；
- 云端账号积分体系独立，这里完全不读写云端，也不向云端上报本地 Key 余额；
- 全局开关 `key_credit_enabled` 默认关闭，且单个 Key 需显式开启「积分限制」(`credit_limited`)：
  只有两者同时开启时，该 Key 才做积分余额校验与扣费；不限额账户永不被积分余额约束。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.errors import AppError
from app.services import runtime_config, store


def enabled() -> bool:
    return bool(runtime_config.get("key_credit_enabled"))


def cost() -> int:
    try:
        return max(0, int(runtime_config.get("key_credit_cost") or 0))
    except (TypeError, ValueError):
        return 0


def applies(user: Optional[Dict[str, Any]]) -> bool:
    """仅对开启「积分限制」的本地 API Key 计费；不限额账户不受积分余额约束。"""
    if not isinstance(user, dict):
        return False
    if user.get("source") != "key":
        return False
    if user.get("id") is None:
        return False
    return bool(user.get("credit_limited"))


def precheck(user: Dict[str, Any]) -> None:
    """调用前校验余额：开关开启时，余额不足（含为 0）直接拒绝。"""
    if not enabled() or not applies(user):
        return
    uid = int(user["id"])
    unit = cost()
    detail = store.get_user(uid)
    if detail is None:
        raise AppError("API Key 用户不存在或已被删除", 403, "UNAUTHORIZED")
    balance = int(detail.get("credits") or 0)
    user["credits"] = balance
    if unit > 0 and balance < unit:
        raise AppError(
            f"Key 积分不足：当前余额 {balance}，本次调用需 {unit}。请在模型侧管理后台充值后重试",
            402,
            "INSUFFICIENT_CREDITS",
            {"balance": balance, "required": unit},
        )
    if unit == 0 and balance <= 0:
        raise AppError(
            "Key 积分余额为 0，已停止调用。请在模型侧管理后台充值后重试",
            402,
            "INSUFFICIENT_CREDITS",
            {"balance": balance, "required": unit},
        )


def consume(user: Dict[str, Any], *, note: str = "", ref: str = "") -> Optional[int]:
    """成功后扣减一次积分；不计费场景或余额被并发耗尽时返回 None。"""
    if not enabled() or not applies(user):
        return None
    unit = cost()
    if unit <= 0:
        return None
    balance = store.consume_credits(int(user["id"]), unit, note=note, ref=ref)
    if balance is not None:
        user["credits"] = balance
    return balance


def refund(user: Dict[str, Any], amount: int, *, note: str = "", ref: str = "") -> None:
    """预扣后执行失败/取消时退回积分（即使期间关闭了积分限制也必须退）。"""
    if (
        amount <= 0
        or not isinstance(user, dict)
        or user.get("source") != "key"
        or user.get("id") is None
    ):
        return
    updated = store.topup_credits(
        int(user["id"]),
        int(amount),
        operator="system",
        note=note or "调用失败退积分",
        kind="refund",
        ref=ref,
    )
    if updated is not None:
        user["credits"] = int(updated.get("credits") or 0)
