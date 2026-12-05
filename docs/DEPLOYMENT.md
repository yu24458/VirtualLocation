# 部署与自签指南

> 合规提醒：本方案**仅供个人开发调试与自签测试**，不得上架 App Store。请确保遵守目标应用服务条款与所在地法律法规。

## 一、前置条件

| 项目 | 要求 |
| --- | --- |
| macOS | 建议 macOS 13+（使用 `xcrun devicectl` 需 Xcode 15+） |
| Xcode | 已安装并通过 `xcode-select -p` 指向正确开发者目录 |
| Apple 开发者账号 | 个人/组织均可，需要可用 **Team ID**（免费账号证书 7 天过期，不建议） |
| iPhone | iOS 15.7 或更低，USB 数据线连接 |
| Python | 3.9+ |
| 网络 | Mac 与 iPhone 处于同一局域网（iPhone 用 Wi-Fi 访问 Mac 的 HTTP 服务） |

## 二、Mac 端环境准备

```bash
cd VirtualLocation
bash scripts/setup_mac.sh
```

脚本会依次：检查 Xcode 命令行工具 → 创建 `mac/.venv` → 安装 `requirements.txt` → 确认 pymobiledevice3 → 列出 USB 设备 → 执行开发者磁盘镜像挂载。

若自动挂载失败，手动执行：

```bash
source mac/.venv/bin/activate
pymobiledevice3 mounter auto-mount
```

### 设备信任此电脑

首次连接 iPhone 时会弹出「要信任此电脑吗？」，点「信任」并输入锁屏密码。若之前点过「不信任」：设置 > 通用 > 传输或还原 iPhone > 还原 > 还原位置与隐私，然后重新插拔。

确认设备可见：

```bash
pymobiledevice3 usbmux list
```

把输出中的 UDID 记录下来，后面配置 `VL_DEVICE_UDID` 与安装脚本都要用。

## 三、配置并启动服务

```bash
source scripts/config.sample.env
# 编辑环境变量，至少设置目标设备
export VL_DEVICE_UDID="00008030-001A2B3C4D5E6F70"
export VL_HOST="0.0.0.0"
export VL_PORT="8765"
python mac/server.py
```

查询 Mac 局域网 IP：

```bash
ipconfig getifaddr en0    # Wi-Fi 通常 en0，有线可能 en1
```

假设得到 `192.168.1.20`，则在 iOS App 里填写 `http://192.168.1.20:8765`。

验证服务：

```bash
curl http://127.0.0.1:8765/health
curl http://127.0.0.1:8765/devices
```

防火墙：macOS「系统设置 > 网络 > 防火墙」若开启，需要允许 Python/终端入站连接，否则 App 会报「无法连接 Mac 服务」。

## 四、Xcode 自签配置

1. 用 Xcode 打开 `ios/VirtualLocation.xcodeproj`。
2. 选中 `VirtualLocation` target → **Signing & Capabilities**：
   - 勾选 **Automatically manage signing**。
   - Team 选择你的 Apple 开发者团队。
   - Bundle Identifier 改成你自己的唯一标识（与脚本 `BUNDLE_ID` 保持一致）。
3. 选择连接的 iPhone 作为运行目标，先 `Cmd+R` 编译运行一次，确认安装成功。
4. 设备上信任证书：设置 > 通用 > VPN与设备管理（或「设备管理」）> 你的开发者证书 > 信任。
5. iOS 15.7 没有「开发者模式」开关（该开关自 iOS 16 引入），无需开启；但需要设备信任此电脑与信任证书。

## 五、命令行编译安装

```bash
TEAM_ID=你的TeamID \
DEVICE_UDID=00008030-001A2B3C4D5E6F70 \
BUNDLE_ID=com.yourname.VirtualLocation \
bash scripts/build_and_install.sh
```

脚本使用 `xcodebuild ... CODE_SIGN_STYLE=Automatic DEVELOPMENT_TEAM=...` 编译，安装优先用 `xcrun devicectl device install app`，失败时回退 `ideviceinstaller -u <UDID> -i <app>`。

依赖回退安装：

```bash
brew install libimobiledevice    # 提供 ideviceinstaller
```

## 六、iOS App 内首次配置

1. 打开 App → 「Mac 服务与权限设置」。
2. 填写 `http://Mac局域网IP:8765`，点「保存并连接」。
3. 点「检查服务健康」，应显示 `pymobiledevice3_available = true`。
4. 点「刷新设备列表」，确认列出目标 iPhone 且 iOS 版本为 15.7。
5. 点「申请位置权限」并选择「使用 App 期间」。
6. 若弹出「本地网络」权限提示，请选择允许（App 需要访问局域网 Mac 服务）。
7. 返回首页，输入/选择坐标，点「开启虚拟定位」。

## 七、状态判定说明

- 开关状态由 Mac 服务 `/status` 决定，**服务端为准**。
- 服务不可达时显示「离线（上次已知状态：...）」，**不会误报已开启**。
- 「已生效」判定：iOS 侧 `CLLocationManager` 读取当前位置，与目标直线距离 ≤ 500 米。显示为「生效待确认」时表示偏差仍大于阈值（室内 GPS 精度可能导致，可稍等或移动至窗边）。

