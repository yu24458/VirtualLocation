import Foundation

/// Persisted UI inputs. The authoritative switch state always comes from the server.
protocol StateStoring: AnyObject {
    var serverAddress: String { get set }
    var lastTarget: LocationTarget? { get set }
    var userIntentEnabled: Bool { get set }
}

/// UserDefaults-backed implementation of ``StateStoring``.
final class StateStore: StateStoring {
    private enum Key {
        static let serverAddress = "vl.serverAddress"
        static let lastTarget = "vl.lastTarget"
        static let userIntentEnabled = "vl.userIntentEnabled"
    }

    private let defaults: UserDefaults
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    var serverAddress: String {
        get {
            defaults.string(forKey: Key.serverAddress) ?? ""
        }
        set {
            defaults.set(newValue, forKey: Key.serverAddress)
        }
    }

    var lastTarget: LocationTarget? {
        get {
            guard let data = defaults.data(forKey: Key.lastTarget) else { return nil }
            return try? decoder.decode(LocationTarget.self, from: data)
        }
        set {
            if let newValue = newValue {
                defaults.set(try? encoder.encode(newValue), forKey: Key.lastTarget)
            } else {
                defaults.removeObject(forKey: Key.lastTarget)
            }
        }
    }

    var userIntentEnabled: Bool {
        get {
            defaults.bool(forKey: Key.userIntentEnabled)
        }
        set {
            defaults.set(newValue, forKey: Key.userIntentEnabled)
        }
    }
}
