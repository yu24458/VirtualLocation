# VirtualLocation 测试报告（T02 正式验证）

- **执行人**：严过关（Yan）/ QA 工程师
- **轮次**：Round 1 + Round 2（共 2 轮，已达硬上限，**结项**）
- **工程路径**：`C:/Users/YD/WorkBuddy/2026-12-05-14-03-14/VirtualLocation`
- **测试文件**：`mac/tests/test_locator_stdlib.py`（新增，仅依赖 Python 标准库）
- **执行命令**：
  ```
  python -m unittest discover -s mac/tests -p 'test_locator_stdlib.py' -v
  ```

> **最终结论（Round 2 后，含补充交付）**：T03 修复已由 Engineer 提交，本 QA 已回归验证 —— **共 110 个测试全部通过（OK，退出码 0）**，其中 `test_locator_stdlib.py` 80 例、新增可复现契约脚本 `test_contract_stdlib.py` 30 例。3 个源码 bug 全部闭环。**最终 Routing Decision：Send To: NoOne（结项）**。下列第 1 节表格为 Round 1 历史快照，保留以体现缺陷发现与闭环过程；补充交付详见第 10 节。

---

## 1. Summary（Round 1 历史快照）

| 项目 | 结果 |
| --- | --- |
| 实际运行测试数 | **77** |
| 通过 | **74** |
| 失败 | **3**（全部为跨端契约，均为源码 bug） |
| 运行时长 | 0.032s |
| Mac 端 Python 核心逻辑 | **全部通过，未发现 bug** |
| server.py 端点集成测试 | **未执行**（环境限制，降级为 8 项可执行的静态源码契约检查） |
| Swift / XCTest 编译执行 | **未执行**（无 macOS/Xcode，降级为静态审查 + plistlib 真实解析） |
| 是否发现源码 bug | **是，3 个（2 个 P0 阻断 + 1 个 P1）** |
| **当时 Routing Decision** | **Send To: Engineer**（经 team-lead 转派，已执行 T03） |

**Round 1 真实运行输出（节选）**：

```
Ran 77 tests in 0.032s
FAILED (failures=3)
TEST_EXIT=1
```

三个失败均来自 `TestCrossPlatformContract`，是"测试断言正确、源码行为不符"，不属于测试写错，因此**不自行修改测试、不修改源码**，按智能路由规则上报 Engineer。

**Round 2 真实运行输出（T03 修复后回归，节选）**：

```
# A) locator 全套重跑
python -m unittest discover -s mac/tests -p 'test_locator_stdlib.py' -v
Ran 80 tests in 0.030s
OK
LOCATOR_EXIT=0

# B) 新增可复现契约脚本
python -m unittest discover -s mac/tests -p 'test_contract_stdlib.py' -v
Ran 30 tests in 0.023s
OK
CONTRACT_EXIT=0

# C) 两个文件合并执行（可复现性 / 无模块互相干扰）
python -m unittest discover -s mac/tests -p 'test_*_stdlib.py' -v
Ran 110 tests in 0.050s
OK
ALL_EXIT=0
```

> `test_locator_stdlib.py` 80 个测试全绿（用例数由 77 增至 80，是回归套件随源码演进同步：新增解码回归有效性校验、`MessagePayload` 存量构造点合法性、pbxproj 引用、warning 落地 UI 校验，并把"Swift 单测 11 例"的过时断言更新为 18 例，详见第 9 节）。新增 `test_contract_stdlib.py` 30 个测试全绿，详见第 10 节。合并执行 110 全绿。

---

## 2. 环境与执行边界（主理人已实测 + 本次复核）

| 事实 | 状态 | 对测试的影响 |
| --- | --- | --- |
| Windows / Python 3.13.14 | 已复核 | `unittest` 可真实运行 |
| `python -m compileall -q mac` | 通过 | 语法无误 |
| `fastapi / pydantic / uvicorn / httpx / pytest` | **全部 MISSING** | `mac/server.py` 无法导入 |
| `pip install fastapi pydantic uvicorn httpx pytest` | **仅尝试 1 次，被环境 SIGTERM 终止（Exit 1）** | 依约立即降级，未重试 |
| macOS / Xcode / pymobiledevice3 | 无 | Swift 不可编译、无真机注入；所有 subprocess 均 mock |
| `mac/locator.py` | 纯标准库 | **核心逻辑 100% 真实跑通** |

