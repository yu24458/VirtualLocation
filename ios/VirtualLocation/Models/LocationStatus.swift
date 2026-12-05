import Foundation

/// User-facing state of the virtual location switch.
enum SwitchState: String, Codable {
    case off
    case starting
    case active
    case pendingVerification
    case stopping
    case offline
    case error

    var label: String {
        switch self {
        case .off: return "未开启"
        case .starting: return "开启中"
        case .active: return "已生效"
        case .pendingVerification: return "生效待确认"
        case .stopping: return "关闭中"
        case .offline: return "离线"
        case .error: return "错误"
        }
    }

    /// True when the user considers the switch to be on.
    var isOn: Bool {
        self == .active || self == .pendingVerification || self == .starting
    }
}

/// A location read from CLLocationManager, used only for verification.
struct DeviceLocation: Codable, Equatable {
    let latitude: Double
    let longitude: Double
    let horizontalAccuracy: Double
    let timestamp: Date
}

/// Aggregate state rendered by the status panel.
struct LocationStatus: Equatable {
    var switchState: SwitchState = .off
    var lastKnownSwitchState: SwitchState = .off
    var target: LocationTarget?
    var deviceLocation: DeviceLocation?
    var deviationMeters: Double?
    var serverAddress: String = ""
    var lastUpdatedAt: Date?
    var errorMessage: String?
    /// Authoritative value last received from the Mac server.
    var serverEnabled: Bool = false
    var processAlive: Bool = false
    var serverTargetName: String?
    var startedAt: Date?
}
