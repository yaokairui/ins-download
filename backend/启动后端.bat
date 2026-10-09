@echo off
title INS 下载后端
cd /d "%~dp0"

if not exist ".venv\Scripts\uvicorn.exe" (
  echo [缺少运行环境] 这台机器还没装好后端的依赖，先照 README「1. 跑后端」做一遍：
  echo     cd /d E:\project\ins\backend
  echo     python -m venv .venv
  echo     .venv\Scripts\pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

echo 正在启动 INS 下载后端...
echo   本机网页版  http://127.0.0.1:8000/app/
echo   手机要填    http://192.168.0.96:8000   （写进 miniprogram\config.js 那一行）
echo.
echo 这个窗口本身就是日志，出问题时看它最后几行。
echo 关掉这个窗口就等于后端停止，手机和同事都连不上；要出门用还得另开隧道窗口。
echo 想把日志留到文件里，就用 README 重启清单里那条带重定向的命令。
echo.

.venv\Scripts\uvicorn.exe --app-dir . app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers

echo.
echo 后端已退出。最常见的原因是 8000 端口已经被占用，那说明后端已经在别的窗口里跑着了，
echo 不用重复启动；要重启就先关掉原来那个窗口再双击这里。
pause
