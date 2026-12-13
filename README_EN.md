# VertexBridge

[简体中文](README.md) | **English**

Cross-platform GUI proxy that converts **Google Cloud Vertex AI API** into standard **OpenAI-compatible endpoints** (zero third-party dependencies; supports macOS, Windows, and Linux).

Many popular AI clients (**Cherry Studio, ChatBox, Cursor, Immersive Translate, Obsidian Copilot, Cline**, etc.) natively support the OpenAI API format but not Google Cloud Vertex AI.

**VertexBridge** runs a lightweight local proxy (`http://localhost:8787/v1`) with a built-in Web GUI. It translates OpenAI-format requests (`/v1/chat/completions`, `/v1/models`) into Vertex AI calls in real time and converts streaming responses, reasoning traces, tool calls, and multimodal outputs back to standard OpenAI format.

## Key Features

- **Zero External Dependencies**: Built entirely on the Python 3 standard library (including pure-Python RS256 JWT signing and automatic OAuth2 token refresh). No extra packages required.
- **Built-In Responsive Web GUI**: Light/dark adaptive interface with one-click parameter copy, drag-and-drop Service Account `.json` import, model chip manager, one-click connectivity test, and live request logs.
- **3 Vertex AI Authentication Modes**:
  - **Express Mode API Key**: Paste your key and start immediately — no Project ID or Region required.
  - **Service Account JSON**: Local RS256 JWT signing with automatic OAuth2 Access Token exchange and renewal.
  - **Bearer Token**: Convenient for quick temporary testing.
- **Full Protocol Translation**: SSE streaming, system instructions, multimodal images (Base64 & URLs), function/tool calling with `thoughtSignature` passthrough, `reasoning_content`, and JSON mode.
- **Cross-Platform & LAN Multi-Device Sharing**: Includes a native macOS app builder (`build_mac_app.sh` → `VertexBridge.app`), Windows `.bat` launcher, and Linux `.sh` script. Enable LAN sharing to connect phones, iPads, or other computers on the same Wi-Fi.
- **Background Persistence**: Closing the browser tab keeps the proxy running seamlessly in the background. Double-click `VertexBridge.app` (or click its Dock icon) anytime to reopen the dashboard.

## Quick Start

### macOS
1. Run `./build_mac_app.sh` once to generate the native double-clickable **`VertexBridge.app`** (or run `python3 gui_app.py` directly).
2. Double-click **`VertexBridge.app`**. The proxy starts automatically and opens the control panel at `http://localhost:8787`.
3. Closing the browser tab does not stop the service. Click the Dock icon (or double-click the app again) to reopen the panel, and right-click the Dock icon → **Quit** to shut down the proxy cleanly.

### Windows
- With Python 3.9+ installed, double-click **`Windows双击打开.bat`**.

### Linux / CLI
```bash
python3 gui_app.py
```

Optional CLI flags:
- `python3 gui_app.py --lan` — Enable LAN multi-device sharing
- `python3 gui_app.py --port 8788` — Use a custom port (default: `8787`)
- `python3 gui_app.py --no-browser` — Start headless without opening a browser tab

## Default Model Presets

Preconfigured with current mainstream Gemini models (ordered from lightweight to flagship; you can add or remove any custom model ID in the UI):

| Model ID | Best For |
| :--- | :--- |
| `gemini-3.8-flash` | Lightweight and fast for everyday chat and translation |
| `gemini-4-hydrogen` | **Default** — Fast, cost-efficient coding and agentic workflows |
| `gemini-4-neon` | Frontier-grade intelligence with faster end-to-end completion |
| `gemini-4-carbon` | Flagship reasoning for complex engineering, science, and multimodal tasks |

## Connecting Third-Party Clients

After saving your Vertex AI credentials in the VertexBridge dashboard, configure your client with:

- **Base URL**: `http://localhost:8787/v1`
- **API Key**: Copy the local proxy key shown in the dashboard (e.g. `vb-local-...`)

| Client | Configuration |
| :--- | :--- |
| **Cherry Studio / ChatBox** | Select `OpenAI` (or `OpenAI Compatible`) → Enter Base URL & local proxy key → Fetch models |
| **Cursor / Cline / OpenCode** | Select `OpenAI Compatible` provider → Set Base URL to `http://localhost:8787/v1` |
| **Immersive Translate** | Choose `OpenAI` → Enable Custom API URL → Set `http://localhost:8787/v1/chat/completions` |
| **Mobile / iPad (LAN)** | Switch Listen Scope to **LAN Sharing** → Restart service → Use the LAN Base URL shown in the dashboard (recommended: enable **Require Local Proxy API Key**) |

## Project Structure

```text
VertexBridge/
├── build_mac_app.sh      # One-click builder for native macOS VertexBridge.app
├── Windows双击打开.bat    # Windows one-click launcher
├── Linux启动.sh          # Linux launcher script
├── gui_app.py            # Local HTTP proxy & Web GUI backend
├── ui.html               # Responsive Web GUI frontend
├── converter.py          # Bidirectional OpenAI ↔ Vertex AI translator
├── vertex_auth.py        # Express Key / Service Account RS256 / Bearer auth
├── config.example.json   # Configuration template (config.json is created locally on first run)
└── LICENSE               # MIT License
```

## Privacy & Security

- All credentials are stored strictly locally in `config.json` (excluded by `.gitignore`) and never sent to any third-party server.
- Requests travel directly from your machine to Google Cloud Vertex AI endpoints (or via your optional local upstream proxy).

## License

Licensed under the [MIT License](LICENSE).
