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

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    key_hash TEXT NOT NULL,
    key_prefix TEXT NOT NULL DEFAULT '',
    key_hint TEXT NOT NULL DEFAULT '',
    quota_daily INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_used_at REAL,
    rotate_count INTEGER NOT NULL DEFAULT 0,
    external_uid TEXT
);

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
            # 存量库平滑升级：补齐后加的 external_uid 列（幂等）
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "external_uid" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN external_uid TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_external_uid ON users(external_uid) WHERE external_uid IS NOT NULL")
            conn.commit()
        finally:
            conn.close()
        _INITIALIZED = True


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

    # 每日趋势
    daily: Dict[str, Dict[str, Any]] = {}
    if period in ("7d", "30d"):
        from datetime import date, timedelta

        today = date.today()
        days = 7 if period == "7d" else 30
        for i in range(days - 1, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            daily[d] = {"day": d, "count": 0, "done": 0, "failed": 0, "duration_ms": 0.0}
    for r in rows:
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
def _user_public(row: sqlite3.Row) -> Dict[str, Any]:
    data = dict(row)
    stats = user_usage_stats(data["id"])
    return {
        "id": data["id"],
        "name": data["name"],
        "role": data["role"],
        "keyPrefix": data["key_prefix"],
        "keyHint": data["key_hint"],
        "quotaDaily": data["quota_daily"],
        "disabled": bool(data["disabled"]),
        "createdAt": data["created_at"],
        "lastUsedAt": data["last_used_at"],
        "rotateCount": data["rotate_count"],
        "externalUid": data["external_uid"],
        "todayCount": stats["today"],
        "todayDone": stats["today_done"],
        "totalCount": stats["total"],
        "totalDone": stats["total_done"],
    }


def create_user(name: str, role: str = "user", quota_daily: int = 0,
                external_uid: Optional[str] = None) -> Dict[str, Any]:
    """创建 API Key 用户；返回含明文 key（仅此一次）。"""
    init_db()
    key = "sk-rs-" + secrets.token_hex(16)
    prefix, hint = _mask_key(key)
    ext = str(external_uid or "").strip()[:64] or None
    with _WRITE_LOCK:
        conn = _connect()
        try:
            cur = conn.execute(
                "INSERT INTO users(name, role, key_hash, key_prefix, key_hint, quota_daily, created_at, external_uid) VALUES(?,?,?,?,?,?,?,?)",
                (name.strip()[:60] or "未命名", role if role in ("user", "admin") else "user", _hash_key(key), prefix, hint, max(0, int(quota_daily)), time.time(), ext),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            out = _user_public(row)
            out["key"] = key
            return out
        finally:
            conn.close()


def find_user_by_external_uid(external_uid: str) -> Optional[Dict[str, Any]]:
    """按主后端用户 uid 查找已绑定的 API Key 用户。"""
    ext = str(external_uid or "").strip()[:64]
    if not ext:
        return None
    init_db()
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE external_uid = ?", (ext,)).fetchone()
        return _user_public(row) if row else None
    finally:
        conn.close()


def list_users() -> List[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
        return [_user_public(r) for r in rows]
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
    allowed = {"name", "role", "quota_daily", "disabled"}
    sets = []
    values: List[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == "disabled":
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


def list_events(limit: int = 100, level: str = "") -> List[Dict[str, Any]]:
    init_db()
    conn = _connect()
    try:
        if level:
            rows = conn.execute("SELECT * FROM events WHERE level = ? ORDER BY id DESC LIMIT ?", (level, limit)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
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
