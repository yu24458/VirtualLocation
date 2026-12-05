import CoreLocation
import Foundation
import XCTest
@testable import VirtualLocation

/// Stub network client that records calls and returns scripted results.
final class MockLocationClient: LocationClientProtocol {
    var statusResult: Result<ServerStatusPayload, Error> =
        .failure(APIError.network(reason: "offline"))
    var healthResult: Result<HealthPayload, Error> =
        .success(HealthPayload(status: "ok", pymobiledevice3Available: true, deviceCount: 1))
    var devicesResult: Result<[DevicePayload], Error> = .success([])
    var setResult: Result<ServerStatusPayload, Error> =
        .failure(APIError.network(reason: "offline"))
    var clearResult: Result<MessagePayload, Error> = .success(MessagePayload(message: "ok"))

    private(set) var statusCallCount = 0
    private(set) var setCallCount = 0
    private(set) var clearCallCount = 0
    private(set) var lastTarget: LocationTarget?

    func fetchStatus(baseURL: URL) async throws -> ServerStatusPayload {
        statusCallCount += 1
        return try statusResult.get()
    }

    func fetchHealth(baseURL: URL) async throws -> HealthPayload {
        try healthResult.get()
    }

    func fetchDevices(baseURL: URL) async throws -> [DevicePayload] {
        try devicesResult.get()
    }

    func setLocation(baseURL: URL, target: LocationTarget) async throws -> ServerStatusPayload {
        setCallCount += 1
        lastTarget = target
        return try setResult.get()
    }

    func clearLocation(baseURL: URL) async throws -> MessagePayload {
        clearCallCount += 1
        return try clearResult.get()
    }
}

/// In-memory state store for deterministic tests.
final class MockStateStore: StateStoring {
    var serverAddress: String = ""
    var lastTarget: LocationTarget?
    var userIntentEnabled: Bool = false
}

/// Stub permission service with a configurable authorization status.
final class MockPermissionService: LocationPermissionServing {
    var authorizationStatus: CLAuthorizationStatus = .authorizedWhenInUse
    var onLocationUpdate: ((DeviceLocation) -> Void)?
    var onAuthorizationChange: ((CLAuthorizationStatus) -> Void)?
    var onLocationError: ((String) -> Void)?
    private(set) var startCount = 0
    private(set) var stopCount = 0

    func requestWhenInUseAuthorization() {
        authorizationStatus = .authorizedWhenInUse
        onAuthorizationChange?(authorizationStatus)
    }

    func startUpdatingLocation() {
        startCount += 1
    }

    func stopUpdatingLocation() {
        stopCount += 1
    }
}

@MainActor
final class LocationViewModelTests: XCTestCase {
    private let baseAddress = "192.168.1.20:8765"

    private func makeViewModel(
        client: MockLocationClient = MockLocationClient(),
        store: MockStateStore = MockStateStore(),
        permission: MockPermissionService = MockPermissionService()
    ) -> LocationViewModel {
        LocationViewModel(
            client: client,
            store: store,
            permissionService: permission,
            toleranceMeters: 500
        )
    }

    private func confirmedPayload(
        latitude: Double = 39.9087,
        longitude: Double = 116.3975
    ) -> ServerStatusPayload {
        ServerStatusPayload(
            enabled: true,
            target: ServerTargetPayload(lat: latitude, lon: longitude, name: "北京天安门"),
            targetName: "北京天安门",
            processAlive: true,
            startedAt: nil,
            error: nil,
            deviceUdid: "UDID-1",
            iosVersion: "15.7"
        )
    }

    func testRestoreStateDoesNotClaimEnabledWhenServerUnreachable() async {
        let client = MockLocationClient()
        client.statusResult = .failure(APIError.network(reason: "timed out"))
        let store = MockStateStore()
        store.serverAddress = baseAddress
        store.userIntentEnabled = true
        let viewModel = makeViewModel(client: client, store: store)

        viewModel.restoreState()
        await viewModel.syncWithServer()

        XCTAssertEqual(viewModel.status.switchState, .offline)
        XCTAssertFalse(viewModel.status.serverEnabled)
        XCTAssertTrue(viewModel.status.errorMessage?.contains("上次已知状态") == true)
    }

    func testSyncWithServerMarksPendingUntilLocationVerified() async {
        let client = MockLocationClient()
        client.statusResult = .success(confirmedPayload())
        let store = MockStateStore()
        store.serverAddress = baseAddress
        let viewModel = makeViewModel(client: client, store: store)

        viewModel.restoreState()
        await viewModel.syncWithServer()

        XCTAssertEqual(viewModel.status.switchState, .pendingVerification)
        XCTAssertTrue(viewModel.status.serverEnabled)
        XCTAssertEqual(store.lastTarget?.latitude, 39.9087)
        XCTAssertTrue(store.userIntentEnabled)
    }

