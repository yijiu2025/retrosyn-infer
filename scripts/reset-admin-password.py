"""忘记管理后台密码时的本地重置工具（无需旧密码、无需重启网关）。

用法（在 model-backend 目录下执行）：

    # 方式 A：直接设置新密码（推荐）
    python scripts/reset-admin-password.py --new-password 你的新密码

    # 方式 B：清除密码，下次打开 /admin 时进入「首次设置管理密码」页面重设
    python scripts/reset-admin-password.py --reset

原理：删除/覆写 SQLite `kv` 中的 `auth:admin_password_v1`，并轮换
`auth:session_secret`，使所有旧会话立即失效。API Key 与用量数据不受影响。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.services import auth, store  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="重置 RetroSyn 管理后台密码")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--new-password", type=str, default="", help="直接设置新密码（至少 6 位）")
    group.add_argument("--reset", action="store_true", help="清除密码，下次进入后台时重新设置")
    args = parser.parse_args()

    db = store.db_path()
    if args.new_password:
        auth.set_password(args.new_password)
        print(f"✓ 管理密码已重置（数据库：{db}）")
        print("  旧会话已全部失效，请用新密码重新登录 /admin。")
    elif not db.is_file():
        print(f"未找到数据库 {db}；当前没有已设置的管理密码，可直接访问 /admin 设置。")
        return 0
    else:
        store.kv_delete(auth.PASSWORD_KV)
        auth.rotate_session_secret()
        print(f"✓ 已清除管理密码（数据库：{db}）")
        print("  现在打开 /admin 会进入「首次设置管理密码」页面，可重新设置。")

    if config.admin_token():
        print("  注意：环境变量 RETROSIN_ADMIN_TOKEN 已设置，它仍可作为登录密码使用。")
    print("  无需重启网关；若页面仍显示登录框，强制刷新一次即可。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
