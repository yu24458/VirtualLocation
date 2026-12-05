import CoreLocation
import Foundation

/// A single user-facing alert with an optional "open system settings" action.
struct AlertMessage: Identifiable {
    let id = UUID()
    let title: String
    let message: String
    var showsOpenSettings: Bool = false
}

/// Owns all virtual-location business logic: validation, API calls, state
/// recovery, permission handling and effectiveness verification.
final class LocationViewModel: ObservableObject {
    @Published var status: LocationStatus
    @Published var serverAddressInput: String = ""
    @Published var latitudeInput: String = ""
    @Published var longitudeInput: String = ""
    @Published var targetNameInput: String = ""
    @Published var selectedPresetID: UUID?
    @Published var isBusy: Bool = false
    @Published var inlineError: String?
    @Published var alert: AlertMessage?
    @Published var authorizationStatus: CLAuthorizationStatus = .notDetermined
    @Published var devices: [DevicePayload] = []
    @Published var healthMessage: String = "尚未检查 Mac 服务"

    private let client: LocationClientProtocol
    private let store: StateStoring
    private let permissionService: LocationPermissionServing
    private let toleranceMeters: Double
    private var currentBaseURL: URL?

    init(
        client: LocationClientProtocol,
        store: StateStoring,
        permissionService: LocationPermissionServing,
        toleranceMeters: Double = 500
    ) {
        self.client = client
        self.store = store
        self.permissionService = permissionService
        self.toleranceMeters = toleranceMeters
        self.status = LocationStatus()

        let service = permissionService
        self.authorizationStatus = service.authorizationStatus
        service.onAuthorizationChange = { [weak self] newStatus in
            Task { @MainActor in
                guard let self = self else { return }
                self.authorizationStatus = newStatus
                if newStatus == .denied || newStatus == .restricted {
                    self.presentPermissionDenied()
                }
            }
        }
        service.onLocationUpdate = { [weak self] location in
            Task { @MainActor in
                self?.handleDeviceLocation(location)
            }
        }
        service.onLocationError = { [weak self] message in
            Task { @MainActor in
                self?.inlineError = "读取设备位置失败：\(message)"
            }
        }
    }

    // MARK: - Derived UI state

    var buttonTitle: String {
        if isBusy { return status.switchState == .stopping ? "关闭中…" : "开启中…" }
        return status.switchState.isOn ? "关闭虚拟定位" : "开启虚拟定位"
    }

    // MARK: - Lifecycle

    /// Restores persisted UI state first, then reconciles with the Mac service.
    @MainActor
    func restoreState() {
        let savedAddress = store.serverAddress
        serverAddressInput = savedAddress
        currentBaseURL = LocationClient.normalizeBaseURL(savedAddress)
        status.serverAddress = savedAddress

        if let target = store.lastTarget {
            latitudeInput = LocationViewModel.string(from: target.latitude)
            longitudeInput = LocationViewModel.string(from: target.longitude)
            targetNameInput = target.name
            status.target = target
            selectedPresetID = LocationTarget.presets.first(where: { preset in
                preset.latitude == target.latitude && preset.longitude == target.longitude
            })?.id
        }

        // The user's intent is shown immediately but never claimed as "active"
        // until the server confirms it.
        if store.userIntentEnabled {
            status.switchState = .pendingVerification
            status.lastKnownSwitchState = .pendingVerification
            status.errorMessage = "已恢复上次开启意图，正在向 Mac 服务校正状态…"
        } else {
            status.switchState = .off
            status.lastKnownSwitchState = .off
        }

        Task { await self.syncWithServer() }
    }

    /// Re-reads the authoritative state. Safe to call on foreground and toolbar.
    @MainActor
    func syncWithServer() async {
        guard let baseURL = currentBaseURL else {
            status.switchState = .offline
            status.errorMessage = "请先设置 Mac 服务地址。"
            return
        }
        do {
            let payload = try await client.fetchStatus(baseURL: baseURL)
            applyServerStatus(payload)
            inlineError = nil
        } catch {
            applySyncFailure(error)
        }
    }

    // MARK: - User actions

    @MainActor
    func toggle() async {
        guard !isBusy else { return }
        if status.switchState.isOn {
            await disable()
        } else {
            await enable()
        }
    }

