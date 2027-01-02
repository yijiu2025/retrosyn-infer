"""SQLite 存储层：用量事件 / API Key 用户 / 运行时配置 / 系统事件。

单文件 `data/infer.sqlite3`，线程安全（每次操作短连接 + 全局写锁），无第三方依赖。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app import config

_DB_PATH: Optional[Path] = None
_WRITE_LOCK = threading.RLock()
_INITIALIZED = False

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    day TEXT NOT NULL,
    hour INTEGER NOT NULL,
    user_id INTEGER,
    user_name TEXT,
    model TEXT,
    kind TEXT,
    source TEXT,
    status TEXT,
    duration_ms REAL,
    queue_ms REAL,
    error TEXT,
    job_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_usage_day ON usage_events(day);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_events(ts);
CREATE INDEX IF NOT EXISTS idx_usage_user ON usage_events(user_id);
CREATE INDEX IF NOT EXISTS idx_usage_user_day ON usage_events(user_id, day);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    key_hash TEXT NOT NULL,
    key_prefix TEXT NOT NULL DEFAULT '',
    key_hint TEXT NOT NULL DEFAULT '',
    quota_daily INTEGER NOT NULL DEFAULT 0,
    credits INTEGER NOT NULL DEFAULT 0,
    credit_limited INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_used_at REAL,
    rotate_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_users_disabled ON users(disabled);
CREATE INDEX IF NOT EXISTS idx_users_credit_limited ON users(credit_limited);

-- Key 积分流水（本地独立账本，与云端积分体系互不相通）
CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user_id INTEGER NOT NULL,
    delta INTEGER NOT NULL,
    balance_after INTEGER NOT NULL,
    kind TEXT NOT NULL,
    operator TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_credit_ledger_user ON credit_ledger(user_id);
CREATE INDEX IF NOT EXISTS idx_credit_ledger_ts ON credit_ledger(ts);
CREATE INDEX IF NOT EXISTS idx_credit_ledger_kind_user ON credit_ledger(kind, user_id, delta);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    level TEXT NOT NULL,
    source TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""


def db_path() -> Path:
    global _DB_PATH
    if _DB_PATH is None:
        _DB_PATH = config.data_dir() / "infer.sqlite3"
    return _DB_PATH


def _connect() -> sqlite3.Connection:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> None:
    global _INITIALIZED
    if _INITIALIZED:
        return
    with _WRITE_LOCK:
        conn = _connect()
        try:
            # WAL 模式持久化在数据库文件中，只需初始化时设置一次，避免每次连接都加磁盘锁
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            _migrate_locked(conn)
            conn.commit()
        finally:
            conn.close()
        _INITIALIZED = True


def _migrate_locked(conn: sqlite3.Connection) -> None:
    """旧库增量迁移：CREATE TABLE IF NOT EXISTS 不会给已存在的表补列。"""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "credits" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN credits INTEGER NOT NULL DEFAULT 0")
    if "credit_limited" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN credit_limited INTEGER NOT NULL DEFAULT 0")


def _now_parts(ts: Optional[float] = None) -> Tuple[float, str, int]:
    ts = time.time() if ts is None else ts
    local = datetime.fromtimestamp(ts)
    return ts, local.strftime("%Y-%m-%d"), local.hour


def _hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _mask_key(key: str) -> Tuple[str, str]:
    """返回 (前缀, 掩码提示)，例如 ('sk-rs-a1b2c3d4', 'sk-rs-a1b2…9f3c')。"""
    prefix = key[:12]
    hint = key[:12] + "…" + key[-4:] if len(key) > 18 else prefix + "…"
    return prefix, hint


# ---------------------------------------------------------------------------
# kv
# ---------------------------------------------------------------------------
def kv_get(key: str, default: Any = None) -> Any:
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default
    finally:
        conn.close()


def kv_set(key: str, value: Any) -> None:
    init_db()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
            conn.commit()
        finally:
            conn.close()


def kv_delete(key: str) -> None:
    init_db()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM kv WHERE key = ?", (key,))
            conn.commit()
        finally:
            conn.close()


def kv_all() -> Dict[str, Any]:
    init_db()
    conn = _connect()
    try:
        return {row["key"]: json.loads(row["value"]) for row in conn.execute("SELECT key, value FROM kv")}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# usage_events
# ---------------------------------------------------------------------------
_LAST_USAGE_PRUNE = 0.0


def _prune_usage_locked(conn: sqlite3.Connection, now: float) -> None:
    """模型服务只提供算力：用量明细按 TTL + 行数上限滚动清理，不随调用无限积累。"""
    global _LAST_USAGE_PRUNE
    if now - _LAST_USAGE_PRUNE < 600:
        return
    _LAST_USAGE_PRUNE = now
    try:
        ttl_days = max(1, config.env_int("RETROSIN_USAGE_TTL_DAYS", 30))
        max_rows = max(1000, config.env_int("RETROSIN_USAGE_MAX_ROWS", 100000))
        conn.execute("DELETE FROM usage_events WHERE ts < ?", (now - ttl_days * 86400,))
        conn.execute(
            "DELETE FROM usage_events WHERE id NOT IN (SELECT id FROM usage_events ORDER BY id DESC LIMIT ?)",
            (max_rows,),
        )
    except Exception:  # noqa: BLE001
        pass


def record_usage(
    *,
    model: str,
    kind: str,
    source: str,
    status: str,
    duration_ms: float,
    queue_ms: float = 0.0,
    error: Optional[str] = None,
    job_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
) -> None:
    init_db()
    ts, day, hour = _now_parts()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                """INSERT INTO usage_events(ts, day, hour, user_id, user_name, model, kind, source, status, duration_ms, queue_ms, error, job_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    ts,
                    day,
                    hour,
                    (user or {}).get("id"),
                    (user or {}).get("name"),
                    model or "",
                    kind,
                    source,
                    status,
                    float(duration_ms),
                    float(queue_ms),
                    (error or "")[:500] if error else None,
                    job_id,
                ),
            )
            _prune_usage_locked(conn, ts)
            conn.commit()
        finally:
            conn.close()