> 现有 `mac/tests/test_locator.py` 与 `mac/tests/test_server.py` 均 `import pytest` / `from fastapi.testclient import TestClient`，在本环境必然收集失败，故未纳入本次执行；新增文件刻意不依赖它们。

---

## 3. 覆盖点（13 个 TestCase 类 / 77 个用例）

| 测试类 | 覆盖内容 | 用例数 | 结果 |
| --- | --- | --- | --- |
| `TestValidateCoordinates` | bool 拒绝、非数字字符串、None/容器、NaN/±Inf/字符串 "nan"、"inf"、四组边界值 (90/-90/180/-180)、越界、数字字符串强制转换、错误码恒为 `INVALID_COORDINATES` | 8 | 全通过 |
| `TestBuildCommands` | **无 UDID 时 `build_set_command` 精确等于 `["pymobiledevice3","developer","simulate-location","set","--","39.9087","116.3975"]`**；有 UDID 时 `--udid` 位于 `set` 之后 / `--` 之前；坐标必须是位置参数且不含 `--lat/--lon`；精度格式化；自定义 executable；clear/devices/mount 全部输出 | 7 | 全通过 |
| `TestParseDevicesOutput` | JSON 数组、字段别名（identifier/device_name/product_version）、含 `devices` 键的 JSON 对象、纯文本 UDID/name/version 行、多设备、空串与空白、11 种畸变输入不崩溃、无 UDID 条目被跳过 | 8 | 全通过 |
| `TestIOSVersionGate` | `ios_major_version` 7 组；`"15.7.1"`/`"16.6"`/`""` 不抛；`"17.0"/"17.1.2"/"18.0"/"iOS 20.1"` 抛 `IOS_VERSION_UNSUPPORTED` | 5 | 全通过 |
| `TestModelDictShapes` | `InjectionStatus.to_dict` 9 键与类型、默认值可空、`LocationTarget.to_dict` 3 键、`DeviceInfo.to_dict` 3 键、全部可 JSON 序列化 | 5 | 全通过 |
| `TestLocatorStartLifecycle` | mock `Popen`/`_resolve_device`/`_require_pymobiledevice3`/`pymobiledevice3_available`/`time.sleep`；断言 `enabled=True`/`process_alive=True`/target/device_udid/ios_version 正确、Popen 收到正确命令；**替换目标时旧进程被 terminate 且新进程未被 terminate**；不 mock `_resolve_device` 的端到端路径；坐标归一化 | 5 | 全通过 |
| `TestLocatorStartFailures` | 进程启动后立即退出（`poll()=7`）→ `INJECTION_FAILED` 且 `enabled=False`/`exit_code=7`；工具缺失；非法坐标在工具检查之前被拒且未调用可用性探测；iOS17 在 Popen 之前被拦截 | 4 | 全通过 |
| `TestLocatorStop` | **先 terminate 再 clear（调用顺序断言）且 clear 仅 1 次**；clear 抛错仍 `enabled=False` 且 error 承载"清除模拟定位失败…"；无进程/无 target 时跳过 clear；设备元数据保留 | 4 | 全通过 |
| `TestLocatorStatus` | 进程意外死亡（`poll()=9`）→ `enabled=False`/`process_alive=False`/`exit_code=9`/error 含退出码；存活时保持 enabled；无进程返回原快照 | 3 | 全通过 |
| `TestHealthSnapshot` | health 键集合与值；`list_devices` 抛错时 health 不抛且 `device_count=0` | 2 | 全通过 |
| `TestServerStaticContract` | `_STATUS_CODE_BY_ERROR` 8 项映射、`_envelope` 统一 `{ok,data,error}`、5 个端点存在、`LocationRequest` 字段与 `max_length=120`、`create_app(locator=...)` 依赖注入与 `app.state.locator`、3 个异常处理器、`/status` 追加 `server_time`、DELETE 返回 `message`/`warning` | 8 | 全通过（静态） |
| `TestCrossPlatformContract` | 解析 Swift `CodingKeys` 与 Mac 端真实 `to_dict()`/`health()` 输出逐键比对（详见第 5 节） | 12 | **3 失败** |
| `TestIOSStaticReview` | `Info.plist` 用 `plistlib` 真实解析；Swift 单测 11 用例与 8 类场景覆盖；500m 阈值两端一致；恢复/回前台以 `/status` 为准且离线不误报；确认 `JSONDecoder` 未配置 keyDecodingStrategy | 6 | 全通过（静态） |