    @MainActor
    func enable() async {
        guard !isBusy else { return }
        guard let baseURL = currentBaseURL else {
            present(
                title: "服务地址无效",
                message: "请在“Mac 服务与权限设置”中填写地址，例如 192.168.1.20:8765。"
            )
            return
        }
        if let version = devices.first?.iosVersion, LocationViewModel.isUnsupportedIOS(version) {
            present(
                title: "系统版本不支持",
                message: "iOS 17 及以上需要另行配置 RSD 隧道，本项目仅支持 iOS 15.7。"
            )
            return
        }
        guard
            let latitude = Double(latitudeInput.trimmingCharacters(in: .whitespaces)),
            let longitude = Double(longitudeInput.trimmingCharacters(in: .whitespaces))
        else {
            present(title: "坐标无效", message: "请输入数字格式的经纬度。")
            return
        }
        if let reason = LocationTarget.validate(latitude: latitude, longitude: longitude) {
            present(title: "坐标无效", message: reason)
            return
        }

        let authorization = permissionService.authorizationStatus
        if authorization == .denied || authorization == .restricted {
            presentPermissionDenied()
            return
        }
        if authorization == .notDetermined {
            permissionService.requestWhenInUseAuthorization()
            present(
                title: "需要位置权限",
                message: "请允许“使用 App 期间”访问位置，用于校验虚拟定位是否生效；授权后请再次点击开启。"
            )
            return
        }

        let target = LocationTarget(
            latitude: latitude,
            longitude: longitude,
            name: targetNameInput.trimmingCharacters(in: .whitespacesAndNewlines)
        )

        isBusy = true
        inlineError = nil
        status.switchState = .starting
        defer { isBusy = false }

        do {
            let payload = try await client.setLocation(baseURL: baseURL, target: target)
            applyServerStatus(payload)
            store.userIntentEnabled = true
            store.lastTarget = target
        } catch {
            applyOperationFailure(error, fallbackTitle: "开启虚拟定位失败")
        }
    }

    @MainActor
    func disable() async {
        guard !isBusy else { return }
        guard let baseURL = currentBaseURL else {
            present(title: "服务地址无效", message: "请先设置 Mac 服务地址。")
            return
        }

        isBusy = true
        inlineError = nil
        status.switchState = .stopping
        defer { isBusy = false }

        do {
            let payload = try await client.clearLocation(baseURL: baseURL)
            status.switchState = .off
            status.lastKnownSwitchState = .off
            status.serverEnabled = false
            status.processAlive = false
            // The injection is stopped, but a failed fallback clear must still
            // be surfaced as a non-blocking warning instead of being dropped.
            status.errorMessage = payload.warning
            inlineError = payload.warning
            status.deviationMeters = nil
            status.deviceLocation = nil
            status.lastUpdatedAt = Date()
            store.userIntentEnabled = false
            permissionService.stopUpdatingLocation()
        } catch {
            applyOperationFailure(error, fallbackTitle: "关闭虚拟定位失败")
        }
    }

    @MainActor
    func saveServerAddress() async {
        let raw = serverAddressInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = LocationClient.normalizeBaseURL(raw) else {
            present(
                title: "地址无效",
                message: "请输入 Mac 的局域网 IP 与端口，例如 192.168.1.20:8765。"
            )
            return
        }
        store.serverAddress = raw
        currentBaseURL = url
        status.serverAddress = raw
        inlineError = nil
        await syncWithServer()
    }

    @MainActor
    func selectPreset(_ preset: LocationTarget) {
        latitudeInput = LocationViewModel.string(from: preset.latitude)
        longitudeInput = LocationViewModel.string(from: preset.longitude)
        targetNameInput = preset.name
        selectedPresetID = preset.id
    }

    @MainActor
    func applyMapCoordinate(latitude: Double, longitude: Double) {
        latitudeInput = LocationViewModel.string(from: latitude)
        longitudeInput = LocationViewModel.string(from: longitude)
        if targetNameInput.trimmingCharacters(in: .whitespaces).isEmpty {
            targetNameInput = "地图选点"
        }
        selectedPresetID = nil
    }

    @MainActor
    func requestLocationPermission() {
        permissionService.requestWhenInUseAuthorization()
    }

    @MainActor
    func openAppSettings() {
        LocationPermissionService.openSettings()
    }

    @MainActor
    func refreshDevices() async {
        guard let baseURL = currentBaseURL else {
            healthMessage = "请先设置 Mac 服务地址。"
            return
        }
        do {
            let list = try await client.fetchDevices(baseURL: baseURL)
            devices = list
            if let first = list.first {
                healthMessage = "已连接：\(first.name)（iOS \(first.iosVersion)）"
            } else {
                healthMessage = "未发现 USB 设备，请检查连接与信任设置。"
            }
            inlineError = nil
        } catch {
            healthMessage = LocationViewModel.friendlyMessage(for: error)
        }
    }

    @MainActor
    func checkHealth() async {
        guard let baseURL = currentBaseURL else {
            healthMessage = "请先设置 Mac 服务地址。"
            return
        }
        do {
            let payload = try await client.fetchHealth(baseURL: baseURL)
            healthMessage = "服务正常 · pymobiledevice3：\(payload.pymobiledevice3Available ? "可用" : "不可用") · 设备数：\(payload.deviceCount)"
            inlineError = nil
        } catch {
            healthMessage = LocationViewModel.friendlyMessage(for: error)
        }
    }