def _range_seconds(period: str) -> Tuple[float, int]:
    now = time.time()
    if period == "7d":
        return now - 7 * 86400, 7
    if period == "30d":
        return now - 30 * 86400, 30
    if period == "hour":
        return now - 3600, 1
    return now - 86400, 1


def _percentile(values: Iterable[float], pct: float) -> float:
    data = sorted(v for v in values if v is not None)
    if not data:
        return 0.0
    k = max(0, min(len(data) - 1, int(round((pct / 100.0) * (len(data) - 1)))))
    return round(data[k], 1)


def usage_fingerprint_today() -> Tuple[int, float, float]:
    """今日用量的低成本指纹（单条聚合 SQL，供 SSE 视图时钟判定是否变化）：(次数, 总耗时 ms, 最近写入 ts)。"""
    init_db()
    since, _days = _range_seconds("today")
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(duration_ms), 0) AS d, COALESCE(MAX(ts), 0) AS m "
            "FROM usage_events WHERE ts >= ?",
            (since,),
        ).fetchone()
    finally:
        conn.close()
    return (
        int(row["c"] or 0),
        round(float(row["d"] or 0.0), 1),
        round(float(row["m"] or 0.0), 3),
    )


def usage_summary(period: str = "today") -> Dict[str, Any]:
    """用量分析聚合：总览 + 每日 + 按模型/类型/来源/小时/用户。"""
    init_db()
    since, _days = _range_seconds(period)
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM usage_events WHERE ts >= ? ORDER BY ts ASC", (since,)).fetchall()
        total_all = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"]
    finally:
        conn.close()

    total = len(rows)
    done = sum(1 for r in rows if r["status"] == "done")
    failed = sum(1 for r in rows if r["status"] == "failed")
    cancelled = sum(1 for r in rows if r["status"] == "cancelled")
    durations = [r["duration_ms"] for r in rows if r["duration_ms"] is not None]
    queues = [r["queue_ms"] for r in rows if r["queue_ms"] is not None]

    # 每日趋势：固定展示近 7 日（30d 周期展示近 30 日），避免短周期只有一根孤立的柱子
    from datetime import date, timedelta

    today = date.today()
    trend_days = 30 if period == "30d" else 7
    trend_since, _ = _range_seconds("30d" if period == "30d" else "7d")
    daily: Dict[str, Dict[str, Any]] = {}
    for i in range(trend_days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        daily[d] = {"day": d, "count": 0, "done": 0, "failed": 0, "duration_ms": 0.0}
    conn = _connect()
    try:
        trend_rows = conn.execute("SELECT * FROM usage_events WHERE ts >= ? ORDER BY ts ASC", (trend_since,)).fetchall()
    finally:
        conn.close()
    for r in trend_rows:
        entry = daily.setdefault(r["day"], {"day": r["day"], "count": 0, "done": 0, "failed": 0, "duration_ms": 0.0})
        entry["count"] += 1
        if r["status"] == "done":
            entry["done"] += 1
        elif r["status"] == "failed":
            entry["failed"] += 1
        entry["duration_ms"] += float(r["duration_ms"] or 0)
    daily_list = []
    for entry in sorted(daily.values(), key=lambda x: x["day"]):
        avg = round(entry["duration_ms"] / entry["count"], 1) if entry["count"] else 0.0
        daily_list.append({**entry, "avg_ms": avg, "duration_ms": round(entry["duration_ms"], 1)})

    def _group(field: str) -> List[Dict[str, Any]]:
        buckets: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            key = r[field] or ("未指定" if field == "model" else "unknown")
            b = buckets.setdefault(key, {"key": key, "count": 0, "done": 0, "failed": 0, "duration_sum": 0.0})
            b["count"] += 1
            if r["status"] == "done":
                b["done"] += 1
            elif r["status"] == "failed":
                b["failed"] += 1
            b["duration_sum"] += float(r["duration_ms"] or 0)
        out = []
        for b in sorted(buckets.values(), key=lambda x: -x["count"]):
            out.append(
                {
                    "key": b["key"],
                    "count": b["count"],
                    "done": b["done"],
                    "failed": b["failed"],
                    "success_rate": round(b["done"] / b["count"], 4) if b["count"] else 0.0,
                    "avg_ms": round(b["duration_sum"] / b["count"], 1) if b["count"] else 0.0,
                    "share": round(b["count"] / total, 4) if total else 0.0,
                }
            )
        return out

    by_hour = [0] * 24
    for r in rows:
        h = int(r["hour"] or 0)
        if 0 <= h < 24:
            by_hour[h] += 1

    by_user: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        name = r["user_name"] or "local"
        b = by_user.setdefault(name, {"key": name, "count": 0, "done": 0, "failed": 0, "duration_sum": 0.0, "user_id": r["user_id"]})
        b["count"] += 1
        if r["status"] == "done":
            b["done"] += 1
        elif r["status"] == "failed":
            b["failed"] += 1
        b["duration_sum"] += float(r["duration_ms"] or 0)
    users_out = []
    for b in sorted(by_user.values(), key=lambda x: -x["count"]):
        users_out.append(
            {
                "key": b["key"],
                "user_id": b["user_id"],
                "count": b["count"],
                "done": b["done"],
                "failed": b["failed"],
                "avg_ms": round(b["duration_sum"] / b["count"], 1) if b["count"] else 0.0,
                "share": round(b["count"] / total, 4) if total else 0.0,
            }
        )

    recent = []
    for r in reversed(rows[-30:]):
        recent.append(
            {
                "ts": r["ts"],
                "user": r["user_name"] or "local",
                "model": r["model"],
                "kind": r["kind"],
                "source": r["source"],
                "status": r["status"],
                "duration_ms": round(float(r["duration_ms"] or 0), 1),
                "error": r["error"],
                "job_id": r["job_id"],
            }
        )

    return {
        "period": period,
        "totals": {
            "total": total,
            "done": done,
            "failed": failed,
            "cancelled": cancelled,
            "success_rate": round(done / total, 4) if total else 0.0,
            "avg_ms": round(sum(durations) / len(durations), 1) if durations else 0.0,
            "p95_ms": _percentile(durations, 95),
            "avg_queue_ms": round(sum(queues) / len(queues), 1) if queues else 0.0,
            "all_time": total_all,
        },
        "daily": daily_list,
        "daily_days": trend_days,
        "by_model": _group("model"),
        "by_kind": _group("kind"),
        "by_source": _group("source"),
        "by_status": _group("status"),
        "by_hour": by_hour,
        "by_user": users_out,
        "recent": recent,
    }


def today_count_for_user(user_id: int) -> int:
    init_db()
    _ts, day, _hour = _now_parts()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM usage_events WHERE user_id = ? AND day = ?", (user_id, day)
        ).fetchone()
        return int(row["c"])
    finally:
        conn.close()