### 关于任务书第 8 点的一处澄清（非 bug）
任务书写"clear 抛错时仍返回 `enabled=False` 且 error 带 warning"。实际设计为：
- Python 端 `Locator.stop()` 把警告文本放在 `InjectionStatus.error`（`"清除模拟定位失败：{message}"`）；
- `server.py` 的 `DELETE /location` 再把它映射成响应字段 `data["warning"]`。

这是合理的分层，测试按真实设计断言（断言 error 含"清除模拟定位失败"与原始消息），已通过。**但 iOS 端没有消费这个 warning，见 BUG-03。**

---

## 4. Failed Tests（3 个，均为源码 bug）

### BUG-01 【P0 阻断】`/status` 响应在 iOS 端无法解码

- **失败用例**：`TestCrossPlatformContract.test_status_required_keys_match_mac_response (property='processAlive')`
- **源文件**：`ios/VirtualLocation/Models/ApiModels.swift` L42（`ServerStatusPayload.CodingKeys`）
- **关联**：`ios/VirtualLocation/Services/LocationClient.swift` L30（`self.decoder = JSONDecoder()`，未设置 `keyDecodingStrategy`）；`ios/VirtualLocation/ViewModels/LocationViewModel.swift` L119/L341（`syncWithServer` → `fetchStatus` → `applyServerStatus` 使用 `payload.processAlive`）
- **期望**：Mac 端 `GET /status` 下发 `"process_alive": true`；Swift 非 optional 属性 `let processAlive: Bool` 必须映射到 `"process_alive"`，否则合成 `Decodable` 抛 `DecodingError.keyNotFound`。
- **实际**：
  ```
  AssertionError: 'processAlive' not found in
  {'device_udid','enabled','error','exit_code','ios_version','process_alive',
   'server_time','started_at','target','target_name'}
  ```
  源码写的是 `case processAlive`（无 `= "process_alive"`），Swift `String` raw-value enum 隐式值即属性名 `"processAlive"`。
- **影响（严重）**：`GET /status` 每次都解码失败 → `applySyncFailure` → 状态恒为 `.offline`。**PRD 要求的"状态恢复"和"实时开关状态与生效结果"完全失效**；`restoreState`/回前台同步/手动同步全部报废。
- **修复建议（最小改动）**：`case processAlive = "process_alive"`。
  ⚠️ **不要**改用 `decoder.keyDecodingStrategy = .convertFromSnakeCase`——那会把 JSON key 先转成 camelCase，反而与现有 5 处显式 snake_case 映射（`target_name`/`started_at`/`device_udid`/`ios_version`/`pymobiledevice3_available`）冲突。

### BUG-02 【P0 阻断】`/health` 响应在 iOS 端无法解码

- **失败用例**：`TestCrossPlatformContract.test_health_required_keys_match_mac_response (property='deviceCount')`
- **源文件**：`ios/VirtualLocation/Models/ApiModels.swift` L72（`HealthPayload.CodingKeys`）
- **关联**：`LocationViewModel.swift` L305-306（`checkHealth` 使用 `payload.deviceCount`）
- **期望**：Mac 端 `health()` 下发 `"device_count": 0`；`let deviceCount: Int` 非 optional，必须映射到 `"device_count"`。
- **实际**：
  ```
  AssertionError: 'deviceCount' not found in
  {'device_count','pymobiledevice3_available','selected_udid','server_time','status'}
  ```
  源码写的是 `case deviceCount`（无 `= "device_count"`）。
- **影响**：`GET /health` 解码失败 → `checkHealth` 永远显示错误文案，"Mac 服务状态"检查功能失效（非核心链路，但属 P0 同类缺陷）。
- **修复建议**：`case deviceCount = "device_count"`。

### BUG-03 【P1 需求缺失】清除失败的 warning 在 iOS 端被静默丢弃

