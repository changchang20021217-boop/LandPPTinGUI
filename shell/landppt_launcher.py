"""
Standalone version-agnostic desktop shell for LandPPT (Git + uv + WebView2).

This launcher is compiled into LandPPT.exe with PyInstaller + pywebview (Edge
WebView2 on Windows). It manages the external `repo/` Git checkout, builds
frontend assets when needed, syncs Python dependencies via `uv`, and renders
the LandPPT web interface directly inside a native desktop window.
"""

from __future__ import annotations

import argparse
import ctypes
import html
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

GITHUB_REPO_URL = "https://github.com/sligter/LandPPT.git"
USER_AGENT = "LandPPT-Launcher/2.0"
RUNTIME_PYTHON_SPEC = "3.12"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def attach_or_alloc_console() -> None:
    """Attach to parent console (or allocate one) when running CLI actions from a windowed EXE."""
    if os.name != "nt":
        return
    kernel32 = ctypes.windll.kernel32
    has_stdout = sys.stdout is not None and getattr(sys.stdout, "fileno", lambda: -1)() >= 0
    if not has_stdout:
        attached = kernel32.AttachConsole(-1)
        if not attached:
            kernel32.AllocConsole()
        try:
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
        except OSError:
            pass
    try:
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def configure_console_encoding() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_repo_dir(app_dir: Path) -> Path:
    return app_dir / "repo"


def get_icon_path(app_dir: Path) -> Path | None:
    candidates: list[Path] = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "landppt.ico")
    candidates.append(Path(__file__).resolve().parent / "landppt.ico")
    candidates.append(app_dir / "shell" / "landppt.ico")
    for p in candidates:
        if p.is_file():
            return p
    return None


def find_executable(name: str, extra_candidates: list[Path] | None = None) -> str:
    found = shutil.which(name)
    if found:
        return found
    for candidate in extra_candidates or []:
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError(f"未找到 `{name}` 命令，请确认已正确安装并添加到 PATH。")


def find_uv_executable() -> str:
    return find_executable(
        "uv",
        [
            Path.home() / ".local" / "bin" / "uv.exe",
            Path.home() / ".cargo" / "bin" / "uv.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "uv.exe",
        ],
    )


def find_git_executable() -> str:
    return find_executable(
        "git",
        [
            Path(os.environ.get("ProgramFiles", "")) / "Git" / "cmd" / "git.exe",
        ],
    )


def find_npm_executable() -> str | None:
    return shutil.which("npm") or shutil.which("npm.cmd")


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path,
    quiet: bool = False,
    error_prefix: str = "命令执行失败",
) -> str:
    if quiet:
        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()
            raise RuntimeError(f"{error_prefix} (退出码 {res.returncode})\n{detail[-1500:]}")
        return (res.stdout or "").strip()

    res = subprocess.run(cmd, cwd=str(cwd))
    if res.returncode != 0:
        raise RuntimeError(f"{error_prefix} (退出码 {res.returncode})")
    return ""


def ensure_runtime_layout(app_dir: Path, repo_dir: Path, *, quiet: bool = False, log_cb=None) -> None:
    if not (repo_dir / ".git").exists():
        git_exe = find_git_executable()
        if (app_dir / ".gitmodules").is_file() and (app_dir / ".git").exists():
            msg = "[初始化] 正在初始化 LandPPT submodule (repo)..."
            if log_cb:
                log_cb(msg)
            elif not quiet:
                print(msg)
            run_cmd(
                [git_exe, "submodule", "update", "--init", "--recursive", "repo"],
                cwd=app_dir,
                quiet=quiet,
                error_prefix="git submodule update 失败",
            )
        else:
            msg = f"[初始化] 未检测到 repo 目录，正在克隆 {GITHUB_REPO_URL} ..."
            if log_cb:
                log_cb(msg)
            elif not quiet:
                print(msg)
            if repo_dir.is_dir() and not any(repo_dir.iterdir()):
                repo_dir.rmdir()
            run_cmd(
                [git_exe, "clone", GITHUB_REPO_URL, str(repo_dir)],
                cwd=app_dir,
                quiet=quiet,
                error_prefix="git clone 失败",
            )

    dirs = [
        app_dir / "data" / "webview_profile",
        app_dir / "logs",
        repo_dir / "data",
        repo_dir / "uploads",
        repo_dir / "research_reports",
        repo_dir / "temp",
        repo_dir / "temp" / "ai_responses_cache",
        repo_dir / "temp" / "style_genes_cache",
        repo_dir / "temp" / "summeryanyfile_cache",
        repo_dir / "temp" / "templates_cache",
    ]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)

    env_file = repo_dir / ".env"
    env_example = repo_dir / ".env.example"
    if not env_file.exists() and env_example.exists():
        content = env_example.read_text(encoding="utf-8")
        content = re.sub(r"(?m)^WORKERS=2\s*$", "WORKERS=1", content)
        env_file.write_text(content, encoding="utf-8")