def user_usage_stats(user_id: int) -> Dict[str, Any]:
    init_db()
    _ts, day, _hour = _now_parts()
    conn = _connect()
    try:
        today = conn.execute(
            "SELECT COUNT(*) AS c, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d FROM usage_events WHERE user_id = ? AND day = ?",
            (user_id, day),
        ).fetchone()
        all_time = conn.execute(
            "SELECT COUNT(*) AS c, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d FROM usage_events WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        return {
            "today": int(today["c"] or 0),
            "today_done": int(today["d"] or 0),
            "total": int(all_time["c"] or 0),
            "total_done": int(all_time["d"] or 0),
        }
    finally:
        conn.close()


def usage_totals_for_period(period: str = "today") -> Dict[str, Any]:
    return usage_summary(period)["totals"]


# ---------------------------------------------------------------------------
# users (API keys)
# ---------------------------------------------------------------------------
def _user_public(
    row: sqlite3.Row,
    stats: Optional[Dict[str, Any]] = None,
    credit_total: Optional[int] = None,
) -> Dict[str, Any]:
    data = dict(row)
    if stats is None:
        stats = user_usage_stats(data["id"])
    if credit_total is None:
        credit_total = user_credit_total(data["id"])
    return {
        "id": data["id"],
        "name": data["name"],
        "role": data["role"],
        "keyPrefix": data["key_prefix"],
        "keyHint": data["key_hint"],
        "quotaDaily": data["quota_daily"],
        "creditLimited": bool(data.get("credit_limited")),
        "credits": int(data.get("credits") or 0),
        "creditTotal": int(credit_total),
        "disabled": bool(data["disabled"]),
        "createdAt": data["created_at"],
        "lastUsedAt": data["last_used_at"],
        "rotateCount": data["rotate_count"],
        "todayCount": stats["today"],
        "todayDone": stats["today_done"],
        "totalCount": stats["total"],
        "totalDone": stats["total_done"],
    }


