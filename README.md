<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/koma-logo-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/koma-logo-light.svg" />
    <img alt="Koma Logo" src="docs/assets/koma-logo-light.svg" height="60" />
  </picture>

  <p><strong>外语剧集与长文「语块（Chunk）」精读工作台</strong></p>
  <p>
    面向桌面端（Windows 原生窗口）与 iPad Safari（支持 Tailscale 异地全屏 PWA）的日语 / 英语沉浸式习得工具。<br/>
    以一帧画面、一格原稿（コマ / Koma）为单位，串联<strong>影视跟读 · 文章精读 · 语块拆解 · AI 共读微创校对 · 变形兼容闪卡</strong>。
  </p>
</div>

---

## 核心特性

### 1. 影视精听与单句跟读工作台
- **多片源无缝接入**：支持扫描本地剧库目录（自动识别同名 `.srt` / `.ass` / `.vtt` 及内封字幕轨）、上传外挂字幕（集成 `ffsubsync` 人声自动对齐时间轴）、`faster-whisper` 本地无字幕语音转写，以及 Bilibili / YouTube 合集链接解析导入。
- **零等待伴生缓存（`.echo.cache.json`）**：分词假名注音（`SudachiPy`）、地道短语划线、时间轴微调与人工校对结果全部原子落盘，二次打开毫秒级命中。
- **精细播放控制**：支持单句循环（紧凑字幕边界防滑帧）、盲听遮罩（按住偷看）、句末自动留白跟读（Auto-Pause）、`0.75x / 1x / 1.25x` 倍速与实时 `±偏移` 校准。

### 2. 文章阅读与语法体系库
- **长文沉浸精读**：支持粘贴或导入日语/英语文章，自动分段分句、标注假名与重点语块，复用全套点词查词、AI 追问与收藏能力。
- **结构化语法手册**：内置语法检索与个人语法笔记联动，随查随记。

### 3. 语块（Chunk）习得与原型归并生词本
- **手绘荧光笔语块高亮**：自动识别句中可复用的固定搭配、复合助动词与惯用短语，支持白昼（浅色）与暗房（深色）双主题零延迟同步切换。
- **原型优先收藏（Prototype-First）**：点击剧中的礼貌体或活用变形（如 `申し分ありません`、`食べちゃいました`、`took care of`），自动还原词典原型（`申し分ない`、`食べる`、`take care of`）建卡，并将常见变形与语境用法打包存入词卡背面附注，告别重复攒变形。
- **全局划选悬浮条**：在台词、释义、文章或 AI 聊天气泡任意位置划选文字，即刻浮出 **`★ 加入收藏` · `📌 附注到当前词卡` · `📒 摘录进笔记` · `💬 追问`**，只把真正有用的干货精准沉淀。
- **变形挖空艾宾浩斯闪卡（SM-2）**：复习词卡时自动挖空原句中的活用变形并支持罗马音 / 平假名 / 汉字多模式判分，集成 `edge-tts` 高清神经语音本地缓存朗读。

### 4. AI 共读导师与「微创补丁」校对
- **订阅优先多通道路由**：原生支持复用本机已登录的 CLI 订阅（`Codex CLI` / `Claude CLI` / `AGY` / `OpenCode`）以及任意 OpenAI 兼容 API（如 MiniMax / DeepSeek / OpenAI），无外部模型时自动降级至本地离线词典与语法规则引擎。
- **按需联网检索（可关）**：追问涉及背景、时效性事实或来源核实时，自动调用服务端 `web_search` 检索，把带编号的来源（`[1] [2]`）注入回答并可点击溯源；纯语法/用法问题保持离线，避免无谓消耗额度。追问面板可切换「自动 / 强制 / 关闭」。检索复用问答通道的同一个 `OPENAI_BASE_URL` / `OPENAI_API_KEY` 并默认使用问答模型，仅当需要单独指定检索模型时才填 `OPENAI_SEARCH_MODEL`（须支持 Responses API 服务端 `web_search` 工具，如 `MiniMax-M3.1-Flash`）。
- **单句对话持久化**：按 `session_id + line_hash` 绑定保存每句提问历史，台词列表气泡提示、清空即消。
- **锁死底座的微创修改预览 + 手动直改**：支持根据对话生成勾选式 Diff 预览卡（绝不误伤句中其他正确假名，支持一键撤回），亦可在界面直接合并/拆分分词、敲罗马音改注音、点击改译文。