- **失败用例**：`TestCrossPlatformContract.test_delete_warning_is_surfaced_to_the_user`
- **源文件**：`ios/VirtualLocation/Models/ApiModels.swift` L18-20（`MessagePayload` 仅声明 `message`）；`ios/VirtualLocation/ViewModels/LocationViewModel.swift` L217（`_ = try await client.clearLocation(...)` 丢弃返回值，且 L222 把 `errorMessage` 置 nil）
- **期望**：`server.py` L181-182 在 clear 失败时下发 `data["warning"]`，iOS 端应解码并提示用户（PRD："失败提示"）。
- **实际**：
  ```
  AssertionError: 'warning' not found in {'message'} :
  DELETE /location 返回 data.warning，但 MessagePayload 只声明 message；
  且 disable() 丢弃 clearLocation 返回值，用户看不到任何失败提示。
  ```
  由于 `DELETE /location` 即使 clear 失败也返回 `ok: true` / HTTP 200，iOS 端会把"清除失败但注入进程已终止"显示成"已关闭"且无任何警告，用户可能误以为设备已恢复真实定位。
- **修复建议**：`MessagePayload` 增加 `let warning: String?`（无需 CodingKeys 映射，键名同为 `warning`）；`disable()` 改为接收 payload，`warning != nil` 时写入 `inlineError` 或弹 `AlertMessage`，不要 `_ =` 丢弃。

---

## 5. 跨端契约逐键核对表（任务书 16 键）

| 键 | Mac 端来源 | Swift 端模型 / 期望 JSON 键 | 结论 |
| --- | --- | --- | --- |
| `target_name` | `InjectionStatus.to_dict()` | `ServerStatusPayload.targetName = "target_name"` | ✅ |
| `process_alive` | `InjectionStatus.to_dict()` | `ServerStatusPayload.processAlive` → `"processAlive"` | ❌ **BUG-01** |
| `started_at` | `InjectionStatus.to_dict()` | `startedAt = "started_at"` | ✅ |
| `device_udid` | `InjectionStatus.to_dict()` | `deviceUdid = "device_udid"` | ✅ |
| `ios_version` | `InjectionStatus.to_dict()` | `iosVersion = "ios_version"` | ✅ |
| `exit_code` | `InjectionStatus.to_dict()` | 未声明 | △ 服务端额外字段，Swift 默认忽略未知键，**不阻断**；建议后续用于诊断展示 |
| `pymobiledevice3_available` | `health()` | `HealthPayload.pymobiledevice3Available = "pymobiledevice3_available"` | ✅ |
| `selected_udid` | `health()` / `GET /devices` | `DeviceListPayload.selectedUdid = "selected_udid"`；`HealthPayload` 未声明 | ✅（/devices 匹配） |
| `device_count` | `health()` | `HealthPayload.deviceCount` → `"deviceCount"` | ❌ **BUG-02** |
| `server_time` | `GET /status` / `health()` | 未声明 | △ 安全忽略，不阻断 |
| `devices` | `GET /devices` | `DeviceListPayload.devices` | ✅ |
| `warning` | `DELETE /location` | 未声明；`disable()` 丢弃返回值 | ❌ **BUG-03** |
| `message` | `DELETE /location` | `MessagePayload.message` | ✅ |
| `lat` / `lon` / `name` | `LocationTarget.to_dict()` / `LocationRequest` | `ServerTargetPayload` / `LocationRequestPayload` | ✅ |
| `{ok,data,error}` | `_envelope` | `ApiEnvelope` | ✅ |
| `udid` / `name` / `ios_version` | `DeviceInfo.to_dict()` | `DevicePayload` | ✅ |

精确解码模拟（使用测试文件内的 Swift `CodingKeys` 解析器 + Mac 真实响应）：

```
=== ServerStatusPayload ===
  enabled                  -> enabled                  optional=False OK
  target                   -> target                   optional=True  OK
  targetName               -> target_name              optional=True  OK
  processAlive             -> processAlive             optional=False >>> keyNotFound 解码失败
  startedAt                -> started_at               optional=True  OK
  error                    -> error                    optional=True  OK
  deviceUdid               -> device_udid              optional=True  OK
  iosVersion               -> ios_version              optional=True  OK
=== HealthPayload ===
  status                   -> status                   optional=False OK
  pymobiledevice3Available -> pymobiledevice3_available optional=False OK
  deviceCount              -> deviceCount              optional=False >>> keyNotFound 解码失败
```