def user_credit_total(user_id: int) -> int:
    """累计充值/赠送积分（只统计 topup 类正向流水，不含调用扣分与失败退费）。"""
    init_db()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT COALESCE(SUM(delta), 0) AS s FROM credit_ledger WHERE user_id = ? AND kind = 'topup' AND delta > 0",
            (int(user_id),),
        ).fetchone()
        return int(row["s"] or 0)
    finally:
        conn.close()


def create_user(
    name: str,
    role: str = "user",
    quota_daily: int = 0,
    credits: int = 0,
    credit_limited: bool = False,
) -> Dict[str, Any]:
    """创建 API Key 用户；返回含明文 key（仅此一次）。

    未开启「积分限制」的 Key 属于不限额账户，禁止预置积分，避免充值后反被积分余额约束。
    """
    init_db()
    credit_limited = bool(credit_limited)
    if int(credits) > 0 and not credit_limited:
        raise ValueError("未开启积分限制的 Key 不能设置初始积分")
    key = "sk-rs-" + secrets.token_hex(16)
    prefix, hint = _mask_key(key)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO users(name, role, key_hash, key_prefix, key_hint, quota_daily, credits, credit_limited, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    name.strip()[:60] or "未命名",
                    role if role in ("user", "admin") else "user",
                    _hash_key(key),
                    prefix,
                    hint,
                    max(0, int(quota_daily)),
                    int(credits),
                    1 if credit_limited else 0,
                    time.time(),
                ),
            )
            if int(credits) != 0:
                _insert_ledger_locked(
                    conn,
                    user_id=int(cur.lastrowid),
                    delta=int(credits),
                    balance_after=int(credits),
                    kind="topup" if int(credits) > 0 else "adjust",
                    operator="admin",
                    note="创建 API Key 时初始积分",
                )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            out = _user_public(row)
            out["key"] = key
            return out
        finally:
            conn.close()


