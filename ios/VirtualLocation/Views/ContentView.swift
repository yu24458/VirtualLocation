import SwiftUI
import UIKit

/// Root screen: switch, target selection, status panel and settings entry.
struct ContentView: View {
    @EnvironmentObject private var viewModel: LocationViewModel
    @State private var didRestore = false

    var body: some View {
        NavigationView {
            Form {
                Section(header: Text("虚拟定位开关")) {
                    HStack {
                        Image(systemName: viewModel.status.switchState.isOn
                            ? "location.fill" : "location.slash")
                            .foregroundColor(viewModel.status.switchState.isOn ? .green : .secondary)
                        Text("当前状态：\(viewModel.status.switchState.label)")
                        Spacer()
                        if viewModel.isBusy { ProgressView() }
                    }

                    Button {
                        Task { await viewModel.toggle() }
                    } label: {
                        Text(viewModel.buttonTitle)
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 6)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(viewModel.isBusy)

                    if let error = viewModel.inlineError {
                        Text(error)
                            .font(.footnote)
                            .foregroundColor(.red)
                    }
                }

                Section(header: Text("目标位置")) {
                    LocationPickerView()
                }

                Section(header: Text("生效状态")) {
                    StatusPanel()
                }

                Section {
                    NavigationLink("Mac 服务与权限设置") {
                        SetupView()
                    }
                }
            }
            .navigationTitle("虚拟定位")
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button("同步") {
                        Task { await viewModel.syncWithServer() }
                    }
                }
            }
            .alert(item: $viewModel.alert) { message in
                alert(for: message)
            }
        }
        .onAppear {
            if !didRestore {
                didRestore = true
                viewModel.restoreState()
            }
        }
        .onReceive(NotificationCenter.default.publisher(
            for: UIApplication.didBecomeActiveNotification
        )) { _ in
            Task { await viewModel.syncWithServer() }
        }
    }

    private func alert(for message: AlertMessage) -> Alert {
        if message.showsOpenSettings {
            return Alert(
                title: Text(message.title),
                message: Text(message.message),
                primaryButton: .default(Text("前往设置")) {
                    viewModel.openAppSettings()
                },
                secondaryButton: .cancel(Text("取消"))
            )
        }
        return Alert(
            title: Text(message.title),
            message: Text(message.message),
            dismissButton: .default(Text("知道了"))
        )
    }
}
