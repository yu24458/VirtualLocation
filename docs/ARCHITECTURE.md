# 架构说明

## 1. 总体分层

```
┌──────────────────────── iOS 15.7 (SwiftUI) ────────────────────────┐
│ Views      ContentView / LocationPickerView / StatusPanel / SetupView│
│ ViewModel  LocationViewModel（@Published 状态、业务编排、错误映射） │
│ Services   LocationClient / LocationPermissionService / StateStore   │
│ Models     LocationTarget / LocationStatus / ApiModels              │
└───────────────────────────┬────────────────────────────────────────┘
                            │ LAN HTTP (JSON, 5s timeout, ATS local networking)
┌───────────────────────────▼────────────────────────────────────────┐
│ Mac FastAPI server.py                                               │
│   /health  /devices  /status  POST /location  DELETE /location      │
│        │                                                            │
│        ▼ locator.py  ── subprocess.Popen ──► simulate-location set  │
│                      ── subprocess.run   ──► usbmux list / clear     │
└───────────────────────────┬────────────────────────────────────────┘
                            │ USB / DVT
                         iPhone 15.7
```

## 2. 关键约束与决策

1. **iOS 不能自己改系统位置**。所有注入都在 Mac 端完成；iOS 只发 HTTP 请求。
2. **iOS < 17 的注入命令**：`pymobiledevice3 developer simulate-location set -- <lat> <lon>`。经纬度是**位置参数**，不是 `--lat/--lon`。配置 UDID 时插入 `--udid <UDID>`，位置参数结构不变。
3. **长驻进程**：`set` 必须持续运行才维持模拟。Mac 服务用 `Popen` 持有；后台线程持续排空 stderr 防止管道写满阻塞；`poll()` 检测意外退出并写入 `/status`。
4. **替换策略**：先 `terminate()`（超时后 `kill()`）旧进程，再启动新进程。
5. **关闭策略**：先终止子进程，再执行 `clear`（`subprocess.run` 带超时）兜底。即使 `clear` 失败也返回已关闭，并附带 `warning`。
6. **读回限制**：DVT 侧只有 set/clear，没有 get。生效验证由 iOS 侧 `CLLocationManager` 读取实际坐标，与目标计算 `CLLocation.distance(from:)`，≤ 500 米判「已生效」。因此位置权限有正当用途说明。
7. **服务端为准**：App 启动与回前台都主动 `GET /status` 校正。网络失败时只显示「离线 + 上次已知状态」，绝不把用户开关意图当成已生效。
8. **iOS 17+**：`check_ios_version_supported` 返回 `IOS_VERSION_UNSUPPORTED`；App 提示需要 RSD 隧道，不实现该流程。

## 3. 状态机

```
off ──enable──> starting ──成功──> pendingVerification ──偏差≤阈值──> active
                   │                     │                              │
                   │失败                  │偏差>阈值                     │关闭
                   ▼                     ▼                              ▼
                 error              pendingVerification              stopping ──> off
                 
任意状态 ──/status 网络失败──> offline（保留 lastKnownSwitchState）
任意状态 ──进程意外退出────> server enabled=false ──/status──> off + error
```

## 4. 统一响应与错误分类

Mac 端所有端点返回：

```json
{"ok": true, "data": {...}, "error": null}
{"ok": false, "data": null, "error": {"code": "DEVICE_NOT_CONNECTED", "message": "..."}}
```

错误码与 HTTP 状态映射见 `mac/server.py::_STATUS_CODE_BY_ERROR`。iOS `LocationClient` 按如下优先级分类：

1. `URLSession` 抛错 → `.network`（超时/无法连接/无网络）
2. HTTP 非 2xx 且能解析 envelope → `.business(code, message)`
3. HTTP 非 2xx 且无法解析 envelope → `.server(statusCode, message)`
4. HTTP 2xx 但 `ok == false` → `.business`
5. HTTP 2xx 但缺 `data` 或 JSON 损坏 → `.invalidResponse`

`LocationViewModel.friendlyMessage` 把业务码翻译成用户可操作的中文提示。

## 5. 并发与线程安全

- Mac：`Locator` 使用 `threading.RLock` 保护 `_process`、`_status` 与 stderr 缓冲区；FastAPI 的 async 端点调用同步阻塞命令会占用事件循环，属单机单用户场景可接受的简化。
- iOS：`LocationViewModel` 的网络方法标注 `@MainActor`，`await` 之后仍在主 actor 更新 `@Published`；权限服务回调通过 `Task { @MainActor ... }` 回到主线程。

## 6. 持久化

`StateStore`（`UserDefaults`）只保存三类数据：Mac 服务地址、上次目标坐标、用户开关意图。真实开关状态始终由 Mac `/status` 覆盖；意图仅用于启动时先恢复 UI 再校正。

## 7. 文件职责

| 文件 | 职责 |
| --- | --- |
| `mac/config.py` | 环境变量配置与默认值 |
| `mac/locator.py` | 命令构造、设备解析、版本校验、子进程生命周期 |
| `mac/server.py` | HTTP 端点、统一响应、异常映射 |
| `ios/.../LocationClient.swift` | URLSession async/await 网络层与错误分类 |
| `ios/.../LocationPermissionService.swift` | CLLocationManager 封装与权限/位置回调 |
| `ios/.../StateStore.swift` | UserDefaults 持久化 |
| `ios/.../LocationViewModel.swift` | 业务编排、状态机、生效验证、错误提示 |
| `ios/.../MapPointPicker` | MKMapView 轻点取点（不含导航/路线） |