def list_users() -> List[Dict[str, Any]]:
    """批量取用户列表 + 用量/累计积分：3 条聚合查询替代每用户 3 条 N+1 查询。"""
    init_db()
    _ts, day, _hour = _now_parts()
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
        today = {
            r["user_id"]: r
            for r in conn.execute(
                "SELECT user_id, COUNT(*) AS c, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d "
                "FROM usage_events WHERE day = ? GROUP BY user_id",
                (day,),
            )
        }
        total = {
            r["user_id"]: r
            for r in conn.execute(
                "SELECT user_id, COUNT(*) AS c, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d "
                "FROM usage_events GROUP BY user_id"
            )
        }
        credit = {
            r["user_id"]: int(r["s"] or 0)
            for r in conn.execute(
                "SELECT user_id, COALESCE(SUM(delta), 0) AS s FROM credit_ledger "
                "WHERE kind = 'topup' AND delta > 0 GROUP BY user_id"
            )
        }
        out: List[Dict[str, Any]] = []
        for row in rows:
            uid = row["id"]
            t, a = today.get(uid), total.get(uid)
            stats = {
                "today": int(t["c"] or 0) if t else 0,
                "today_done": int(t["d"] or 0) if t else 0,
                "total": int(a["c"] or 0) if a else 0,
                "total_done": int(a["d"] or 0) if a else 0,
            }
            out.append(_user_public(row, stats=stats, credit_total=credit.get(uid, 0)))
        return out
    finally:
        conn.close()


def count_users() -> int:
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"] or 0)
    finally:
        conn.close()


def users_fingerprint() -> Tuple[Any, ...]:
    """用户/积分变更的低成本指纹：单条聚合 SQL，面向万级 Key 不做全量对象构造。"""
    init_db()
    conn = _connect()
    try:
        u = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(MAX(id), 0) AS mid, COALESCE(SUM(disabled), 0) AS d, "
            "COALESCE(SUM(quota_daily), 0) AS q, COALESCE(SUM(credit_limited), 0) AS cl, "
            "COALESCE(SUM(credits), 0) AS cr, COALESCE(MAX(last_used_at), 0) AS lu, "
            "COALESCE(SUM(created_at), 0) AS ca, COALESCE(SUM(rotate_count), 0) AS rc, "
            "COALESCE(SUM(CASE WHEN role = 'admin' THEN 1 ELSE 0 END), 0) AS adm, "
            "COALESCE(SUM(LENGTH(key_hint)), 0) AS kh "
            "FROM users"
        ).fetchone()
        led = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(delta), 0) AS s FROM credit_ledger WHERE kind = 'topup' AND delta > 0"
        ).fetchone()
        # 名称摘要：捕捉同长度改名等任意名称变化，同时不构造用户对象
        names = "\x1f".join((r["name"] or "") for r in conn.execute("SELECT name FROM users ORDER BY id"))
        name_digest = hashlib.sha1(names.encode("utf-8", "replace")).hexdigest()[:16]
        return (
            int(u["c"] or 0), int(u["mid"] or 0), int(u["d"] or 0), int(u["q"] or 0), int(u["cl"] or 0),
            int(u["cr"] or 0), round(float(u["lu"] or 0.0), 3), name_digest, int(u["ca"] or 0),
            int(u["rc"] or 0), int(u["adm"] or 0), int(u["kh"] or 0),
            int(led["c"] or 0), int(led["s"] or 0),
        )
    finally:
        conn.close()


