#!/usr/bin/env bash
# Build and install the self-signed VirtualLocation app onto a USB iOS device.
#
# Required environment variables:
#   TEAM_ID       Your Apple Developer Team ID, e.g. ABC123DEFG
#   DEVICE_UDID   Target device UDID (must match VL_DEVICE_UDID on the Mac service)
#
# Optional environment variables:
#   BUNDLE_ID     Defaults to com.example.VirtualLocation
#   CONFIGURATION Defaults to Debug
#   DERIVED_DATA  Defaults to <project>/build/DerivedData
#
# Usage:
#   TEAM_ID=ABC123DEFG DEVICE_UDID=00008030-... bash scripts/build_and_install.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
IOS_DIR="${PROJECT_ROOT}/ios"
PROJECT_PATH="${IOS_DIR}/VirtualLocation.xcodeproj"
SCHEME="VirtualLocation"
BUNDLE_ID="${BUNDLE_ID:-com.example.VirtualLocation}"
CONFIGURATION="${CONFIGURATION:-Debug}"
DERIVED_DATA="${DERIVED_DATA:-${PROJECT_ROOT}/build/DerivedData}"
PRODUCTS_DIR="${DERIVED_DATA}/Build/Products/${CONFIGURATION}-iphoneos"
APP_PATH="${PRODUCTS_DIR}/${SCHEME}.app"

log() { printf '\n==> %s\n' "$1"; }
warn() { printf '\n[WARN] %s\n' "$1" >&2; }
die() { printf '\n[ERROR] %s\n' "$1" >&2; exit 1; }

if [[ "$(uname -s)" != "Darwin" ]]; then
  die "此脚本必须在 macOS 上配合 Xcode 使用。"
fi
if [[ -z "${TEAM_ID:-}" ]]; then
  die "请设置 TEAM_ID，例如：TEAM_ID=ABC123DEFG bash scripts/build_and_install.sh"
fi
if [[ -z "${DEVICE_UDID:-}" ]]; then
  die "请设置 DEVICE_UDID，可用 pymobiledevice3 usbmux list 查看。"
fi
if [[ ! -d "${PROJECT_PATH}" ]]; then
  die "未找到 Xcode 工程：${PROJECT_PATH}"
fi
if ! command -v xcodebuild >/dev/null 2>&1; then
  die "未找到 xcodebuild，请安装 Xcode 并选择正确的开发者目录。"
fi

log "清理旧构建产物"
rm -rf "${DERIVED_DATA}"

log "自签编译 ${SCHEME} (${CONFIGURATION})"
xcodebuild \
  -project "${PROJECT_PATH}" \
  -scheme "${SCHEME}" \
  -configuration "${CONFIGURATION}" \
  -sdk iphoneos \
  -derivedDataPath "${DERIVED_DATA}" \
  -destination "platform=iOS,id=${DEVICE_UDID}" \
  -allowProvisioningUpdates \
  CODE_SIGN_STYLE=Automatic \
  DEVELOPMENT_TEAM="${TEAM_ID}" \
  PRODUCT_BUNDLE_IDENTIFIER="${BUNDLE_ID}" \
  IPHONEOS_DEPLOYMENT_TARGET=15.7 \
  build

if [[ ! -d "${APP_PATH}" ]]; then
  die "编译成功但未找到 App 包：${APP_PATH}"
fi

log "安装到设备 ${DEVICE_UDID}"
INSTALLED=0

if command -v xcrun >/dev/null 2>&1 && xcrun devicectl --help >/dev/null 2>&1; then
  if xcrun devicectl device install app --device "${DEVICE_UDID}" "${APP_PATH}"; then
    INSTALLED=1
  else
    warn "devicectl 安装失败，尝试 ideviceinstaller 回退方案。"
  fi
fi

if [[ "${INSTALLED}" -eq 0 ]] && command -v ideviceinstaller >/dev/null 2>&1; then
  if ideviceinstaller -u "${DEVICE_UDID}" -i "${APP_PATH}"; then
    INSTALLED=1
  else
    warn "ideviceinstaller 安装失败。"
  fi
fi

if [[ "${INSTALLED}" -eq 0 ]]; then
  die "没有可用的安装方式。请安装 Xcode 15+（提供 xcrun devicectl）或执行 brew install libimobiledevice 获取 ideviceinstaller 后重试。App 包已保留在 ${APP_PATH}"
fi

log "安装完成"
printf 'Bundle ID: %s\n' "${BUNDLE_ID}"
printf '请在设备上信任企业级开发者证书：设置 > 通用 > VPN与设备管理 > 开发者 App。\n'
printf '首次启动请允许局域网访问通知中的“本地网络”权限，并允许位置权限。\n'