---

## 6. 静态审查结论（因环境无法执行的部分）

### 6.1 `mac/server.py`（8 项静态契约检查全部通过）
- `_STATUS_CODE_BY_ERROR` 映射合理：`INVALID_COORDINATES`/`INVALID_REQUEST`→400，`DEVICE_*`→409，`IOS_VERSION_UNSUPPORTED`→422，`PYMOBILEDEVICE3_MISSING`→503，`COMMAND_TIMEOUT`→504，其余（`INJECTION_FAILED`/`CLEAR_FAILED`/`INTERNAL_ERROR` 等）回落默认 500。
- `_envelope` / `_error_response` 统一 `{ok, data, error}`；`ok` 由 `error is None` 推导，结构一致。
- 5 个端点齐备：`GET /health`、`GET /devices`、`GET /status`、`POST /location`、`DELETE /location`；`/status` 追加 `server_time`；`/devices` 返回 `{devices, selected_udid}`；DELETE 返回 `{enabled:false, message, warning?}`。
- `LocationRequest`（pydantic）字段 `lat: float` / `lon: float` / `name: str = Field(default="", max_length=120)`，与 iOS `LocationRequestPayload` POST body 完全一致。
- `create_app(locator: Optional[Locator] = None)` 依赖注入设计良好（`service = locator if locator is not None else Locator(config)`，`app.state.locator = service`），便于 TestClient 替换；现有 `mac/tests/test_server.py` 已用 `FakeLocator` 写好 10 个端点用例，装好依赖即可跑。
- 三个异常处理器（LocatorError / RequestValidationError / Exception）覆盖充分，不泄漏堆栈。

### 6.2 `Info.plist`（`plistlib` 真实解析，通过）
- `NSLocationWhenInUseUsageDescription` ✅ 非空
- `NSLocalNetworkUsageDescription` ✅ 非空
- `NSAppTransportSecurity` → `NSAllowsLocalNetworking = true` ✅、`NSAllowsArbitraryLoads = false` ✅

### 6.3 `LocationViewModelTests.swift`（11 个用例，静态核对通过）
状态恢复 / 离线不误报已开启 / 500m 生效阈值（正反两侧）/ 坐标校验（越界与非数字）/ 权限拒绝 / iOS17 拦截 / 开启与关闭持久化 / 错误映射，8 类场景全覆盖；`toleranceMeters: 500` 与 `config.py` 的 `default_tolerance_meters = 500.0` 一致。

> ⚠️ **重要 QA 洞察**：这 11 个用例全部通过 `MockLocationClient` **直接构造** `ServerStatusPayload(...)` 对象，绕过了 `JSONDecoder`，所以 BUG-01/02 完全无法被 Swift 侧单测发现。建议 Engineer 修复时补一个 `LocationClient` 的真实 JSON 解码测试（用上面第 5 节的真实 `/status` 响应 JSON 调用 `decode(ApiEnvelope<ServerStatusPayload>.self, from:)`），把跨端契约固化进回归套件。

### 6.4 状态恢复逻辑（静态核对通过）
- 启动：`ContentView.onAppear` → `restoreState()` → `Task { syncWithServer() }`。
- 回前台：`didBecomeActiveNotification` → `syncWithServer()`；工具栏"同步"同样调用。
- `syncWithServer()` 以 `client.fetchStatus()`（服务端 `/status`）为权威，成功走 `applyServerStatus`，失败走 `applySyncFailure`。
- `applySyncFailure` 置 `.offline` 且 `errorMessage = "离线（上次已知状态：…）"`，**不把 `serverEnabled` 置 true**，不会误报已开启。
- `handleDeviceLocation` 有 `guard status.serverEnabled else { return }`，不单凭设备位置推断生效；`StateStore` 只持久化 `serverAddress`/`lastTarget`/`userIntentEnabled`，不把开关状态当权威。

---

## 7. Known Issues / 环境限制

