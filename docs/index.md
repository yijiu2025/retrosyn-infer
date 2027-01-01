---
layout: home

hero:
  name: retrosyn-infer
  text: RetroSyn 本地逆合成模型服务
  tagline: 单文件夹、零 .env、统一 POST / 接口。Windows / Linux / macOS / Docker 全平台，一键装好运行环境即可开始逆合成预测。
  actions:
    - theme: brand
      text: 快速开始
      link: /guide/quick-start
    - theme: alt
      text: 项目简介
      link: /guide/introduction
    - theme: alt
      text: GitHub
      link: https://github.com/yijiu2025/retrosyn-infer

features:
  - icon: 🧪
    title: 统一推理入口
    details: 唯一对外接口 POST /，action 区分 predict / infer / forward / feasibility / chem 等；网关 :8001 秒起，模型常驻独立 worker 子进程。
  - icon: 🖥️
    title: 管理后台内置
    details: /admin 自带模型管理、安装模型（直接在线下载并部署模型权重）、Key 管理、接口文档、模型调试、运行日志、系统设置（运行环境 / 应用设置 / 账号与反馈），零 .env 零环境变量。
  - icon: 🐳
    title: Docker 双库镜像
    details: GitHub Actions 构建 linux/amd64 CPU 镜像并同步推送到 Docker Hub 与 GHCR，两个库均公开匿名可拉。
  - icon: 🚀
    title: GPU 按需换装
    details: 首次安装自动检测 NVIDIA GPU（CUDA 12.1），CPU 版装好后可在「运行环境」一键换装 GPU 版，也支持离线导入 GPU wheel 包。
  - icon: 🇨🇳
    title: 国内网络友好
    details: 安装器自动选镜像（清华 / 中科大 / 阿里云 / 腾讯云）；模型权重在国内 figshare 不可用时自动回退 ModelScope 直连。
  - icon: 🔐
    title: 本地安全模型
    details: 默认只监听 127.0.0.1；API Key 校验（Bearer / X-API-Key），管理密码首次访问设置；公网部署需 TLS 反代并限制来源 IP。
---
