"""快速加载 Lightning 推理权重：剥离优化器状态 + mmap。

训练保存的 `*.ckpt` 同时包含 `state_dict` 和 `optimizer_states` 等推理完全不需要的
大对象（pistachio 的 template_localization：3.87 GB 中 1.32 GB 是优化器状态；
smiles_transformer：0.80 GB 中 0.53 GB 是优化器状态）。而且 Lightning 的
`load_from_checkpoint` 走的是 `torch.load(path, map_location=...)`，没有 `mmap`
和 `weights_only`，会把整份文件（包括优化器状态）一次性反序列化进内存。

这里提供一个轻量替代：
- 首次加载时把 checkpoint 里真正需要的 `state_dict` 与 `hyper_parameters`
  另存为 `<ckpt>.infer.pt`（纯 dict + tensor，`weights_only=True` 可读）；
- 之后加载直接用 `torch.load(..., weights_only=True, mmap=True)`，按页读取权重，
  不再读优化器状态；再按 Lightning 相同的规则构造模型并 `load_state_dict`。

原始 `*.ckpt` 保持不变，作为唯一可信来源；`*.infer.pt` 只是可再生的派生缓存，
当原 ckpt 更新（mtime / size 变化）时自动重建。
"""
from __future__ import annotations

import inspect
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Type

_SLIM_SUFFIX = ".infer.pt"


def slim_path(ckpt_path: str | os.PathLike) -> Path:
    return Path(str(ckpt_path) + _SLIM_SUFFIX)


def _is_fresh(slim: Path, src: Path) -> bool:
    try:
        if not slim.is_file() or slim.stat().st_size <= 0:
            return False
        s_src, s_dst = src.stat(), slim.stat()
        return s_dst.st_mtime_ns >= s_src.st_mtime_ns
    except OSError:
        return False


def build_inference_checkpoint(ckpt_path: str | os.PathLike, verbose: bool = True) -> Path:
    """把完整 Lightning ckpt 瘦身为只含 state_dict + hyper_parameters 的文件。"""
    import torch

    src = Path(ckpt_path)
    dst = slim_path(src)
    if _is_fresh(dst, src):
        return dst

    if verbose:
        print(f"[ckpt] 首次转换推理权重：{src.name} → {dst.name}", flush=True)
    ck = torch.load(src, map_location="cpu", weights_only=False)
    payload: Dict[str, Any] = {
        "state_dict": dict(ck.get("state_dict") or {}),
        "hyper_parameters": dict(ck.get("hyper_parameters") or {}),
    }
    del ck

    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(dst.parent), suffix=".tmp")
    os.close(fd)
    try:
        torch.save(payload, tmp)
        os.replace(tmp, dst)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if verbose:
        print(f"[ckpt] 转换完成：{dst.name}（{dst.stat().st_size / 1e6:.0f} MB）", flush=True)
    return dst


def load_inference_model(
    cls: Type[Any],
    ckpt_path: str | os.PathLike,
    *,
    strict: bool = True,
    **cls_kwargs_new: Any,
) -> Any:
    """等价于 `cls.load_from_checkpoint(ckpt_path, **cls_kwargs_new)`，但不读优化器状态。

    构造模型时与 Lightning `_load_state` 一致：checkpoint 里保存的
    hyper_parameters 作为构造参数；若用户显式传入额外参数（如 vocab_path），
    覆盖同名 hparam。类构造函数接受 `**kwargs` 时不过滤参数名，否则只保留签名里的。
    """
    import torch

    src = Path(ckpt_path)
    try:
        slim = build_inference_checkpoint(src)
        # 注意：torch 2.2 的 mmap=True 只接受字符串路径（Path 对象会报 ValueError）
        ck = torch.load(str(slim), map_location="cpu", weights_only=True, mmap=True)
    except Exception as exc:  # noqa: BLE001 - 派生缓存异常时回退原生 Lightning 加载
        print(f"[ckpt] 快速加载失败（{type(exc).__name__}: {exc}），回退 Lightning 原生加载", flush=True)
        return cls.load_from_checkpoint(str(src), **cls_kwargs_new)

    hparams = dict(ck.get("hyper_parameters") or {})
    state_dict = ck.get("state_dict") or {}

    sig = inspect.signature(cls.__init__)
    params = sig.parameters
    has_varkw = any(p.kind == p.VAR_KEYWORD for p in params.values())
    kwargs = dict(hparams)
    kwargs.update(cls_kwargs_new)
    if not has_varkw:
        kwargs = {k: v for k, v in kwargs.items() if k in params and k != "self"}

    model = cls(**kwargs)
    # Lightning 在把 ckpt 交给 on_load_checkpoint 之后调用 load_state_dict；推理用模型无自定义 hook。
    model.load_state_dict(state_dict, strict=strict)
    del state_dict, ck
    return model
