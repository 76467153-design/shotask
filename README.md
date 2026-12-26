# ShotAsk · 截图问问

> Windows 上按 `Win+Shift+S` 截完图，鼠标附近弹出一张小菜单：**1 提取文字**（可勾选翻译为中文）、**2 总结图片**；用 DSH 开关启动时还有 **3 发送到当前对话**。

一个 3–4 天的试手项目：减少“截图 → 切窗口 → 粘贴 → 再描述一遍需求”的来回。

## 为什么不是 SKILL.md

`SKILL.md` 是给 Agent 看的说明书，不能给 Windows 截图工具加菜单，也监听不到“截图完成”。  
所以它由一个**小 Python 程序 + 本地 DSH 插件**组成：插件在 DSH 界面里提供开关并启动/停止这个程序。

## 工作方式

```text
Win+Shift+S 截图
     ↓
图片进入 Windows 剪贴板
     ↓
ShotAsk 检测到新图片
     ↓
鼠标附近弹出：1 提取文字（可选翻译为中文）/ 2 总结图片 / 3 发送到当前对话
     ↓
带图请求 OpenAI-compatible 视觉模型
     ↓
在结果窗里显示，可一键复制
```

只在点了菜单之后才发送图片；不写截图文件到磁盘。

## 在 DSH 里开关（推荐的日常用法）

`dsh-plugin/` 是一个本地 DeepSeek Harness 插件。安装后，当前对话输入框左下的工具行会出现一个 **「截图问问」** 开关：

- **开** → 启动 ShotAsk（后台 pythonw 进程）
- **关** → 停止 ShotAsk
- **禁用 / 卸载插件，或退出 DSH** → ShotAsk 自动停止
- 开启后，截图菜单会出现 **3 发送到当前对话**：它把截图作为图片附件放进 DSH 当前对话的输入框，并把输入框置于可输入状态；**不会自动发送**，你输入问题后按 Enter 即可。

**它不是开机自启；打开 DSH 时默认关闭，只有你拨动开关才会运行。**

安装方式：在 DSH 的 Plugins 页面添加本地插件目录 `shotask/dsh-plugin`，或让 DSH 的 `plugin_manager` 对这个目录执行 `install_bundle`。装好后如果界面没有立刻出现开关，刷新/重开一次 DSH。

不要同时用 `start_shotask.cmd` 手动启动另一个实例；手动启动的实例不归开关管理，会出现第二个托盘图标。

## 快速开始

要求：Windows 10/11、Python 3.10+（本项目用 3.12 写）。

```powershell
cd shotask
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json
notepad config.json
```

先把 `config.json` 里的 `api_key` 填好（见下面“配置”）。然后启动：

```powershell
.\.venv\Scripts\python.exe shotask.py
```

也可以直接在资源管理器里双击 `start_shotask.cmd`（它用 `pythonw.exe` 在后台启动，没有控制台窗口）。

> 如果从受限终端或 Agent 沙盒里启动时报托盘权限错误，请改为在资源管理器里双击
> `start_shotask.cmd`，让它在普通 Windows 桌面会话里运行。

如果双击后没有反应或报错，可以双击 `start_shotask_debug.cmd`：它会在控制台里运行并停住，方便看到完整报错。

第一次建议用带控制台的 `python.exe`，方便看报错；确认能工作后可以用无控制台的 `pythonw.exe`：

```powershell
.\.venv\Scripts\pythonw.exe shotask.py
```

启动后系统托盘会出现一个蓝色小图标。现在按 `Win+Shift+S` 截图：

- 截完图，鼠标附近会弹出菜单
- 点 “1 提取文字” / “2 总结图片”，或者按键盘 `1` / `2`
- 选 `1` 之前，可以勾选下面的“提取文字时翻译为中文”：结果先列原文，再给中文翻译；原文已经是中文时只输出原文。勾选状态在本次 ShotAsk 运行期间保持
- 用 DSH 开关启动时，也可以按 `3` 或点“发送到当前对话”，把截图放进当前 DSH 输入框
- 结果窗里可以点“复制结果”
- 托盘图标右键 → “退出 ShotAsk”

## 配置

`config.json` 长这样（参考 `config.example.json`）：

```json
{
  "api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
  "model": "qwen3-vl-plus",
  "api_key": "",
  "timeout_seconds": 60,
  "max_image_side": 2000
}
```

