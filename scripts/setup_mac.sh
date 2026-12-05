#!/usr/bin/env bash
# Prepare the macOS companion environment for VirtualLocation.
# Usage:  bash scripts/setup_mac.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
MAC_DIR="${PROJECT_ROOT}/mac"
VENV_DIR="${MAC_DIR}/.venv"

log() { printf '\n==> %s\n' "$1"; }
warn() { printf '\n[WARN] %s\n' "$1" >&2; }
die() { printf '\n[ERROR] %s\n' "$1" >&2; exit 1; }

if [[ "$(uname -s)" != "Darwin" ]]; then
  die "此脚本必须在 macOS 上运行。"
fi

log "检查 Xcode 命令行工具"
if ! xcode-select -p >/dev/null 2>&1; then
  die "未安装 Xcode 命令行工具，请先执行 xcode-select --install。"
fi
printf '命令行工具路径：%s\n' "$(xcode-select -p)"

log "检查 Python 3"
if ! command -v python3 >/dev/null 2>&1; then
  die "未找到 python3，请通过 Homebrew 或 Xcode 命令行工具安装。"
fi
PYTHON_VERSION="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
printf 'Python 版本：%s\n' "${PYTHON_VERSION}"

log "创建 Python 虚拟环境：${VENV_DIR}"
if [[ ! -d "${VENV_DIR}" ]]; then
  python3 -m venv "${VENV_DIR}"
else
  printf '虚拟环境已存在，跳过创建。\n'
fi
# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"

log "安装 Python 依赖"
python -m pip install --upgrade pip
python -m pip install -r "${MAC_DIR}/requirements.txt"

log "检查 pymobiledevice3"
if ! python -c 'import pymobiledevice3' >/dev/null 2>&1; then
  python -m pip install 'pymobiledevice3>=2.7,<3.0'
fi
if ! command -v pymobiledevice3 >/dev/null 2>&1; then
  die "pymobiledevice3 可执行文件不可用，请检查虚拟环境是否激活。"
fi
printf 'pymobiledevice3 路径：%s\n' "$(command -v pymobiledevice3)"

log "检查 usbmuxd 设备连接"
DEVICE_OUTPUT="$(pymobiledevice3 usbmux list 2>&1 || true)"
if [[ -z "${DEVICE_OUTPUT//[[:space:]]/}" ]]; then
  warn "未检测到 USB 设备。请用数据线连接 iPhone，并在设备上点按“信任此电脑”。"
else
  printf '%s\n' "${DEVICE_OUTPUT}"
fi

log "挂载开发者磁盘镜像（iOS 15.7 注入前置条件）"
if ! pymobiledevice3 mounter auto-mount; then
  warn "自动挂载失败。请确认 Xcode 已安装、设备已信任此电脑，并自行执行：pymobiledevice3 mounter auto-mount"
fi

log "完成"
printf '启动服务：\n  source %s/bin/activate && python %s/server.py\n' "${VENV_DIR}" "${MAC_DIR}"
printf '局域网地址示例： VL_HOST=0.0.0.0 VL_PORT=8765\n'
printf '填写到 iOS App 的地址： http://<本机局域网IP>:8765\n'
