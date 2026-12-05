# VirtualLocation（iOS 15.7 虚拟定位）

面向 iOS 15.7 的**纯虚拟定位**工具：iOS App 负责选点、开关和状态展示；Mac 端 Python 服务通过 `pymobiledevice3` 经 USB 完成真正的坐标注入。两端通过局域网 HTTP 通信。

> **合规提醒**：本项目仅供个人开发调试与自签测试使用，**不得上架 App Store**。使用者须自行确认目标应用的服务条款及所在地法律法规，禁止用于作弊、欺诈、侵犯他人权益或规避监管。作者不对 misuse 承担责任。

## 功能边界

**包含**：经纬度输入、5 个预设地点、MKMapView 轻点选点、一键开启/关闭、状态面板、位置与本地网络权限、失败提示、状态恢复与后台回前台同步。

**不包含**：轨迹模拟、GPX 播放、地图导航/路线规划、账号系统、多设备管理界面。

## 工作原理

iOS App **没有**合法 API 改写系统级位置。注入由 Mac 端完成：

```
iOS App (SwiftUI)  --HTTP /location-->  Mac FastAPI 服务  --pymobiledevice3-->  iPhone (USB)
iOS App (CLLocationManager) <-- 读取设备当前位置，与目标计算直线距离，<=500m 判定已生效
```

`simulate-location set` 是**长驻进程**，进程一旦退出模拟即失效。Mac 服务持有该子进程；替换坐标时先终止旧进程再启动新进程；关闭时先终止进程再执行 `clear` 兜底。

iOS 15.7 无法通过 USB/DVT **读回**当前模拟坐标（接口只有 set/clear），因此"生效结果"由 iOS 侧 `CLLocationManager` 读取实际位置并与目标计算偏差得到——这也构成位置权限的正当用途。

## 目录结构

```
VirtualLocation/
├── ios/                    SwiftUI App（iOS 15.7）
├── mac/                    FastAPI 服务 + 注入进程管理
├── scripts/                macOS 环境准备、自签编译安装、配置样例
└── docs/                   部署指南与架构说明
```

## 快速开始

1. **Mac 环境**：见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。核心三步：
   ```bash
   bash scripts/setup_mac.sh
   source scripts/config.sample.env   # 修改 VL_DEVICE_UDID
   python mac/server.py
   ```
2. **iOS 安装**：
   ```bash
   TEAM_ID=你的TeamID DEVICE_UDID=设备UDID bash scripts/build_and_install.sh
   ```
   > **没有 Mac？** 推送到 GitHub 后由 Actions 的 macOS 云端机器免费编译出未签名 IPA，下载后用爱思助手自签安装，见 [docs/DEPLOYMENT.md 第十章](docs/DEPLOYMENT.md)。
3. **App 内配置**：进入「Mac 服务与权限设置」，填写 `http://Mac局域网IP:8765`，保存后点「检查服务健康」，再点「刷新设备列表」，最后申请位置权限。
4. **使用**：选点 → 点「开启虚拟定位」→ 状态变为「已生效」并显示实际坐标与偏差距离。点「关闭虚拟定位」终止注入并清除。

## 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/health` | 服务状态、pymobiledevice3 可用性、设备数量 |
| GET | `/devices` | 已连接设备（UDID、名称、iOS 版本） |
| GET | `/status` | 当前开关、目标、进程存活、开始时间、错误 |
| POST | `/location` | 启动/替换注入，body `{"lat":..,"lon":..,"name":..}` |
| DELETE | `/location` | 终止进程并清除模拟定位 |

统一响应：`{"ok": bool, "data": {...}, "error": {"code":"...", "message":"..."} | null}`。

## 测试

```bash
cd mac && python -m pytest -q
```

iOS 单元测试位于 `ios/VirtualLocationTests/`，用 Xcode 的 `Cmd+U` 运行（需要 macOS）。

## 已知限制

- 仅支持 **iOS 15.7 及以下**；iOS 17+ 返回 `IOS_VERSION_UNSUPPORTED`，需另行实现 RSD 隧道。
- 依赖 USB 连接、设备「信任此电脑」、开发者磁盘镜像挂载、自签证书被设备信任。
- 无法从 DVT 读回模拟坐标，「生效」判定依赖系统定位，偏差阈值默认 500 米，受室内定位精度影响。
- 单实例内存状态，Mac 服务重启后以首次 `/status` 校正为准；进程被系统强杀时下次 `/status` 会反映「进程已退出」。
