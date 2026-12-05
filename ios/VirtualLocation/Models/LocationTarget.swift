import CoreLocation
import Foundation

/// A validated geographic target used for virtual location injection.
struct LocationTarget: Codable, Equatable, Identifiable {
    let id: UUID
    var latitude: Double
    var longitude: Double
    var name: String

    init(
        id: UUID = UUID(),
        latitude: Double,
        longitude: Double,
        name: String = ""
    ) {
        self.id = id
        self.latitude = latitude
        self.longitude = longitude
        self.name = name
    }

    /// Built-in shortcuts. Navigation and route planning are intentionally absent.
    static let presets: [LocationTarget] = [
        LocationTarget(latitude: 39.9087, longitude: 116.3975, name: "北京天安门"),
        LocationTarget(latitude: 31.2400, longitude: 121.4900, name: "上海外滩"),
        LocationTarget(latitude: 23.1066, longitude: 113.3245, name: "广州塔"),
        LocationTarget(latitude: 22.5431, longitude: 114.0579, name: "深圳市民中心"),
        LocationTarget(latitude: 30.2424, longitude: 120.1489, name: "杭州西湖"),
    ]

    var isValid: Bool {
        LocationTarget.isValidLatitude(latitude)
            && LocationTarget.isValidLongitude(longitude)
    }

    var coordinate: CLLocationCoordinate2D {
        CLLocationCoordinate2D(latitude: latitude, longitude: longitude)
    }

    var title: String {
        name.isEmpty
            ? String(format: "%.4f, %.4f", latitude, longitude)
            : name
    }

    static func isValidLatitude(_ value: Double) -> Bool {
        value.isFinite && value >= -90 && value <= 90
    }

    static func isValidLongitude(_ value: Double) -> Bool {
        value.isFinite && value >= -180 && value <= 180
    }

    /// Returns a validation error message, or nil when the coordinates are valid.
    static func validate(latitude: Double, longitude: Double) -> String? {
        if !isValidLatitude(latitude) {
            return "纬度必须在 -90 到 90 之间。"
        }
        if !isValidLongitude(longitude) {
            return "经度必须在 -180 到 180 之间。"
        }
        return nil
    }

    /// Straight-line distance to a device-reported location, in meters.
    func distance(to location: DeviceLocation) -> CLLocationDistance {
        let targetLocation = CLLocation(latitude: latitude, longitude: longitude)
        let actualLocation = CLLocation(
            latitude: location.latitude,
            longitude: location.longitude
        )
        return targetLocation.distance(from: actualLocation)
    }
}