---

## 快速开始

### 下载 Windows 安装包（推荐）

从 [GitHub Releases](https://github.com/Ritou-Lynx/koma/releases) 下载最新 `Koma-Setup-x.y.z.exe`，双击安装即可（安装到当前用户目录，无需管理员权限，也无需预装 Python / Node.js）。

1. 启动 **Koma**，首次打开右上角 **设置**：配置 AI 通道或 OpenAI 兼容 API Key（不配置仍可离线播放、分词、看字幕、跟读与复习），并可按需设置剧库目录。
2. 在来源页切换到「本地路径」直接粘贴视频路径（如 `F:\剧库\EP01.mkv`），或把视频放进剧库目录后在列表中选择即可开始。
3. 无字幕视频首次转写会自动下载 `faster-whisper` `small` 模型（约 460 MB，走 `hf-mirror.com`，需联网一次）。
4. 个人学习数据（生词本、闪卡、笔记、缓存）保存在安装目录的 `backend\.data\` 与视频旁的 `.echo.cache.json`，升级/卸载不会自动删除。
5. 多台 Windows 电脑同步：在「设置 → 跨设备同步」填入一个**私有** GitHub 仓库（如 `yourname/koma-study-data`）和无到期时间的 Fine-grained PAT（仅授予该仓库 `Contents: Read and write`），收藏词句、知识笔记与语法进度会按设备快照（`devices/*.json`）自动合并和上传，视频与缓存不参与同步。

> 安装包由 GitHub Actions 自动构建：推送 `v*` 标签会运行 `.github/workflows/release.yml`，打包脚本位于 `packaging/`（`build_payload.ps1` + `Koma.iss`），也可手动触发 `workflow_dispatch` 仅产出测试安装包。

### 环境要求（源码运行）
- **Python** `3.11+`（推荐 `3.12`）
- **Node.js** `20+`

### 1. 安装依赖与初始化配置

```powershell
# 1) 复制环境变量模板（可按需填入剧库目录或 API Key，也可启动后在界面右上角「设置」中可视化配置）
Copy-Item .env.example .env

# 2) 创建后端虚拟环境并安装依赖
python -m venv backend\.venv
.\backend\.venv\Scripts\pip install -r backend\requirements.txt

# 3) 安装前端依赖并构建生产静态包
npm --prefix frontend install
npm --prefix frontend run build
```

### 2. 启动桌面端（Windows 原生无边框窗口）

- 生成桌面快捷方式（含自定义 `Koma` 手绘图标）：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\create-desktop-shortcut.ps1
  ```
- 双击桌面的 **`Koma`** 图标（或直接运行 `.\backend\.venv\Scripts\pythonw.exe desktop_app.py`）即可打开原生桌面窗口，标题栏自动跟随深浅色主题切换，关闭窗口即自动退出服务进程。

### 3. iPad 异地 / 局域网全屏使用（Tailscale PWA）

1. 在电脑与 iPad 登录同一 [Tailscale](https://tailscale.com/) 账号；
2. 首次在电脑运行一次 `allow-ipad-firewall.ps1` 放行 `8000` 端口（若电脑锁屏挂后台供出门使用，运行 `.\start-echo.ps1 -NoWindow`）；
3. 打开右上角 **「设置 → iPad 异地与局域网连接」** 复制地址，在 iPad Safari 打开并点击 **「分享 → 添加到主屏幕」**，即可获得全屏原生 App 体验。

---

## 开发与测试

```powershell
# 前后端热重载开发模式（Frontend :5173 + Backend :8000）
powershell -ExecutionPolicy Bypass -File .\start-echo.ps1 -Dev

# 运行后端自动化测试套件
.\backend\.venv\Scripts\python.exe -m pytest backend\tests -q
```

## License

[MIT](./LICENSE)
