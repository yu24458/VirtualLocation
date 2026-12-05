import Foundation

/// Network abstraction so the view model can be unit tested without HTTP.
protocol LocationClientProtocol {
    func fetchStatus(baseURL: URL) async throws -> ServerStatusPayload
    func fetchHealth(baseURL: URL) async throws -> HealthPayload
    func fetchDevices(baseURL: URL) async throws -> [DevicePayload]
    func setLocation(baseURL: URL, target: LocationTarget) async throws -> ServerStatusPayload
    func clearLocation(baseURL: URL) async throws -> MessagePayload
}

/// URLSession-based client for the Mac companion service.
final class LocationClient: LocationClientProtocol {
    private let session: URLSession
    private let decoder: JSONDecoder
    private let encoder: JSONEncoder

    /// Five-second timeout on both request and resource to avoid hanging the UI.
    static let defaultSession: URLSession = {
        let configuration = URLSessionConfiguration.default
        configuration.timeoutIntervalForRequest = 5
        configuration.timeoutIntervalForResource = 5
        configuration.waitsForConnectivity = false
        configuration.httpAdditionalHeaders = ["Accept": "application/json"]
        return URLSession(configuration: configuration)
    }()

    init(session: URLSession = LocationClient.defaultSession) {
        self.session = session
        self.decoder = JSONDecoder()
        self.encoder = JSONEncoder()
    }

    /// Normalises user input such as "192.168.1.20:8765" into a base URL.
    static func normalizeBaseURL(_ rawValue: String) -> URL? {
        var text = rawValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") {
            text = "http://" + text
        }
        guard
            let url = URL(string: text),
            let scheme = url.scheme?.lowercased(),
            scheme == "http" || scheme == "https",
            let host = url.host,
            !host.isEmpty
        else {
            return nil
        }
        guard var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            return nil
        }
        if components.path.hasSuffix("/") {
            components.path = String(components.path.dropLast())
        }
        return components.url
    }

    func fetchStatus(baseURL: URL) async throws -> ServerStatusPayload {
        try await request("/status", baseURL: baseURL, method: "GET")
    }

    func fetchHealth(baseURL: URL) async throws -> HealthPayload {
        try await request("/health", baseURL: baseURL, method: "GET")
    }

    func fetchDevices(baseURL: URL) async throws -> [DevicePayload] {
        // request(_:...) already unwraps the shared envelope, so ask for the
        // inner data payload directly instead of decoding a nested envelope.
        let payload: DeviceListPayload = try await request(
            "/devices",
            baseURL: baseURL,
            method: "GET"
        )
        return payload.devices
    }

    func setLocation(baseURL: URL, target: LocationTarget) async throws -> ServerStatusPayload {
        let body = LocationRequestPayload(
            lat: target.latitude,
            lon: target.longitude,
            name: target.name
        )
        let data = try encoder.encode(body)
        return try await request(
            "/location",
            baseURL: baseURL,
            method: "POST",
            body: data
        )
    }

    func clearLocation(baseURL: URL) async throws -> MessagePayload {
        try await request("/location", baseURL: baseURL, method: "DELETE")
    }

    // MARK: - Private

    private struct DeviceListPayload: Decodable {
        let devices: [DevicePayload]
        let selectedUdid: String?

        enum CodingKeys: String, CodingKey {
            case devices
            case selectedUdid = "selected_udid"
        }
    }

    private func request<Payload: Decodable>(
        _ path: String,
        baseURL: URL,
        method: String,
        body: Data? = nil
    ) async throws -> Payload {
        let url = baseURL.appendingPathComponent(path)
        var urlRequest = URLRequest(url: url)
        urlRequest.httpMethod = method
        urlRequest.setValue("application/json", forHTTPHeaderField: "Content-Type")
        urlRequest.httpBody = body

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: urlRequest)
        } catch let urlError as URLError {
            throw APIError.network(reason: LocationClient.friendlyNetworkMessage(urlError))
        } catch {
            throw APIError.network(reason: error.localizedDescription)
        }

        let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
        let envelope: ApiEnvelope<Payload>
        do {
            envelope = try decoder.decode(ApiEnvelope<Payload>.self, from: data)
        } catch {
            if statusCode < 200 || statusCode >= 300 {
                let text = String(data: data, encoding: .utf8) ?? ""
                throw APIError.server(
                    statusCode: statusCode,
                    message: text.isEmpty ? "HTTP \(statusCode)" : text
                )
            }
            throw APIError.invalidResponse(
                reason: "无法解析响应 JSON：\(error.localizedDescription)"
            )
        }

        if let detail = envelope.error {
            throw APIError.business(code: detail.code, message: detail.message)
        }
        if !envelope.ok {
            throw APIError.business(code: "UNKNOWN_ERROR", message: "服务返回失败但未说明原因")
        }
        guard let payload = envelope.data else {
            throw APIError.invalidResponse(reason: "响应缺少 data 字段")
        }
        return payload
    }

    private static func friendlyNetworkMessage(_ error: URLError) -> String {
        switch error.code {
        case .timedOut:
            return "连接超时（5 秒）"
        case .cannotConnectToHost, .cannotFindHost:
            return "无法连接主机，请检查 IP 与端口"
        case .notConnectedToInternet, .networkConnectionLost:
            return "网络不可用或连接中断"
        case .secureConnectionFailed:
            return "HTTPS 连接失败，请改用 http"
        default:
            return error.localizedDescription
        }
    }
}