## 八、常见错误排查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| App 显示「无法连接 Mac 服务」 | IP/端口错误、防火墙、不同网络 | 核对 App 地址与 `ipconfig getifaddr`；关闭防火墙或放行 Python；确认 iPhone Wi-Fi 与 Mac 同网段 |
| `DEVICE_NOT_CONNECTED` | 设备未连接或未信任 | 重插数据线，设备点「信任」，执行 `pymobiledevice3 usbmux list` |
| `PYMOBILEDEVICE3_MISSING` | 未安装或虚拟环境未激活 | 重跑 `scripts/setup_mac.sh` |
| `IOS_VERSION_UNSUPPORTED` | 设备为 iOS 17+ | 本项目不支持，需另行实现 RSD 隧道 |
| `INJECTION_FAILED` + 进程退出 | 开发者镜像未挂载 / 系统限制 | `pymobiledevice3 mounter auto-mount`，查看 `/status` 的 `error` 字段中的 stderr |
| 状态为「进程已退出」 | 注入子进程被系统杀掉 | 在 App 中关闭后重新开启；检查后台进程保活与低电量限制 |
| 一直「生效待确认」 | 定位精度不足或偏差过大 | 确认目标坐标正确，等待几秒；到室外观察偏差数值 |
| 安装时报签名错误 | Team ID / Bundle ID 不匹配或证书过期 | 在 Xcode Signing & Capabilities 重新选择 Team，确认设备已信任证书 |
| 位置权限被拒 | 用户点了「不允许」 | 设置 > 隐私与安全性 > 位置服务 > 本 App 改为「使用 App 期间」，或点 App 内「前往系统设置」 |

## 九、停止使用

在 App 中点「关闭虚拟定位」（等价于终止注入进程 + `clear`）。也可在 Mac 上手动执行：

```bash
pymobiledevice3 developer simulate-location clear
```

## 十、Windows 用户：云端编译 IPA + 爱思助手自签安装（无需 Mac）

**原理**：Swift 的 iOS 交叉编译只能在 macOS 上进行（iOS SDK 仅随 Xcode 分发，Windows 的 Swift 工具链无法编译 iOS 目标），因此 Windows 本地无法从本仓库源码直接产出 IPA。本仓库提供 GitHub Actions workflow（`.github/workflows/build-ipa.yml`），利用 GitHub 免费 macOS 云端机器执行 Xcode 编译，产出**未签名 IPA**；下载后用爱思助手等工具以你自己的 Apple ID 重签安装，全程不需要 Mac。

### 10.1 生成未签名 IPA

1. 在 GitHub 上新建仓库。**public 仓库免费且 macOS runner 不限时长**；私有仓库也可（每月 2000 分钟免费额度，macOS 按 10 倍费率折算，构建一次约耗 50 分钟额度，够用但 public 更省心）。
2. 从 Windows 推送本仓库：
   ```bash
   git remote add origin https://github.com/<你的用户名>/<仓库名>.git
   git push -u origin main
   ```
   凭证二选一：安装 GitHub CLI（`winget install GitHub.cli`）后 `gh auth login`；或在 HTTPS 推送时用 Personal Access Token 充当密码（Settings → Developer settings → Tokens）。
3. 打开仓库 → **Actions** → 「Build unsigned IPA」。push 到 main/master 会自动触发，也可在 Actions 页手动 `workflow_dispatch` 运行。
4. 运行成功后，在该次运行页面底部 **Artifacts** 下载 `VirtualLocation-unsigned-ipa`，解压得到 `VirtualLocation-unsigned.ipa`。

若手头有 Mac，也可直接本地产出同样结果：

```bash
bash scripts/build_unsigned_ipa.sh   # 产出 <仓库根>/VirtualLocation-unsigned.ipa
```

### 10.2 爱思助手自签安装

1. iPhone 数据线连接 Windows，爱思助手识别设备；首次连接在手机上点「信任此电脑」。
2. 爱思助手 → 工具箱 → 「IPA 自签安装」（或「自签」）：选择 `VirtualLocation-unsigned.ipa`，登录你的 Apple ID（**普通个人 Apple ID 即可，无需付费开发者账号**），选择对应证书，点「自签并安装」。
3. 安装完成后进入 **设置 → 通用 → VPN 与设备管理**，信任对应的开发者证书（你的 Apple ID）。
4. iOS 15.7 无需「开发者模式」（iOS 16+ 才有该开关），信任证书后即可打开 App。

### 10.3 注意事项

- **免费 Apple ID 证书 7 天过期**，过期后 App 无法打开，需在爱思助手中重新自签安装；每个免费账号最多注册 3 个 App ID、绑定 3 台设备。付费开发者账号（USD 99/年）证书有效期 1 年。
- 爱思助手解决的是**安装与重签**问题。本 App 的虚拟定位仍依赖 **Mac 端服务**（`mac/server.py` + pymobiledevice3 经 USB 注入，见第二、三章），爱思助手自带的「虚拟定位」功能与本 App 无关。
- 若爱思重签时报 entitlements/签名冲突，勾选「重新签名/移除原签名」后重试。