    /// Called from the permission service callback; verifies the injected target.
    @MainActor
    func handleDeviceLocation(_ location: DeviceLocation) {
        status.deviceLocation = location
        // Never infer activation from location alone: the server is authoritative.
        guard status.serverEnabled else { return }
        guard let target = status.target else { return }

        let distance = target.distance(to: location)
        status.deviationMeters = distance

        if distance <= toleranceMeters {
            if status.switchState == .pendingVerification || status.switchState == .active {
                status.switchState = .active
                status.errorMessage = nil
            }
        } else if status.switchState == .active || status.switchState == .pendingVerification {
            status.switchState = .pendingVerification
            status.errorMessage = "设备位置与目标相差 \(Int(distance)) 米，尚未确认生效。"
        }
        status.lastUpdatedAt = Date()
    }

    // MARK: - State application

    @MainActor
    private func applyServerStatus(_ payload: ServerStatusPayload) {
        status.serverEnabled = payload.enabled
        status.processAlive = payload.processAlive
        status.startedAt = ServerDateParser.parse(payload.startedAt)
        status.serverTargetName = payload.targetName
        status.lastUpdatedAt = Date()

        if let targetPayload = payload.target,
           LocationTarget.isValidLatitude(targetPayload.lat),
           LocationTarget.isValidLongitude(targetPayload.lon) {
            let target = LocationTarget(
                latitude: targetPayload.lat,
                longitude: targetPayload.lon,
                name: targetPayload.name ?? ""
            )
            status.target = target
            store.lastTarget = target
        }

        if payload.enabled && payload.processAlive {
            status.switchState = .pendingVerification
            status.errorMessage = nil
            store.userIntentEnabled = true
            permissionService.startUpdatingLocation()
        } else {
            status.switchState = .off
            status.errorMessage = payload.error
            status.deviationMeters = nil
            status.deviceLocation = nil
            store.userIntentEnabled = false
            permissionService.stopUpdatingLocation()
        }
        status.lastKnownSwitchState = status.switchState
    }

    private func applySyncFailure(_ error: Error) {
        let message = LocationViewModel.friendlyMessage(for: error)
        status.switchState = .offline
        // Keep the last known state so the UI can say "offline (last known: ...)".
        status.errorMessage = "离线（上次已知状态：\(status.lastKnownSwitchState.label)）。\(message)"
        inlineError = message
    }

    private func applyOperationFailure(_ error: Error, fallbackTitle: String) {
        let message = LocationViewModel.friendlyMessage(for: error)
        status.switchState = .error
        status.errorMessage = message
        status.lastUpdatedAt = Date()
        inlineError = message
        present(title: fallbackTitle, message: message)
    }

    private func present(title: String, message: String, showsOpenSettings: Bool = false) {
        alert = AlertMessage(
            title: title,
            message: message,
            showsOpenSettings: showsOpenSettings
        )
    }

    private func presentPermissionDenied() {
        present(
            title: "位置权限被拒绝",
            message: "请到 设置 > 隐私与安全性 > 位置服务 中允许本 App 使用位置，用于校验虚拟定位生效结果。",
            showsOpenSettings: true
        )
    }

    // MARK: - Error mapping

    static func friendlyMessage(for error: Error) -> String {
        guard let apiError = error as? APIError else {
            return error.localizedDescription
        }
        switch apiError {
        case .network(let reason):
            return "无法连接 Mac 服务：\(reason)。请确认同一局域网、地址端口正确且防火墙未拦截。"
        case .server(let statusCode, let message):
            return "Mac 服务返回 HTTP \(statusCode)：\(message)"
        case .business(let code, let message):
            return businessMessage(code: code, fallback: message)
        case .invalidResponse(let reason):
            return "Mac 服务响应格式异常：\(reason)"
        }
    }

    private static func businessMessage(code: String, fallback: String) -> String {
        switch code {
        case "DEVICE_NOT_CONNECTED":
            return "未检测到已连接的 iPhone，请用 USB 连接并在设备上点“信任此电脑”。"
        case "DEVICE_NOT_FOUND":
            return "未找到 Mac 配置中指定的设备 UDID，请检查 VL_DEVICE_UDID。"
        case "IOS_VERSION_UNSUPPORTED":
            return "当前 iOS 版本不支持此注入方式（iOS 17+ 需要另行配置 RSD 隧道）。"
        case "PYMOBILEDEVICE3_MISSING":
            return "Mac 端未安装 pymobiledevice3，请先运行 scripts/setup_mac.sh。"
        case "INVALID_COORDINATES":
            return "坐标不合法：纬度需在 -90 到 90，经度需在 -180 到 180。"
        case "COMMAND_TIMEOUT":
            return "Mac 端命令执行超时，请检查 USB 连接后重试。"
        case "INJECTION_FAILED", "CLEAR_FAILED", "COMMAND_FAILED", "MOUNT_FAILED":
            return "注入命令执行失败：\(fallback)"
        default:
            return fallback
        }
    }

    static func isUnsupportedIOS(_ version: String) -> Bool {
        let first = version.split(separator: ".").first.map { String($0) } ?? ""
        return (Int(first) ?? 0) >= 17
    }

    private static func string(from value: Double) -> String {
        String(format: "%.6f", value)
    }
}
