import CoreLocation
import UIKit

/// Abstraction over CLLocationManager for testable permission and location handling.
protocol LocationPermissionServing: AnyObject {
    var authorizationStatus: CLAuthorizationStatus { get }
    var onLocationUpdate: ((DeviceLocation) -> Void)? { get set }
    var onAuthorizationChange: ((CLAuthorizationStatus) -> Void)? { get set }
    var onLocationError: ((String) -> Void)? { get set }

    func requestWhenInUseAuthorization()
    func startUpdatingLocation()
    func stopUpdatingLocation()
}

/// Reads the device's current location solely to verify injection effectiveness.
final class LocationPermissionService: NSObject, LocationPermissionServing, CLLocationManagerDelegate {
    private let manager: CLLocationManager

    var onLocationUpdate: ((DeviceLocation) -> Void)?
    var onAuthorizationChange: ((CLAuthorizationStatus) -> Void)?
    var onLocationError: ((String) -> Void)?

    override init() {
        self.manager = CLLocationManager()
        super.init()
        self.manager.delegate = self
        self.manager.desiredAccuracy = kCLLocationAccuracyHundredMeters
        self.manager.distanceFilter = 10
    }

    var authorizationStatus: CLAuthorizationStatus {
        manager.authorizationStatus
    }

    func requestWhenInUseAuthorization() {
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            if self.manager.authorizationStatus == .notDetermined {
                self.manager.requestWhenInUseAuthorization()
            }
        }
    }

    func startUpdatingLocation() {
        DispatchQueue.main.async { [weak self] in
            self?.manager.startUpdatingLocation()
        }
    }

    func stopUpdatingLocation() {
        DispatchQueue.main.async { [weak self] in
            self?.manager.stopUpdatingLocation()
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        let status = manager.authorizationStatus
        DispatchQueue.main.async { [weak self] in
            self?.onAuthorizationChange?(status)
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let location = locations.last else { return }
        let deviceLocation = DeviceLocation(
            latitude: location.coordinate.latitude,
            longitude: location.coordinate.longitude,
            horizontalAccuracy: location.horizontalAccuracy,
            timestamp: location.timestamp
        )
        DispatchQueue.main.async { [weak self] in
            self?.onLocationUpdate?(deviceLocation)
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        DispatchQueue.main.async { [weak self] in
            self?.onLocationError?(error.localizedDescription)
        }
    }

    /// Opens the system settings page for this app.
    static func openSettings() {
        guard let url = URL(string: UIApplication.openSettingsURLString) else { return }
        DispatchQueue.main.async {
            UIApplication.shared.open(url, options: [:], completionHandler: nil)
        }
    }
}