| 字段 | 说明 |
|---|---|
| `api_base` | OpenAI-compatible API 的根地址；默认是阿里云百炼的兼容地址 |
| `model` | 支持图片输入的模型名 |
| `api_key` | 你的 API Key；不要提交到 Git |
| `timeout_seconds` | 请求超时秒数，默认 60 |
| `max_image_side` | 图片长边最大像素数，默认 2000；太大可以调小 |

默认用阿里云百炼 DashScope 的 OpenAI-compatible 接口和 `qwen3-vl-plus` 视觉模型。  
API Key 在阿里云百炼控制台创建后，填到 `config.json` 的 `api_key`。  
参考阿里云文档：[OpenAI 兼容 Chat](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)。

任何支持 OpenAI `chat/completions` 图片输入格式的模型都可以：把 `api_base`、`model` 换成你的服务商信息。  
例如 DeepSeek 官方 API：`api_base` 填 `https://api.deepseek.com`，`model` 填 `deepseek-flash`。

不想把 Key 写进文件，也可以用环境变量（会覆盖 `config.json` 中对应字段）：

```powershell
$env:SHOTASK_API_KEY = "你的 key"
$env:SHOTASK_API_BASE = "https://..."   # 可选
$env:SHOTASK_MODEL = "qwen3-vl-plus"    # 可选
```

> `config.json` 已在 `.gitignore` 里。不要把自己的 API Key 提交到 GitHub，也不要直接发到聊天里。

## 开机自启

不想每次打开 DSH 再拨开关，也可以把 ShotAsk 加进 Windows 启动文件夹（可选；本机默认没有安装，先手动试通）。最省事的方式是双击 `install_autostart.cmd`。

也可以用命令：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
```

取消：

双击 `uninstall_autostart.cmd`，或运行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\uninstall_autostart.ps1
```

自启脚本会创建 `ShotAsk.lnk`，指向本目录 `.venv\Scripts\pythonw.exe`，并运行 `shotask.py`。
装好以后，每次登录 Windows 都会自动启动 ShotAsk；等几秒，托盘里出现蓝色小图标即可（可能藏在右下角的 `^` 里），不需要再手动双击。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试不需要真实 API Key：会用一个本地的假 HTTP 服务检查请求格式、结果解析、错误处理、图片缩放和配置读取。

## 范围与限制

- 视觉模式有“提取文字”和“总结图片”；提取文字下另有“翻译为中文”的可选勾选项。
- 只处理剪贴板里的**位图图片**（`Win+Shift+S` 进入剪贴板的就是图片）；复制图片文件路径、纯文本不会触发菜单。
- “3 发送到当前对话”只会添加图片草稿，不会自动提交；需要你先打开一个对话（能看到「截图问问」开关），否则会提示找不到当前对话。
- 同一时间只处理一个请求；上一个请求没完成时，新截图会被忽略。
- 在 2000px 长边下重采样后再发给模型；很小的字可能看不清。
- 使用你配置的第三方 API；图片是否被留存取决于服务商政策，**不要截含密码、证件号等敏感信息的图**。
- 通过 DSH 开关启动时，退出 DSH 或关闭开关会停止 ShotAsk；用 `start_shotask.cmd` 手动启动时两者互不感知，不要同时使用。

## 后续想做的

- `学习模式`：先给提示，不直接给答案
- `核实`：区分“图中写了什么”和“推断/待查”
- `帮我把图变成一个好提问`
- 自定义问题输入框
- 和 DSH 会话的更深层对接

## 文件

| 文件 | 用途 |
|---|---|
| `shotask.py` | 主程序：托盘、剪贴板监听、菜单、API 请求、结果窗 |
| `config.example.json` | 配置模板；复制成 `config.json` 后填 Key |
| `requirements.txt` | Python 依赖 |
| `tests/test_shotask.py` | 不需要 API Key 的自动测试 |
| `dsh-plugin/` | DSH 本地插件：界面开关 + `/shotask-api` 控制端点 |
| `scripts/install_autostart.ps1` | 安装开机自启 |
| `scripts/uninstall_autostart.ps1` | 取消开机自启 |
| `install_autostart.cmd` | 双击安装开机自启 |
| `uninstall_autostart.cmd` | 双击取消开机自启 |
| `start_shotask.cmd` | 双击启动（无控制台） |
| `start_shotask_debug.cmd` | 带控制台的排错启动方式 |

## License

MIT