    func testLocationWithinTolerancePromotesToActive() async {
        let client = MockLocationClient()
        client.statusResult = .success(confirmedPayload())
        let store = MockStateStore()
        store.serverAddress = baseAddress
        let viewModel = makeViewModel(client: client, store: store)
        viewModel.restoreState()
        await viewModel.syncWithServer()

        let actual = DeviceLocation(
            latitude: 39.9090,
            longitude: 116.3978,
            horizontalAccuracy: 20,
            timestamp: Date()
        )
        viewModel.handleDeviceLocation(actual)

        XCTAssertEqual(viewModel.status.switchState, .active)
        XCTAssertNotNil(viewModel.status.deviationMeters)
        XCTAssertLessThan(viewModel.status.deviationMeters ?? .infinity, 500)
    }

    func testLocationOutsideToleranceStaysPending() async {
        let client = MockLocationClient()
        client.statusResult = .success(confirmedPayload())
        let store = MockStateStore()
        store.serverAddress = baseAddress
        let viewModel = makeViewModel(client: client, store: store)
        viewModel.restoreState()
        await viewModel.syncWithServer()

        viewModel.handleDeviceLocation(
            DeviceLocation(
                latitude: 31.2400,
                longitude: 121.4900,
                horizontalAccuracy: 20,
                timestamp: Date()
            )
        )

        XCTAssertEqual(viewModel.status.switchState, .pendingVerification)
        XCTAssertGreaterThan(viewModel.status.deviationMeters ?? 0, 500)
    }

    func testInvalidCoordinatesAreRejectedBeforeNetworkCall() async {
        let client = MockLocationClient()
        let viewModel = makeViewModel(client: client)
        viewModel.serverAddressInput = baseAddress
        await viewModel.saveServerAddress()
        viewModel.latitudeInput = "120"
        viewModel.longitudeInput = "116"

        await viewModel.enable()

        XCTAssertEqual(client.setCallCount, 0)
        XCTAssertEqual(viewModel.alert?.title, "坐标无效")
    }

    func testNonNumericCoordinatesAreRejected() async {
        let client = MockLocationClient()
        let viewModel = makeViewModel(client: client)
        viewModel.serverAddressInput = baseAddress
        await viewModel.saveServerAddress()
        viewModel.latitudeInput = "abc"
        viewModel.longitudeInput = "116"

        await viewModel.enable()

        XCTAssertEqual(client.setCallCount, 0)
    }

    func testEnableSuccessPersistsIntentAndTarget() async {
        let client = MockLocationClient()
        client.setResult = .success(confirmedPayload())
        let store = MockStateStore()
        store.serverAddress = baseAddress
        let viewModel = makeViewModel(client: client, store: store)
        await viewModel.saveServerAddress()
        viewModel.latitudeInput = "39.9087"
        viewModel.longitudeInput = "116.3975"
        viewModel.targetNameInput = "北京天安门"

        await viewModel.enable()

        XCTAssertEqual(client.setCallCount, 1)
        XCTAssertTrue(store.userIntentEnabled)
        XCTAssertEqual(store.lastTarget?.name, "北京天安门")
        XCTAssertEqual(viewModel.status.switchState, .pendingVerification)
    }

    func testPermissionDeniedBlocksEnable() async {
        let client = MockLocationClient()
        let permission = MockPermissionService()
        permission.authorizationStatus = .denied
        let viewModel = makeViewModel(client: client, permission: permission)
        viewModel.serverAddressInput = baseAddress
        await viewModel.saveServerAddress()
        viewModel.latitudeInput = "39.9087"
        viewModel.longitudeInput = "116.3975"

        await viewModel.enable()

        XCTAssertEqual(client.setCallCount, 0)
        XCTAssertTrue(viewModel.alert?.showsOpenSettings == true)
    }

    func testIOS17IsRejectedLocally() async {
        let client = MockLocationClient()
        client.devicesResult = .success([
            DevicePayload(udid: "UDID-2", name: "iPhone", iosVersion: "17.1")
        ])
        let viewModel = makeViewModel(client: client)
        viewModel.serverAddressInput = baseAddress
        await viewModel.saveServerAddress()
        await viewModel.refreshDevices()
        viewModel.latitudeInput = "39.9087"
        viewModel.longitudeInput = "116.3975"

        await viewModel.enable()

        XCTAssertEqual(client.setCallCount, 0)
        XCTAssertEqual(viewModel.alert?.title, "系统版本不支持")
    }

    func testDisableClearsIntentAndStopsUpdates() async {
        let client = MockLocationClient()
        client.setResult = .success(confirmedPayload())
        let store = MockStateStore()
        store.serverAddress = baseAddress
        let permission = MockPermissionService()
        let viewModel = makeViewModel(client: client, store: store, permission: permission)
        await viewModel.saveServerAddress()
        viewModel.latitudeInput = "39.9087"
        viewModel.longitudeInput = "116.3975"
        await viewModel.enable()

        await viewModel.disable()

        XCTAssertEqual(client.clearCallCount, 1)
        XCTAssertFalse(store.userIntentEnabled)
        XCTAssertEqual(viewModel.status.switchState, .off)
        XCTAssertGreaterThan(permission.stopCount, 0)
    }

