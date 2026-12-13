# VertexBridge

**简体中文** | [English](README_EN.md)

将 **Google Cloud Vertex AI API** 实时转换为标准 **OpenAI 兼容接口**的跨平台图形化代理工具（零第三方依赖，支持 macOS / Windows / Linux）。

很多常用的 AI 客户端（如 **Cherry Studio、ChatBox、Cursor、沉浸式翻译、Obsidian Copilot、Cline** 等）只原生支持 OpenAI 格式接口，而不支持 Google Cloud Vertex AI。

**VertexBridge** 会在本机启动一个轻量转换代理（`http://localhost:8787/v1`），自动把第三方软件发出的 OpenAI 请求（`/v1/chat/completions`、`/v1/models`）实时转换为 Vertex AI 格式，并将流式输出、思考过程、函数调用与多模态图片完整转回 OpenAI 格式。

## 特性亮点

- **零第三方依赖**：纯 Python 3 标准库实现（内置纯 Python RS256 JWT 签名与 OAuth2 Token 自动续期），无需安装任何额外依赖包，解压即用。
- **开箱即用的图形界面（Web GUI）**：支持明暗主题自适应，提供一键复制接入参数、服务账号 `.json` 拖拽导入、模型标签管理、一键连通性测试与实时请求日志。
- **支持 3 种 Vertex AI 鉴权方式**：
  - **Express Mode API Key**：粘贴 Key 即可使用，无需填写 Project ID 和 Region。
  - **Service Account JSON**：本地 RS256 签名，自动换取并续期 OAuth2 Access Token。
  - **Bearer Token**：适合临时调试。
- **完整协议转换**：支持 SSE 流式输出、`system` 指令、多模态图片（Base64 / URL）、Tool Calling（含 `thoughtSignature` 透传）、`reasoning_content` 思考过程输出与 JSON 模式。
- **跨平台 & 多端共享**：提供 macOS 原生双击应用构建脚本（`build_mac_app.sh` 一键生成 `VertexBridge.app`）、Windows（`.bat`）与 Linux（`.sh`）启动器；开启局域网模式后，同一 Wi-Fi 下的手机、iPad 或其他电脑也可直接调用。
- **后台常驻不中断**：关闭浏览器控制面板后转换服务继续在后台运行，再次双击 `VertexBridge.app` 即可重新打开面板。

## 快速开始

### macOS
1. 运行一次 `./build_mac_app.sh` 即可在当前目录生成原生双击应用 **`VertexBridge.app`**（或直接运行 `python3 gui_app.py`）。
2. 双击 **`VertexBridge.app`**，自动启动本地服务并在浏览器打开控制面板（`http://localhost:8787`）。
3. 关闭浏览器标签页不会停止服务；点击程序坞中的 `VertexBridge` 图标或再次双击应用可重新唤起面板，右键程序坞图标选择「退出」即可停止服务。

### Windows
- 安装 Python 3.9+ 后，直接双击 **`Windows双击打开.bat`**。

### Linux / 命令行
```bash
python3 gui_app.py
```

常用启动参数：
- `python3 gui_app.py --lan`：启动并开启局域网多端共享
- `python3 gui_app.py --port 8788`：指定监听端口（默认 `8787`）
- `python3 gui_app.py --no-browser`：仅启动后台服务，不自动打开浏览器

## 预设模型列表

默认内置当前主流 Gemini 模型（按能力由轻到强排列），也可在界面中随时增删自定义模型 ID：

| 模型 ID | 定位说明 |
| :--- | :--- |
| `gemini-3.8-flash` | 轻量高速，适合日常简单对话与翻译 |
| `gemini-4-hydrogen` | **默认模型**，高速高性价比，适合高频编程与 Agent 工作流 |
| `gemini-4-neon` | 均衡主力，接近旗舰推理能力且响应更快 |
| `gemini-4-carbon` | 旗舰最强推理，适合复杂架构、科研与高精度多模态任务 |

## 第三方软件接入配置

在 VertexBridge 界面填入 Vertex AI 凭证并保存后，在支持 OpenAI 接口的软件中填入：

- **Base URL**：`http://localhost:8787/v1`
- **API Key**：复制界面上显示的本地代理 Key（如 `vb-local-...`）

| 软件名称 | 配置方式 |
| :--- | :--- |
| **Cherry Studio / ChatBox** | 服务商选择 `OpenAI`（或 `OpenAI 兼容`）→ 填入 Base URL 与本地代理 Key → 点击获取模型列表 |
| **Cursor / Cline / OpenCode** | Provider 选择 `OpenAI Compatible` → Base URL 填 `http://localhost:8787/v1` |
| **沉浸式翻译** | 翻译服务选 `OpenAI` → 开启自定义 API 接口 → 填入 `http://localhost:8787/v1/chat/completions` |
| **手机 / iPad 多端使用** | 在界面中将「监听范围」改为「局域网多端共享」→ 重启服务 → 使用界面显示的局域网 Base URL（建议同时开启「校验本地代理 API Key」） |

## 项目结构

```text
VertexBridge/
├── build_mac_app.sh      # macOS 原生双击应用（VertexBridge.app）一键生成脚本
├── Windows双击打开.bat    # Windows 一键启动脚本
├── Linux启动.sh          # Linux 启动脚本
├── gui_app.py            # 本地 HTTP 代理与 Web GUI 后端服务
├── ui.html               # 响应式控制面板前端界面
├── converter.py          # OpenAI ↔ Vertex AI 双向协议转换器
├── vertex_auth.py        # Express Key / Service Account RS256 / Bearer 鉴权模块
├── config.example.json   # 配置文件模板（首次运行自动生成本地 config.json）
└── LICENSE               # MIT 开源协议
```

## 隐私与安全说明

- 所有凭证仅保存在本机目录的 `config.json` 中，`.gitignore` 已默认排除 `config.json`，不会上传至任何第三方服务器。
- 所有请求均由本机直接发往 Google Cloud Vertex AI 官方接口（如配置了上游代理，则经由你指定的代理转发）。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
