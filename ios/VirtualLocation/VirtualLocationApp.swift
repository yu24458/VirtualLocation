import SwiftUI

@main
struct VirtualLocationApp: App {
    @StateObject private var viewModel = LocationViewModel(
        client: LocationClient(),
        store: StateStore(),
        permissionService: LocationPermissionService()
    )

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(viewModel)
        }
    }
}
