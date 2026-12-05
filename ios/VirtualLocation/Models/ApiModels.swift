import Foundation

/// Error object inside a Mac service envelope.
struct ApiErrorDetail: Decodable, Equatable {
    let code: String
    let message: String
}

/// Shared Mac service response envelope.
struct ApiEnvelope<Payload: Decodable>: Decodable {
    let ok: Bool
    let data: Payload?
    let error: ApiErrorDetail?
}

struct EmptyPayload: Decodable {}

/// Response data for DELETE /location. ``warning`` carries a non-fatal
/// failure of the fallback ``clear`` command (the injection itself is stopped).
struct MessagePayload: Decodable {
    let message: String?
    let warning: String?

    enum CodingKeys: String, CodingKey {
        case message
        case warning
    }

    /// Keeps existing ``MessagePayload(message: ...)`` call sites valid.
    init(message: String? = nil, warning: String? = nil) {
        self.message = message
        self.warning = warning
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        message = try container.decodeIfPresent(String.self, forKey: .message)
        warning = try container.decodeIfPresent(String.self, forKey: .warning)
    }
}

/// Target shape returned by the Mac service (lat/lon positional naming).
struct ServerTargetPayload: Decodable, Equatable {
    let lat: Double
    let lon: Double
    let name: String?
}

struct ServerStatusPayload: Decodable, Equatable {
    let enabled: Bool
    let target: ServerTargetPayload?
    let targetName: String?
    let processAlive: Bool
    let startedAt: String?
    let error: String?
    let deviceUdid: String?
    let iosVersion: String?

    enum CodingKeys: String, CodingKey {
        case enabled
        case target
        case processAlive = "process_alive"
        case error
        case targetName = "target_name"
        case startedAt = "started_at"
        case deviceUdid = "device_udid"
        case iosVersion = "ios_version"
    }
}

struct DevicePayload: Decodable, Identifiable, Equatable {
    let udid: String
    let name: String
    let iosVersion: String

    var id: String { udid }

    enum CodingKeys: String, CodingKey {
        case udid
        case name
        case iosVersion = "ios_version"
    }
}

struct HealthPayload: Decodable, Equatable {
    let status: String
    let pymobiledevice3Available: Bool
    let deviceCount: Int

    enum CodingKeys: String, CodingKey {
        case status
        case deviceCount = "device_count"
        case pymobiledevice3Available = "pymobiledevice3_available"
    }
}

struct LocationRequestPayload: Encodable {
    let lat: Double
    let lon: Double
    let name: String
}

/// Parses ISO-8601 timestamps with or without fractional seconds.
enum ServerDateParser {
    static func parse(_ text: String?) -> Date? {
        guard let text = text, !text.isEmpty else { return nil }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: text) {
            return date
        }
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: text)
    }
}

/// Classified network/API failure used by the view model for user-facing errors.
enum APIError: LocalizedError, Equatable {
    case network(reason: String)
    case server(statusCode: Int, message: String)
    case business(code: String, message: String)
    case invalidResponse(reason: String)

    var errorDescription: String? {
        switch self {
        case .network(let reason):
            return "网络错误：\(reason)"
        case .server(let statusCode, let message):
            return "服务端错误 HTTP \(statusCode)：\(message)"
        case .business(let code, let message):
            return "业务错误 \(code)：\(message)"
        case .invalidResponse(let reason):
            return "响应解析失败：\(reason)"
        }
    }
}