    func testBusinessErrorIsMappedToFriendlyMessage() {
        let message = LocationViewModel.friendlyMessage(
            for: APIError.business(code: "DEVICE_NOT_CONNECTED", message: "raw")
        )
        XCTAssertTrue(message.contains("信任此电脑"))
    }

    // MARK: - JSON decoding regressions (real Mac response shapes)

    /// The client uses a bare JSONDecoder, so every snake_case key must be
    /// mapped explicitly. Decoding these payloads failed before BUG-01/02.
    func testServerStatusPayloadDecodesRealMacJSON() throws {
        let json = """
        {
          "enabled": true,
          "target": {"lat": 39.9087, "lon": 116.3975, "name": "北京天安门"},
          "target_name": "北京天安门",
          "process_alive": true,
          "started_at": "2026-12-05T10:00:00Z",
          "error": null,
          "device_udid": "00008030-001A2B3C4D5E6F70",
          "ios_version": "15.7",
          "exit_code": null
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        let payload = try JSONDecoder().decode(ServerStatusPayload.self, from: data)

        XCTAssertTrue(payload.enabled)
        XCTAssertTrue(payload.processAlive)
        XCTAssertEqual(payload.targetName, "北京天安门")
        XCTAssertEqual(payload.startedAt, "2026-12-05T10:00:00Z")
        XCTAssertEqual(payload.deviceUdid, "00008030-001A2B3C4D5E6F70")
        XCTAssertEqual(payload.iosVersion, "15.7")
        XCTAssertNil(payload.error)
        XCTAssertEqual(payload.target?.lat, 39.9087)
        XCTAssertEqual(payload.target?.lon, 116.3975)
    }

    /// Also covers the outer envelope path used by LocationClient.request.
    func testStatusEnvelopeDecodesRealMacJSON() throws {
        let json = """
        {
          "ok": true,
          "data": {
            "enabled": true,
            "target": {"lat": 39.9087, "lon": 116.3975, "name": "北京天安门"},
            "target_name": "北京天安门",
            "process_alive": true,
            "started_at": null,
            "error": null,
            "device_udid": "UDID-1",
            "ios_version": "15.7"
          },
          "error": null
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        let envelope = try JSONDecoder().decode(
            ApiEnvelope<ServerStatusPayload>.self,
            from: data
        )

        let payload = try XCTUnwrap(envelope.data)
        XCTAssertTrue(envelope.ok)
        XCTAssertNil(envelope.error)
        XCTAssertTrue(payload.processAlive)
    }

    func testHealthPayloadDecodesRealMacJSON() throws {
        let json = """
        {
          "status": "ok",
          "pymobiledevice3_available": true,
          "device_count": 1,
          "selected_udid": null,
          "server_time": "2026-12-05T10:00:00Z"
        }
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        let payload = try JSONDecoder().decode(HealthPayload.self, from: data)

        XCTAssertEqual(payload.status, "ok")
        XCTAssertTrue(payload.pymobiledevice3Available)
        XCTAssertEqual(payload.deviceCount, 1)
    }

    func testMessagePayloadDecodesWarning() throws {
        let json = """
        {"message": "虚拟定位已关闭。", "warning": "清除模拟定位失败：设备无响应"}
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        let payload = try JSONDecoder().decode(MessagePayload.self, from: data)

        XCTAssertEqual(payload.message, "虚拟定位已关闭。")
        XCTAssertEqual(payload.warning, "清除模拟定位失败：设备无响应")
    }

    func testMessagePayloadWithoutWarningDecodesNil() throws {
        let json = """
        {"message": "虚拟定位已关闭。"}
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        let payload = try JSONDecoder().decode(MessagePayload.self, from: data)

        XCTAssertEqual(payload.message, "虚拟定位已关闭。")
        XCTAssertNil(payload.warning)
    }

    func testDevicePayloadDecodesRealMacJSON() throws {
        let json = """
        {"udid": "UDID-1", "name": "iPhone", "ios_version": "15.7"}
        """
        let data = try XCTUnwrap(json.data(using: .utf8))
        let payload = try JSONDecoder().decode(DevicePayload.self, from: data)

        XCTAssertEqual(payload.udid, "UDID-1")
        XCTAssertEqual(payload.iosVersion, "15.7")
    }

    func testDisableSurfacesClearWarningWithoutFailing() async {
        let client = MockLocationClient()
        client.setResult = .success(confirmedPayload())
        let warning = "清除模拟定位失败：设备无响应"
        client.clearResult = .success(
            MessagePayload(message: "虚拟定位已关闭。", warning: warning)
        )
        let store = MockStateStore()
        store.serverAddress = baseAddress
        let viewModel = makeViewModel(client: client, store: store)
        await viewModel.saveServerAddress()
        viewModel.latitudeInput = "39.9087"
        viewModel.longitudeInput = "116.3975"
        await viewModel.enable()

        await viewModel.disable()

        XCTAssertEqual(client.clearCallCount, 1)
        XCTAssertEqual(viewModel.status.errorMessage, warning)
        XCTAssertEqual(viewModel.inlineError, warning)
        XCTAssertEqual(viewModel.status.switchState, .off)
        XCTAssertNil(viewModel.alert)
    }
}