def parse_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        values[key] = val
    return values


def get_venv_python(repo_dir: Path) -> Path:
    if os.name == "nt":
        return repo_dir / ".venv" / "Scripts" / "python.exe"
    return repo_dir / ".venv" / "bin" / "python"


def get_git_head(repo_dir: Path) -> str:
    git_exe = find_git_executable()
    res = subprocess.run(
        [git_exe, "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    if res.returncode != 0:
        return ""
    return res.stdout.strip()


def frontend_built(repo_dir: Path) -> bool:
    antd_dir = repo_dir / "src" / "landppt" / "web" / "static" / "antd"
    return antd_dir.is_dir() and any(antd_dir.iterdir())


def build_frontend(repo_dir: Path, *, install_deps: bool = False, quiet: bool = False, log_cb=None) -> None:
    npm_exe = find_npm_executable()
    if not npm_exe:
        if frontend_built(repo_dir):
            return
        raise RuntimeError("未找到 npm 命令且前端资源尚未编译，请先安装 Node.js (>=22)。")

    if install_deps or not (repo_dir / "frontend" / "node_modules").is_dir():
        msg = "[前端] 正在安装前端依赖 (npm ci)..."
        if log_cb:
            log_cb(msg)
        elif not quiet:
            print(msg)
        run_cmd(
            [npm_exe, "ci", "--prefix", "frontend", "--no-audit", "--no-fund"],
            cwd=repo_dir,
            quiet=quiet,
            error_prefix="npm ci 失败",
        )

    msg = "[前端] 正在编译前端资源 (npm run build)..."
    if log_cb:
        log_cb(msg)
    elif not quiet:
        print(msg)
    run_cmd(
        [npm_exe, "run", "build", "--prefix", "frontend"],
        cwd=repo_dir,
        quiet=quiet,
        error_prefix="前端构建失败",
    )


def sync_runtime(
    repo_dir: Path,
    uv_exe: str,
    *,
    force: bool = False,
    rebuild_frontend: bool = False,
    install_frontend_deps: bool = False,
    quiet: bool = False,
    log_cb=None,
) -> None:
    venv_python = get_venv_python(repo_dir)
    stamp_file = repo_dir / ".venv" / ".landppt_git_stamp"
    current_head = get_git_head(repo_dir)
    previous_head = stamp_file.read_text(encoding="utf-8").strip() if stamp_file.is_file() else ""

    if rebuild_frontend or not frontend_built(repo_dir):
        build_frontend(repo_dir, install_deps=install_frontend_deps, quiet=quiet, log_cb=log_cb)

    needs_sync = force or (not venv_python.is_file()) or (current_head != previous_head)
    if not needs_sync:
        return

    msg = "[环境] 正在使用 uv 同步 Python 依赖..."
    if log_cb:
        log_cb(msg)
    elif not quiet:
        print(msg)

    cmd = [uv_exe, "sync", "--python", RUNTIME_PYTHON_SPEC, "--no-dev"]
    if (repo_dir / "uv.lock").is_file() and not force:
        cmd.append("--frozen")

    try:
        run_cmd(cmd, cwd=repo_dir, quiet=quiet, error_prefix="uv sync 执行失败")
    except RuntimeError:
        if "--frozen" in cmd:
            cmd.remove("--frozen")
            run_cmd(cmd, cwd=repo_dir, quiet=quiet, error_prefix="uv sync 执行失败")
        else:
            raise

    if current_head:
        stamp_file.parent.mkdir(parents=True, exist_ok=True)
        stamp_file.write_text(current_head, encoding="utf-8")

    msg_done = "[环境] 依赖同步完成。"
    if log_cb:
        log_cb(msg_done)
    elif not quiet:
        print(msg_done)


def online_update(repo_dir: Path, uv_exe: str, *, quiet: bool = False, log_cb=None) -> str:
    def emit(msg: str) -> None:
        if log_cb:
            log_cb(msg)
        elif not quiet:
            print(msg)

    git_exe = find_git_executable()
    old_head = get_git_head(repo_dir)

    emit("[更新] 正在从 GitHub 拉取最新代码 (git pull)...")
    run_cmd([git_exe, "-C", str(repo_dir), "fetch", "origin"], cwd=repo_dir, quiet=quiet, error_prefix="git fetch 失败")

    # Submodules start in detached HEAD; attach to master or fast-forward target branch safely.
    branch_probe = subprocess.run(
        [git_exe, "-C", str(repo_dir), "symbolic-ref", "-q", "--short", "HEAD"],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
    )
    if branch_probe.returncode != 0 or not branch_probe.stdout.strip():
        run_cmd(
            [git_exe, "-C", str(repo_dir), "checkout", "-B", "master", "origin/master"],
            cwd=repo_dir,
            quiet=quiet,
            error_prefix="切换 master 分支失败",
        )
    else:
        branch = branch_probe.stdout.strip()
        run_cmd(
            [git_exe, "-C", str(repo_dir), "pull", "--ff-only", "origin", branch],
            cwd=repo_dir,
            quiet=quiet,
            error_prefix="git pull 失败",
        )

    new_head = get_git_head(repo_dir)
    if old_head and new_head == old_head:
        emit(f"[更新] 本地已是最新提交 ({new_head[:7]})。")
        sync_runtime(repo_dir, uv_exe, force=False, quiet=quiet, log_cb=log_cb)
        return f"已是最新版本 ({new_head[:7]})"

    changed_files = ""
    if old_head and new_head:
        changed_files = run_cmd(
            [git_exe, "-C", str(repo_dir), "diff", "--name-only", old_head, new_head],
            cwd=repo_dir,
            quiet=True,
            error_prefix="git diff 失败",
        )

    changed_list = [line.strip() for line in changed_files.splitlines() if line.strip()]
    need_frontend_build = (not frontend_built(repo_dir)) or any(f.startswith("frontend/") for f in changed_list)
    need_npm_ci = any(f in ("frontend/package.json", "frontend/package-lock.json") for f in changed_list)

    sync_runtime(
        repo_dir,
        uv_exe,
        force=True,
        rebuild_frontend=need_frontend_build,
        install_frontend_deps=need_npm_ci,
        quiet=quiet,
        log_cb=log_cb,
    )
    emit(f"[更新] 已更新到提交 {new_head[:7]}，壳子无需任何修改。")
    return f"已更新至 {new_head[:7]}"


def install_playwright_chromium(repo_dir: Path) -> int:
    venv_python = get_venv_python(repo_dir)
    print("[浏览器] 正在安装 Playwright Chromium（用于 HTML/客户端 PPTX/视频导出）...")
    res = subprocess.run([str(venv_python), "-m", "playwright", "install", "chromium"], cwd=str(repo_dir))
    if res.returncode != 0:
        print("[提示] 若直连下载较慢或失败，可尝试使用国内镜像:")
        print("       set PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright && LandPPT.exe --install-browser")
    return res.returncode


def build_server_config(repo_dir: Path, args: argparse.Namespace) -> dict:
    env_cfg = parse_env_file(repo_dir / ".env")

    def get_cfg(key: str, default: str) -> str:
        return os.environ.get(key) or env_cfg.get(key) or default

    host = args.host or get_cfg("HOST", "0.0.0.0")
    port = int(args.port or get_cfg("PORT", "8000"))
    log_level = get_cfg("LOG_LEVEL", "info").lower()
    reload_flag = get_cfg("RELOAD", "false").lower() in ("true", "1", "yes", "on")
    workers = int(get_cfg("WORKERS", "1"))
    if workers > 1 and reload_flag:
        reload_flag = False
    try:
        timeout_worker_healthcheck = max(5, int(get_cfg("UVICORN_TIMEOUT_WORKER_HEALTHCHECK", "60")))
    except ValueError:
        timeout_worker_healthcheck = 60

    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    browser_url = f"http://{browser_host}:{port}"
    src_dir = str(repo_dir / "src")

    runner_code = (
        "import os, sys, uvicorn; "
        f"sys.path.insert(0, {src_dir!r}); "
        "from dotenv import load_dotenv; load_dotenv('.env', override=False); "
        f"cfg = dict(app='landppt.main:app', host={host!r}, port={port!r}, "
        f"reload={reload_flag!r}, log_level={log_level!r}, access_log=True, "
        f"timeout_worker_healthcheck={timeout_worker_healthcheck!r}); "
        + (f"cfg['workers'] = {workers!r}; " if workers > 1 else "")
        + "uvicorn.run(**cfg)"
    )
    return {
        "host": host,
        "port": port,
        "browser_url": browser_url,
        "runner_code": runner_code,
    }


def wait_for_health(url: str, stop_event: threading.Event, proc: subprocess.Popen | None = None, timeout: float = 90.0) -> bool:
    health_url = f"{url.rstrip('/')}/health"
    deadline = time.monotonic() + timeout
    while not stop_event.is_set() and time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            req = urllib.request.Request(health_url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        stop_event.wait(0.4)
    return False


def stop_backend_process(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
        )
    else:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def render_status_html(title: str, subtitle: str, *, detail: str = "", error: bool = False) -> str:
    accent = "#ef4444" if error else "#4f46e5"
    spinner_css = "" if error else "<div class='spinner'></div>"
    detail_html = f"<pre>{html.escape(detail)}</pre>" if detail else ""
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>LandPPT</title>
<style>
  body {{
    margin: 0; font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
    background: linear-gradient(135deg, #f8fafc 0%, #eef2ff 100%);
    color: #0f172a; display: flex; align-items: center; justify-content: center;
    min-height: 100vh; padding: 24px; box-sizing: border-box;
  }}
  .card {{
    background: #ffffff; border-radius: 16px; padding: 36px 40px;
    max-width: 640px; width: 100%; box-shadow: 0 20px 50px rgba(15, 23, 42, 0.08);
    border: 1px solid #e2e8f0; text-align: center;
  }}
  .badge {{
    display: inline-block; padding: 4px 12px; border-radius: 999px;
    font-size: 12px; font-weight: 600; color: {accent};
    background: rgba(79, 70, 229, 0.08); margin-bottom: 16px;
  }}
  .spinner {{
    width: 38px; height: 38px; margin: 0 auto 20px;
    border: 3px solid #e2e8f0; border-top-color: {accent};
    border-radius: 50%; animation: spin 0.85s linear infinite;
  }}
  @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
  h1 {{ margin: 0 0 10px; font-size: 22px; font-weight: 600; }}
  p {{ margin: 0; color: #475569; font-size: 14px; line-height: 1.6; }}
  pre {{
    margin: 20px 0 0; padding: 14px; background: #0f172a; color: #e2e8f0;
    border-radius: 10px; text-align: left; font-size: 12px; line-height: 1.5;
    max-height: 260px; overflow: auto; white-space: pre-wrap; word-break: break-word;
  }}
</style>
</head>
<body>
  <div class="card">
    <div class="badge">LandPPT 桌面壳子 (Git + uv)</div>
    {spinner_css}
    <h1>{html.escape(title)}</h1>
    <p>{html.escape(subtitle)}</p>
    {detail_html}
  </div>
</body>
</html>"""


def launch_desktop_webview(app_dir: Path, repo_dir: Path, args: argparse.Namespace) -> int:
    import webview
    import webview.menu as wm

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

    ensure_runtime_layout(app_dir, repo_dir, quiet=True)
    cfg = build_server_config(repo_dir, args)
    log_path = app_dir / "logs" / "landppt.log"
    icon_path = get_icon_path(app_dir)

    state: dict = {
        "proc": None,
        "log_handle": None,
        "stop": threading.Event(),
        "url": cfg["browser_url"],
        "busy": False,
    }

    def open_path(path: Path) -> None:
        if os.name == "nt" and path.exists():
            os.startfile(str(path))

    def start_backend(window) -> bool:
        venv_python = get_venv_python(repo_dir)
        child_env = os.environ.copy()
        child_env["PYTHONUTF8"] = "1"
        child_env["PYTHONIOENCODING"] = "utf-8"

        if state["log_handle"] is not None:
            try:
                state["log_handle"].close()
            except Exception:
                pass
        log_handle = log_path.open("w", encoding="utf-8", errors="replace")
        state["log_handle"] = log_handle

        proc = subprocess.Popen(
            [str(venv_python), "-c", cfg["runner_code"]],
            cwd=str(repo_dir),
            env=child_env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        state["proc"] = proc

        if wait_for_health(cfg["browser_url"], state["stop"], proc=proc, timeout=90.0):
            if not state["stop"].is_set():
                window.load_url(cfg["browser_url"])
            return True

        if not state["stop"].is_set():
            tail = ""
            if log_path.is_file():
                lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                tail = "\n".join(lines[-35:])
            window.load_html(
                render_status_html(
                    "LandPPT 服务启动失败",
                    f"请检查端口 {cfg['port']} 是否被占用，或查看 logs/landppt.log。",
                    detail=tail,
                    error=True,
                )
            )
        return False

    def boot_worker(window) -> None:
        try:
            window.load_html(render_status_html("正在准备运行环境...", "正在检查源码、前端资源与 uv 虚拟环境..."))
            ensure_runtime_layout(
                app_dir,
                repo_dir,
                quiet=True,
                log_cb=lambda m: window.load_html(render_status_html("正在初始化仓库...", m)),
            )
            uv_exe = find_uv_executable()
            sync_runtime(
                repo_dir,
                uv_exe,
                force=args.sync,
                quiet=True,
                log_cb=lambda m: window.load_html(render_status_html("正在同步运行环境...", m)),
            )
            if state["stop"].is_set():
                return
            window.load_html(render_status_html("正在启动 LandPPT 服务...", f"即将加载界面：{cfg['browser_url']}"))
            start_backend(window)
        except Exception as exc:
            if not state["stop"].is_set():
                window.load_html(
                    render_status_html("初始化失败", "运行环境准备出错，请查看下方详情。", detail=str(exc), error=True)
                )

    def trigger_update(window) -> None:
        if state["busy"]:
            return
        state["busy"] = True

        def _worker() -> None:
            try:
                window.load_html(render_status_html("正在检查 Git 更新...", "正在从 GitHub 拉取最新提交..."))
                stop_backend_process(state["proc"])
                state["proc"] = None
                uv_exe = find_uv_executable()
                summary = online_update(
                    repo_dir,
                    uv_exe,
                    quiet=True,
                    log_cb=lambda m: window.load_html(render_status_html("正在更新 LandPPT...", m)),
                )
                window.load_html(render_status_html(summary, "正在重新启动 LandPPT 服务..."))
                start_backend(window)
            except Exception as exc:
                window.load_html(render_status_html("更新失败", "可尝试重新运行或检查网络。", detail=str(exc), error=True))
            finally:
                state["busy"] = False

        threading.Thread(target=_worker, daemon=True).start()

    window = webview.create_window(
        "LandPPT",
        html=render_status_html("正在启动 LandPPT...", "正在初始化桌面窗口..."),
        width=1360,
        height=860,
        min_size=(960, 640),
        text_select=True,
        zoomable=True,
    )

    menu_items = [
        wm.Menu(
            "页面",
            [
                wm.MenuAction("回到首页", lambda: window.load_url(cfg["browser_url"])),
                wm.MenuAction("刷新页面", lambda: window.evaluate_js("location.reload()")),
                wm.MenuSeparator(),
                wm.MenuAction("在浏览器中打开", lambda: webbrowser.open(cfg["browser_url"])),
            ],
        ),
        wm.Menu(
            "工具",
            [
                wm.MenuAction("拉取 Git 更新并同步", lambda: trigger_update(window)),
                wm.MenuSeparator(),
                wm.MenuAction("打开配置文件 (.env)", lambda: open_path(repo_dir / ".env")),
                wm.MenuAction("打开运行日志", lambda: open_path(log_path)),
                wm.MenuAction("打开源码目录 (repo)", lambda: open_path(repo_dir)),
            ],
        ),
    ]

    def on_closed() -> None:
        state["stop"].set()
        stop_backend_process(state["proc"])
        if state["log_handle"] is not None:
            try:
                state["log_handle"].close()
            except Exception:
                pass

    window.events.closed += on_closed

    try:
        webview.start(
            func=boot_worker,
            args=(window,),
            gui="edgechromium",
            private_mode=False,
            storage_path=str(app_dir / "data" / "webview_profile"),
            menu=menu_items,
            icon=str(icon_path) if icon_path else None,
        )
    finally:
        on_closed()

    return 0


def launch_headless_server(repo_dir: Path, args: argparse.Namespace) -> int:
    venv_python = get_venv_python(repo_dir)
    cfg = build_server_config(repo_dir, args)

    print("=" * 60)
    print("LandPPT Launcher (Git + uv 壳子 · 控制台模式)")
    print(f"源码目录: {repo_dir}")
    print(f"监听地址: {cfg['host']}:{cfg['port']}")
    print(f"访问地址: {cfg['browser_url']}")
    print("按 Ctrl+C 或关闭窗口可停止服务")
    print("=" * 60)

    stop_event = threading.Event()
    if not args.no_browser:
        def _open() -> None:
            if wait_for_health(cfg["browser_url"], stop_event, timeout=90.0):
                webbrowser.open(cfg["browser_url"])

        threading.Thread(target=_open, daemon=True).start()

    child_env = os.environ.copy()
    child_env["PYTHONUTF8"] = "1"
    child_env["PYTHONIOENCODING"] = "utf-8"

    try:
        proc = subprocess.run([str(venv_python), "-c", cfg["runner_code"]], cwd=str(repo_dir), env=child_env)
        return proc.returncode
    except KeyboardInterrupt:
        print("\n[停止] 正在关闭 LandPPT 服务...")
        return 0
    finally:
        stop_event.set()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="LandPPT",
        description="LandPPT 独立桌面壳子（内置 WebView2 渲染 + Git/uv 热更新）",
    )
    parser.add_argument("--update", "-u", action="store_true", help="从 GitHub 拉取最新代码并同步前端与 uv 环境")
    parser.add_argument("--sync", action="store_true", help="强制重新同步 repo 的前端与 uv 环境")
    parser.add_argument("--install-browser", action="store_true", help="安装 Playwright Chromium 浏览器组件")
    parser.add_argument("--no-gui", action="store_true", help="不打开内置桌面窗口，仅启动后台服务并输出控制台日志")
    parser.add_argument("--no-browser", action="store_true", help="配合 --no-gui 使用：启动后不自动打开系统浏览器")
    parser.add_argument("--host", help="覆盖监听地址 (默认读取 .env 或 0.0.0.0)")
    parser.add_argument("--port", type=int, help="覆盖端口 (默认读取 .env 或 8000)")
    parser.add_argument(
        "--cli",
        nargs=argparse.REMAINDER,
        help="透传参数到 landppt.cli (例如: --cli migrate)",
    )
    return parser


def main() -> int:
    raw_argv = sys.argv[1:]
    cli_flags = {"-h", "--help", "-u", "--update", "--sync", "--install-browser", "--no-gui", "--cli"}
    wants_console = any(arg in cli_flags for arg in raw_argv)
    if wants_console:
        attach_or_alloc_console()
    else:
        configure_console_encoding()

    parser = build_parser()
    args = parser.parse_args()

    app_dir = get_app_dir()
    repo_dir = get_repo_dir(app_dir)
    os.chdir(app_dir)

    try:
        if not args.update and not args.install_browser and args.cli is None and not args.no_gui:
            return launch_desktop_webview(app_dir, repo_dir, args)

        ensure_runtime_layout(app_dir, repo_dir, quiet=False)
        uv_exe = find_uv_executable()

        if args.update:
            online_update(repo_dir, uv_exe)
            return 0

        sync_runtime(repo_dir, uv_exe, force=args.sync)

        if args.install_browser:
            return install_playwright_chromium(repo_dir)

        if args.cli is not None:
            venv_python = get_venv_python(repo_dir)
            child_env = os.environ.copy()
            child_env["PYTHONPATH"] = str(repo_dir / "src")
            cmd = [str(venv_python), "-m", "landppt.cli", *args.cli]
            return subprocess.run(cmd, cwd=str(repo_dir), env=child_env).returncode

        return launch_headless_server(repo_dir, args)
    except Exception as exc:
        if wants_console and sys.stderr is not None:
            print(f"\n[错误] {exc}", file=sys.stderr)
            if getattr(sys, "frozen", False) and sys.stdin and sys.stdin.isatty():
                input("\n按回车键退出...")
        elif os.name == "nt":
            ctypes.windll.user32.MessageBoxW(0, str(exc), "LandPPT 启动错误", 0x10)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
