import SwiftUI

/// Server address, health check, device list and location permission settings.
struct SetupView: View {
    @EnvironmentObject private var viewModel: LocationViewModel

    var body: some View {
        Form {
            Section(
                header: Text("Mac 服务地址"),
                footer: Text("填写 Mac 的局域网 IP 与端口，例如 192.168.1.20:8765。App 与 Mac 需处于同一局域网。")
            ) {
                TextField("192.168.1.20:8765", text: $viewModel.serverAddressInput)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled(true)
                Button("保存并连接") {
                    Task { await viewModel.saveServerAddress() }
                }
                Button("检查服务健康") {
                    Task { await viewModel.checkHealth() }
                }
                Text(viewModel.healthMessage)
                    .font(.footnote)
                    .foregroundColor(.secondary)
            }

            Section(header: Text("已连接设备")) {
                Button("刷新设备列表") {
                    Task { await viewModel.refreshDevices() }
                }
                ForEach(viewModel.devices) { device in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(device.name.isEmpty ? "未命名设备" : device.name)
                        Text("UDID: \(device.udid)")
                            .font(.caption)
                            .foregroundColor(.secondary)
                        Text("iOS \(device.iosVersion)")
                            .font(.caption)
                            .foregroundColor(.secondary)
                    }
                }
                if viewModel.devices.isEmpty {
                    Text("尚未读取到设备。请确认服务可用并通过 USB 连接 iPhone。")
                        .font(.footnote)
                        .foregroundColor(.secondary)
                }
            }

            Section(
                header: Text("位置权限"),
                footer: Text("位置信息仅用于读取设备当前坐标，与目标坐标比较以校验虚拟定位是否生效。")
            ) {
                Text(permissionText)
                    .font(.footnote)
                if viewModel.authorizationStatus == .notDetermined {
                    Button("申请位置权限") {
                        viewModel.requestLocationPermission()
                    }
                }
                if viewModel.authorizationStatus == .denied
                    || viewModel.authorizationStatus == .restricted {
                    Button("前往系统设置") {
                        viewModel.openAppSettings()
                    }
                }
            }

            Section(header: Text("说明")) {
                Text("本 App 仅供个人开发测试与自签安装，不得上架 App Store。请确保遵守目标应用服务条款与当地法律。")
                    .font(.caption)
                    .foregroundColor(.secondary)
            }
        }
        .navigationTitle("服务与权限")
    }

    private var permissionText: String {
        switch viewModel.authorizationStatus {
        case .notDetermined: return "尚未申请"
        case .restricted: return "受限制"
        case .denied: return "已拒绝"
        case .authorizedAlways: return "始终允许"
        case .authorizedWhenInUse: return "使用期间允许"
        @unknown default: return "未知状态"
        }
    }
}
