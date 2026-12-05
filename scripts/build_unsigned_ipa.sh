#!/usr/bin/env bash
# 构建“未签名 IPA”（unsigned IPA）。
#
# 产物不含任何代码签名，交给爱思助手 / AltStore / Sideloadly 用你自己的
# Apple ID 重签后安装。仅可在 macOS 上运行（iOS SDK 仅随 Xcode 分发）。
#
# 用法：
#   bash scripts/build_unsigned_ipa.sh
# 产物：
#   <仓库根>/VirtualLocation-unsigned.ipa

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD_DIR="$ROOT/build"
DIST_DIR="$ROOT/dist"
# With an explicit CONFIGURATION_BUILD_DIR the .app lands directly in
# $BUILD_DIR (no Release-iphoneos suffix); locate it robustly.
APP_PATH="$(find "$BUILD_DIR" -type d -name 'VirtualLocation.app' -print -quit)"
IPA_PATH="$ROOT/VirtualLocation-unsigned.ipa"

echo "==> 检查 Xcode"
xcodebuild -version

echo "==> 编译 VirtualLocation（Release / iphoneos / 免签名）"
xcodebuild \
  -project "$ROOT/ios/VirtualLocation.xcodeproj" \
  -target VirtualLocation \
  -configuration Release \
  -sdk iphoneos \
  build \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGN_IDENTITY="" \
  CODE_SIGNING_REQUIRED=NO \
  CONFIGURATION_BUILD_DIR="$BUILD_DIR"

if [ ! -d "$APP_PATH" ]; then
  echo "错误：未找到编译产物 $APP_PATH" >&2
  exit 1
fi

echo "==> 校验产物架构（应包含 arm64）"
file "$APP_PATH/VirtualLocation"

echo "==> 打包 Payload -> IPA"
rm -rf "$DIST_DIR" "$IPA_PATH"
mkdir -p "$DIST_DIR/Payload"
cp -R "$APP_PATH" "$DIST_DIR/Payload/"
(cd "$DIST_DIR" && zip -qry "$IPA_PATH" Payload)

echo "==> 完成：$IPA_PATH"
ls -lh "$IPA_PATH"
echo "下一步：用爱思助手「IPA 自签安装」选择该文件，登录 Apple ID 重签后安装。"