| 编号 | 类型 | 说明 |
| --- | --- | --- |
| ENV-01 | 环境限制 | 第三方依赖缺失且 `pip install` 被 SIGTERM 终止（仅尝试 1 次）；`server.py` 无法导入，`TestClient` 端点集成测试（现有 10 例）**未执行**，仅完成 8 项静态源码契约检查。装好依赖后可直接跑 `mac/tests/test_server.py`。 |
| ENV-02 | 环境限制（**仍存在**） | 无 macOS / Xcode，Swift 工程**无法实编译、XCTest 无法实跑**；T03 后共 **18 个 XCTest 用例**（11 存量 + 7 新增真实 JSON 解码回归）均只做了静态审查。iOS 侧全部结论来自静态源码审查 + `plistlib` 真实解析 + 可执行的 Swift `CodingKeys` 解析比对。**这是本次交付唯一的残留验证缺口，需在 Mac/Xcode 环境补跑 `LocationViewModelTests` 与 `mac/tests/test_server.py`。** |
| ENV-03 | 环境限制 | 无 `pymobiledevice3` / 无 iOS 真机，所有 subprocess 调用均 mock，**未做真机注入端到端验证**；`build_set_command` 的 iOS 15.7 语法正确性通过精确断言验证。 |
| BUG-01/02/03 | **已修复并回归通过** | T03 由 Engineer 修复，Round 2 的 80 个测试全绿，3 个失败用例全部转通过；不计入 Known Issues。 |
| OBS-01 | 观察项（非 bug） | `exit_code` / `server_time` / `health().selected_udid` 由 Mac 端额外下发，Swift 未声明；`JSONDecoder` 默认忽略未知键，不阻断功能，仅信息未利用。建议后续把 `exit_code` 用于进程异常退出诊断展示。 |

---

## 8. Routing Decision

> **Round 1：Send To: Engineer（经 team-lead 转派，已执行）**
>
> **最终（Round 2 后）：Send To: NoOne —— 结项**

**Round 1 判定依据**：3 个失败用例的断言均表达 PRD/设计要求的正确行为（跨端键必须一致、失败必须提示），实际输出与期望不符，且已用真实响应 JSON + Swift 合成 `Decodable` 语义二次核验；**不属于测试断言写错，故不触发 QA self 修复**；**QA 全程未修改任何源码**。

给 Engineer 的最小修复清单（T03 已全部落实）：
1. `ios/VirtualLocation/Models/ApiModels.swift` L42 → `case processAlive = "process_alive"` ✅
2. `ios/VirtualLocation/Models/ApiModels.swift` L72 → `case deviceCount = "device_count"` ✅
3. `ApiModels.swift` `MessagePayload` 增 `warning: String?`；`LocationViewModel.disable()` 消费并提示 warning ✅
4. （建议）新增真实 JSON 解码回归测试 ✅（Engineer 追加 7 例，且已由 QA 验证确用裸 `JSONDecoder()` 喂 snake_case 真实 Mac JSON，非 Mock 直构假通过）

**Round 2 判定依据**：T03 修复后 80 个测试全部通过、退出码 0，3 个原失败用例全部转通过；未发现新源码 bug；残留仅为环境限制（见第 7 节 ENV-01/02/03），非代码缺陷。按 2 轮硬上限**立即结项，不进入第 3 轮**。

### 轮次控制
- **Round 1**：77 跑 / 74 过 / 3 失败 → 路由 Engineer（T03）。
- **Round 2**：80 跑 / 80 过 → `Send To: NoOne` 结项。
- 轮次已用尽（2/2）。

---

## 9. Round 2 回归详情（T03 修复验证）

### 9.1 修复确认（静态读取修复后源码）
| Bug | 修复点 | 验证结果 |
| --- | --- | --- |
| BUG-01 | `ApiModels.swift` L62 `case processAlive = "process_alive"` | ✅ Swift `CodingKeys` 解析后 `processAlive -> process_alive` 命中 Mac 键 |
| BUG-02 | `ApiModels.swift` L92 `case deviceCount = "device_count"` | ✅ `deviceCount -> device_count` 命中 Mac 键 |
| BUG-03 | `ApiModels.swift` L20-40 `MessagePayload` 新增 `warning: String?` + 显式 CodingKeys + `init(message:warning:)` 双默认值 + `init(from:)` 用 `decodeIfPresent`；`LocationViewModel.swift` L217/224/225 接收 `clearLocation` 返回值并写入 `status.errorMessage` / `inlineError` | ✅ 断链闭合，warning 落地 UI；且不再 `_ =` 丢弃返回值 |