def query_users(
    q: str = "",
    status: str = "all",
    credit: str = "all",
    sort: str = "newest",
    page: int = 1,
    page_size: int = 10,
) -> Dict[str, Any]:
    """Key 管理分页查询：服务端搜索（名称 / 密钥片段 / ID）、筛选、排序与全局统计。

    仅对当前页用户聚合用量与累计充值，避免万级 Key 时全表构造对象；
    全局统计走单独聚合 SQL，保证顶部统计始终反映全量数据。
    """
    init_db()
    _ts, day, _hour = _now_parts()
    q = (q or "").strip()[:120]
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = max(1, min(100, int(page_size or 10)))
    except (TypeError, ValueError):
        page_size = 10

    where: List[str] = []
    params: List[Any] = []
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        clauses = ["name LIKE ? ESCAPE '\\'", "key_hint LIKE ? ESCAPE '\\'", "key_prefix LIKE ? ESCAPE '\\'"]
        params.extend([like, like, like])
        raw_id = q[1:] if q.startswith("#") else q
        if raw_id.isdigit():
            clauses.append("id = ?")
            params.append(int(raw_id))
        where.append("(" + " OR ".join(clauses) + ")")
    status_key = (status or "all").lower()
    if status_key in ("active", "enabled"):
        where.append("disabled = 0")
    elif status_key in ("disabled", "off"):
        where.append("disabled = 1")
    credit_key = (credit or "all").lower()
    if credit_key in ("limited", "on"):
        where.append("credit_limited = 1")
    elif credit_key in ("unlimited", "off"):
        where.append("credit_limited = 0")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    sort_key = (sort or "newest").lower()
    if sort_key == "oldest":
        order_sql = "id ASC"
        order_params: List[Any] = []
    elif sort_key == "name":
        order_sql = "name COLLATE NOCASE ASC, id ASC"
        order_params = []
    elif sort_key == "last_used":
        order_sql = "(last_used_at IS NULL) ASC, last_used_at DESC, id DESC"
        order_params = []
    elif sort_key == "today":
        order_sql = (
            "(SELECT COUNT(*) FROM usage_events e WHERE e.user_id = users.id AND e.day = ?) DESC, id DESC"
        )
        order_params = [day]
    else:
        sort_key = "newest"
        order_sql = "id DESC"
        order_params = []

    conn = _connect()
    try:
        total = int(conn.execute("SELECT COUNT(*) AS c FROM users" + where_sql, params).fetchone()["c"] or 0)
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        offset = (page - 1) * page_size
        rows = conn.execute(
            "SELECT * FROM users" + where_sql + " ORDER BY " + order_sql + " LIMIT ? OFFSET ?",
            params + order_params + [page_size, offset],
        ).fetchall()
        ids = [int(r["id"]) for r in rows]
        today_map: Dict[int, sqlite3.Row] = {}
        total_map: Dict[int, sqlite3.Row] = {}
        credit_map: Dict[int, int] = {}
        if ids:
            marks = ",".join("?" for _ in ids)
            today_map = {
                int(r["user_id"]): r
                for r in conn.execute(
                    "SELECT user_id, COUNT(*) AS c, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d "
                    "FROM usage_events WHERE day = ? AND user_id IN (" + marks + ") GROUP BY user_id",
                    [day] + ids,
                )
            }
            total_map = {
                int(r["user_id"]): r
                for r in conn.execute(
                    "SELECT user_id, COUNT(*) AS c, SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS d "
                    "FROM usage_events WHERE user_id IN (" + marks + ") GROUP BY user_id",
                    ids,
                )
            }
            credit_map = {
                int(r["user_id"]): int(r["s"] or 0)
                for r in conn.execute(
                    "SELECT user_id, COALESCE(SUM(delta), 0) AS s FROM credit_ledger "
                    "WHERE kind = 'topup' AND delta > 0 AND user_id IN (" + marks + ") GROUP BY user_id",
                    ids,
                )
            }

        items: List[Dict[str, Any]] = []
        for row in rows:
            uid = int(row["id"])
            t, a = today_map.get(uid), total_map.get(uid)
            stats = {
                "today": int(t["c"] or 0) if t else 0,
                "today_done": int(t["d"] or 0) if t else 0,
                "total": int(a["c"] or 0) if a else 0,
                "total_done": int(a["d"] or 0) if a else 0,
            }
            items.append(_user_public(row, stats=stats, credit_total=credit_map.get(uid, 0)))

        urow = conn.execute(
            "SELECT COUNT(*) AS total, COALESCE(SUM(disabled), 0) AS disabled, "
            "COALESCE(SUM(credit_limited), 0) AS credit_limited, COALESCE(SUM(credits), 0) AS total_credits "
            "FROM users"
        ).fetchone()
        trow = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(CASE WHEN status='done' THEN 1 ELSE 0 END), 0) AS d "
            "FROM usage_events WHERE day = ?",
            (day,),
        ).fetchone()
        arow = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()
        total_users = int(urow["total"] or 0)
        disabled_users = int(urow["disabled"] or 0)
        stats = {
            "total": total_users,
            "active": total_users - disabled_users,
            "disabled": disabled_users,
            "credit_limited": int(urow["credit_limited"] or 0),
            "today_requests": int(trow["c"] or 0),
            "today_done": int(trow["d"] or 0),
            "total_requests": int(arow["c"] or 0),
            "total_credits": int(urow["total_credits"] or 0),
        }
        return {
            "users": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "sort": sort_key,
            "stats": stats,
        }
    finally:
        conn.close()


