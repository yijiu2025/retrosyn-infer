#!/usr/bin/env bash
# 兼容旧入口：统一转发到根目录 start.sh（自动在线安装环境与启动管理界面）
set -u
exec "$(dirname "$0")/../start.sh"