### 9.2 回归套件同步（QA self 修复，非源码 bug）
源码演进导致 Round 1 的 1 个断言过时 + 需补强校验，属于**测试代码 bug，按智能路由规则由 QA 自行修复**：
1. `test_swift_view_model_suite_has_eleven_cases` → `test_swift_view_model_suite_has_eighteen_cases`（11 → 18）。
2. `test_swift_tests_cover_all_required_scenarios` 的必需集合加入 T03 新增的 7 个解码用例名。
3. `test_delete_warning_is_surfaced_to_the_user` 增强：断言 `disable()` 接收返回值、不存在 `_ = try await client.clearLocation`、`status.errorMessage = payload.warning`、`inlineError = payload.warning`。
4. 新增 4 个用例：`test_new_decoding_tests_use_bare_decoder_and_real_snake_case_json`、`test_message_payload_legacy_construction_still_valid`、`test_test_target_is_still_referenced_in_pbxproj`（另 1 个为上述增强合并计数）。总用例 77 → 80。

### 9.3 Round 2 中的一次 QA self 修复（记录，未进入第 3 轮）
首次执行 Round 2 时 80 个测试有 1 个失败：`test_new_decoding_tests_use_bare_decoder_and_real_snake_case_json` 里我误写断言 `XCTAssertEqual(payload.warning, warning)`，而源码正确写的是 UI 层断言 `XCTAssertEqual(viewModel.status.errorMessage, warning)` / `XCTAssertEqual(viewModel.inlineError, warning)`。**断言写错、源码正确 → Send To: QA (self)**，自行改为正确断言后在**同一轮**重跑，得 `Ran 80 tests / OK / TEST_EXIT=0`。这不是源码缺陷，也未触发第 3 轮。

### 9.4 对 Engineer 提问的答复
- **`MessagePayload(message: "ok")` 存量构造点**：`init(message: String? = nil, warning: String? = nil)` 两个参数均有默认值，单参数调用合法；自定义 `init(from:)` 满足 `Decodable`，`decodeIfPresent` 使缺失/`null` 的 `warning` 安全为 `nil`；CodingKeys 显式含 `case message` / `case warning`。**静态确认通过**（`test_message_payload_legacy_construction_still_valid`）。
- **pbxproj**：`LocationViewModelTests.swift` 仍被工程引用，未新建文件导致 target 漏配（`test_test_target_is_still_referenced_in_pbxproj` 通过）。
- **实编译 / 实跑 Swift**：⚠️ QA 与 Engineer 同处 **Windows 环境，无 macOS / Xcode，无法实编译、无法执行 XCTest**。本节所有 Swift 侧结论均为静态源码审查 + 可执行的 Python 侧契约解析比对。详见 Known Issues ENV-02，**建议在 Mac 环境补跑 18 个 XCTest 与 10 个 TestClient 端点用例**。

### 9.5 最终覆盖统计（含第 10 节补充交付）
| 轮次 / 套件 | 运行数 | 通过 | 失败 | 源码 bug | 路由 |
| --- | --- | --- | --- | --- | --- |
| Round 1 `test_locator_stdlib.py` | 77 | 74 | 3 | 3（P0×2 / P1×1） | Engineer |
| Round 2 `test_locator_stdlib.py` | 80 | **80** | **0** | 0 | **NoOne** |
| Round 2 `test_contract_stdlib.py`（补充） | 30 | **30** | **0** | 0 | **NoOne** |
| 合并执行 `test_*_stdlib.py` | **110** | **110** | **0** | 0 | **NoOne** |

**静态审查（未执行，明确区分）**：`server.py` 8 项源码契约检查 / 响应键静态提取、Swift 侧 18 个 XCTest 的覆盖审查、Swift `CodingKeys` 源码解析（Python 侧真实执行）、`Info.plist` 的 `plistlib` 真实解析（真实执行）、跨端 22 键对照（Python 侧真实执行）。**未执行**：FastAPI TestClient 端点集成测试（10 例）、Swift 编译与 XCTest（18 例）、pymobiledevice3 真机注入。
