# LandPPT 独立桌面壳子 (内置 WebView2 + Git Submodule + uv)

本仓库使用 `pywebview`（Edge WebView2）+ `uv` + **Git Submodule** 包装 [sligter/LandPPT](https://github.com/sligter/LandPPT)。  
**`LandPPT.exe` 壳子仅负责桌面窗口渲染与调度外部 `repo/`，之后拉取上游 `LandPPT` 更新时不需要重新打包 `LandPPT.exe`。**

## 目录说明

- `LandPPT.exe`：独立桌面启动器壳子（运行 `Build-Shell.bat` 生成，内置 WebView2 网页渲染）
- `Build-Shell.bat`：使用 `uv` + `PyInstaller` 一键打包生成 `LandPPT.exe`
- `Update-LandPPT.bat`：一键拉取上游更新脚本（调用 `LandPPT.exe --update`）
- `repo/`：Git Submodule（指向 `https://github.com/sligter/LandPPT.git`）
- `shell/`：启动器源码、`pyproject.toml`、`uv.lock` 与图标资源
- `data/`、`logs/`：运行时 WebView 会话缓存与日志（已加入 `.gitignore`）

## 从 Git 克隆后首次构建与启动

```bash
git clone --recursive <你的仓库地址>
cd LandPPT
```

（若克隆时忘了加 `--recursive`，可直接运行 `git submodule update --init --recursive`，或打包后首次启动 `LandPPT.exe` 时会自动初始化 submodule。）

1. 双击 `Build-Shell.bat` 生成 `LandPPT.exe`（需要已安装 `uv`）。
2. 双击 `LandPPT.exe`：首次启动会自动检查并编译前端（需要 Node.js >= 22）、通过 `uv sync` 安装 `repo/.venv` 依赖，然后弹出桌面窗口渲染 LandPPT 界面。

## 首次使用与登录说明

- LandPPT 原生项目默认开启账号认证，打开首页会自动跳转到登录/注册页面。
- **不需要自己注册**：本地首次启动时已自动创建默认管理员账号：
  - 用户名：`admin`
  - 密码：`admin123`
  - （可在 `repo/.env` 的 `LANDPPT_BOOTSTRAP_ADMIN_*` 修改）
- 在内置桌面窗口登录一次后，会话会自动保存在 `data/webview_profile`，下次打开无需重复登录。
- 请在 `repo/.env` 中填写至少一个模型提供商的 API Key（或登录后在网页 `/ai-config` 页面配置）。

## 日常更新（壳子无需重新打包）

- **方式 A（窗口内菜单更新）**：点击顶部菜单 `工具 → 拉取 Git 更新并同步`，会自动执行 `git pull`，如有前端改动则重编前端并用 `uv sync` 同步依赖后重启服务。
- **方式 B（批处理/命令行更新）**：双击 `Update-LandPPT.bat` 或运行 `.\LandPPT.exe --update`。
- 更新 submodule 提交指针后，如需在当前壳子仓库记录新版本指针，执行 `git add repo && git commit -m "chore: bump LandPPT submodule"` 即可。

## 常用命令行参数

- `.\LandPPT.exe --no-gui`：不打开内置桌面窗口，在控制台启动服务并打开系统浏览器
- `.\LandPPT.exe --no-gui --no-browser`：纯后台控制台模式
- `.\LandPPT.exe --port 8080`：指定端口启动
- `.\LandPPT.exe --install-browser`：安装 Playwright Chromium 浏览器（用于 HTML / 客户端 PPTX / 视频导出）
- `.\LandPPT.exe --cli migrate`：透传命令到 `landppt.cli`