def get_user(user_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _user_public(row) if row else None
    finally:
        conn.close()


def update_user(user_id: int, **fields: Any) -> Optional[Dict[str, Any]]:
    init_db()
    allowed = {"name", "role", "quota_daily", "credit_limited", "disabled"}
    sets = []
    values: List[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key in ("disabled", "credit_limited"):
            value = 1 if value else 0
        if key == "quota_daily":
            value = max(0, int(value or 0))
        if key == "name":
            value = str(value).strip()[:60] or "未命名"
        if key == "role":
            value = value if value in ("user", "admin") else "user"
        sets.append(f"{key} = ?")
        values.append(value)
    if not sets:
        return get_user(user_id)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            values.append(user_id)
            conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", values)
            conn.commit()
        finally:
            conn.close()
    return get_user(user_id)


def rotate_user_key(user_id: int) -> Optional[Dict[str, Any]]:
    """轮换密钥：旧 key 立即失效；返回含新明文 key。"""
    init_db()
    key = "sk-rs-" + secrets.token_hex(16)
    prefix, hint = _mask_key(key)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE users SET key_hash = ?, key_prefix = ?, key_hint = ?, rotate_count = rotate_count + 1 WHERE id = ?",
                (_hash_key(key), prefix, hint, user_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
        finally:
            conn.close()
    out = get_user(user_id)
    if out is not None:
        out["key"] = key
    return out


def delete_user(user_id: int) -> bool:
    init_db()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def find_user_by_key(key: str) -> Optional[Dict[str, Any]]:
    """按明文 key 查找用户；命中时更新 last_used_at。"""
    if not key:
        return None
    init_db()
    key_hash = _hash_key(key)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT * FROM users WHERE key_hash = ?", (key_hash,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE users SET last_used_at = ? WHERE id = ?", (time.time(), row["id"]))
            conn.commit()
            return _user_public(row)
        finally:
            conn.close()


def find_user_by_prefix(prefix: str) -> Optional[Dict[str, Any]]:
    if not prefix:
        return None
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE key_prefix = ?", (prefix,)).fetchone()
        return _user_public(row) if row else None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Key 积分（本地独立账本：与云端积分体系互不相通、不上报）
# ---------------------------------------------------------------------------
def _insert_ledger_locked(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    delta: int,
    balance_after: int,
    kind: str,
    operator: str = "",
    note: str = "",
    ref: str = "",
    ts: Optional[float] = None,
    prune: bool = True,
) -> None:
    conn.execute(
        "INSERT INTO credit_ledger(ts, user_id, delta, balance_after, kind, operator, note, ref) VALUES(?,?,?,?,?,?,?,?)",
        (time.time() if ts is None else ts, user_id, int(delta), int(balance_after), kind, operator[:60], note[:255], ref[:120]),
    )
    # 只保留最近 20000 条流水，避免长期运行后无限膨胀
    if prune:
        conn.execute("DELETE FROM credit_ledger WHERE id NOT IN (SELECT id FROM credit_ledger ORDER BY id DESC LIMIT 20000)")


def topup_credits(user_id: int, amount: int, *, operator: str = "admin", note: str = "", kind: str = "topup", ref: str = "") -> Optional[Dict[str, Any]]:
    """给 Key 增加积分（充值/管理员调增），写流水并返回最新用户。"""
    init_db()
    amount = int(amount)
    if amount == 0:
        return get_user(user_id)
    with _WRITE_LOCK:
        conn = _connect()
        try:
            row = conn.execute("SELECT id, credits FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                return None
            old_balance = int(row["credits"] or 0)
            # 扣减不得超过实际余额：否则流水的 delta 与 balanceAfter 不一致
            if amount < 0:
                amount = max(amount, -old_balance)
            if amount == 0:
                return get_user(user_id)
            new_balance = old_balance + amount
            conn.execute("UPDATE users SET credits = ? WHERE id = ?", (new_balance, user_id))
            _insert_ledger_locked(
                conn,
                user_id=user_id,
                delta=amount,
                balance_after=new_balance,
                kind=kind,
                operator=operator,
                note=note,
                ref=ref,
            )
            conn.commit()
        finally:
            conn.close()
    return get_user(user_id)


def batch_topup_credits(amount: int, *, operator: str = "admin", note: str = "") -> Dict[str, Any]:
    """一键充值：仅给开启「积分限制」的 Key 各加 amount 积分，单事务原子提交。

    未开启积分限制的不限额账户一律跳过，避免充值后反被积分余额约束。
    """
    init_db()
    amount = int(amount)
    if amount <= 0 or amount > 100000000:
        raise ValueError("单次充值积分须为 1 ~ 100000000 的整数")
    memo = (note or "一键充值")[:255]
    with _WRITE_LOCK:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT id, name, credits FROM users WHERE credit_limited = 1 ORDER BY id ASC"
            ).fetchall()
            skipped = conn.execute(
                "SELECT id, name FROM users WHERE credit_limited = 0 OR credit_limited IS NULL ORDER BY id ASC"
            ).fetchall()
            charged = []
            for row in rows:
                old_balance = int(row["credits"] or 0)
                new_balance = old_balance + amount
                conn.execute("UPDATE users SET credits = ? WHERE id = ?", (new_balance, row["id"]))
                _insert_ledger_locked(
                    conn,
                    user_id=row["id"],
                    delta=amount,
                    balance_after=new_balance,
                    kind="topup",
                    operator=operator,
                    note=memo,
                    prune=False,
                )
                charged.append({"id": row["id"], "name": row["name"], "before": old_balance, "after": new_balance})
            conn.execute("DELETE FROM credit_ledger WHERE id NOT IN (SELECT id FROM credit_ledger ORDER BY id DESC LIMIT 20000)")
            conn.commit()
            return {
                "amount": amount,
                "charged": charged,
                "skipped": [{"id": r["id"], "name": r["name"]} for r in skipped],
            }
        finally:
            conn.close()


def consume_credits(user_id: int, cost: int, *, note: str = "", ref: str = "") -> Optional[int]:
    """扣减积分（用于一次 API Key 调用）。余额不足返回 None；成功返回扣后余额。

    原子性由 `_WRITE_LOCK` + 同一条 UPDATE 保证；`credits >= cost` 作为 WHERE 条件，
    并发下不会扣成负数。
    """
    init_db()
    cost = max(0, int(cost))
    if cost <= 0:
        user = get_user(user_id)
        return int(user["credits"]) if user else None
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE users SET credits = credits - ? WHERE id = ? AND credits >= ?",
                (cost, user_id, cost),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT credits FROM users WHERE id = ?", (user_id,)).fetchone()
            balance = int(row["credits"] or 0)
            _insert_ledger_locked(
                conn,
                user_id=user_id,
                delta=-cost,
                balance_after=balance,
                kind="consume",
                operator="",
                note=note,
                ref=ref,
            )
            conn.commit()
            return balance
        finally:
            conn.close()


def credit_ledger(user_id: Optional[int] = None, limit: int = 100) -> List[Dict[str, Any]]:
    """积分流水（按时间倒序）。"""
    init_db()
    limit = max(1, min(int(limit or 100), 1000))
    conn = _connect()
    try:
        if user_id is None:
            rows = conn.execute("SELECT * FROM credit_ledger ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM credit_ledger WHERE user_id = ? ORDER BY id DESC LIMIT ?", (int(user_id), limit)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "ts": r["ts"],
                "userId": r["user_id"],
                "delta": r["delta"],
                "balanceAfter": r["balance_after"],
                "kind": r["kind"],
                "operator": r["operator"],
                "note": r["note"],
                "ref": r["ref"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def prune_credit_ledger(keep: int = 20000) -> int:
    """清理过早的积分流水（保留最近 keep 条），返回删除条数。"""
    init_db()
    keep = max(100, int(keep))
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "DELETE FROM credit_ledger WHERE id NOT IN (SELECT id FROM credit_ledger ORDER BY id DESC LIMIT ?)",
                (keep,),
            )
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# events（系统日志）
# ---------------------------------------------------------------------------
def add_event(level: str, source: str, message: str) -> None:
    init_db()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute(
                "INSERT INTO events(ts, level, source, message) VALUES(?,?,?,?)",
                (time.time(), level, source, message[:2000]),
            )
            # 只保留最近 2000 条
            conn.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 2000)")
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


def list_events(limit: int = 100, level: str = "", q: str = "") -> List[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        clauses = []
        args: List[Any] = []
        if level:
            clauses.append("level = ?")
            args.append(level)
        if q:
            clauses.append("(message LIKE ? OR source LIKE ?)")
            like = "%" + q.strip()[:100] + "%"
            args.extend([like, like])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        args.append(limit)
        rows = conn.execute(f"SELECT * FROM events{where} ORDER BY id DESC LIMIT ?", args).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "level": r["level"], "source": r["source"], "message": r["message"]} for r in rows]
    finally:
        conn.close()


def clear_events() -> None:
    init_db()
    with _WRITE_LOCK:
        conn = _connect()
        try:
            conn.execute("DELETE FROM events")
            conn.commit()
        finally:
            conn.close()
