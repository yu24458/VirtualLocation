import SwiftUI

/// Displays server-authoritative state, actual device location and deviation.
struct StatusPanel: View {
    @EnvironmentObject private var viewModel: LocationViewModel

    private static let timeFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateStyle = .none
        formatter.timeStyle = .medium
        return formatter
    }()

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("开关状态")
                Spacer()
                Label(
                    viewModel.status.switchState.label,
                    systemImage: viewModel.status.switchState.isOn
                        ? "checkmark.circle.fill" : "circle"
                )
                .foregroundColor(stateColor)
            }

            row(title: "目标坐标", value: targetText)
            row(title: "设备实际坐标", value: deviceText)
            row(title: "偏差距离", value: deviationText)
            row(title: "Mac 服务", value: viewModel.status.serverAddress.isEmpty
                ? "未设置" : viewModel.status.serverAddress)
            row(title: "最后更新", value: lastUpdateText)

            if let error = viewModel.status.errorMessage {
                Text(error)
                    .font(.footnote)
                    .foregroundColor(.orange)
            }
        }
    }

    private var stateColor: Color {
        switch viewModel.status.switchState {
        case .active: return .green
        case .pendingVerification, .starting, .stopping: return .orange
        case .off: return .secondary
        case .offline, .error: return .red
        }
    }

    private var targetText: String {
        guard let target = viewModel.status.target else { return "未设置" }
        return String(format: "%.6f, %.6f", target.latitude, target.longitude)
    }

    private var deviceText: String {
        guard let location = viewModel.status.deviceLocation else { return "尚未读取" }
        return String(format: "%.6f, %.6f", location.latitude, location.longitude)
    }

    private var deviationText: String {
        guard let meters = viewModel.status.deviationMeters else { return "—" }
        if meters < 1000 {
            return String(format: "%.0f 米", meters)
        }
        return String(format: "%.2f 公里", meters / 1000)
    }

    private var lastUpdateText: String {
        guard let date = viewModel.status.lastUpdatedAt else { return "尚未同步" }
        return StatusPanel.timeFormatter.string(from: date)
    }

    private func row(title: String, value: String) -> some View {
        HStack(alignment: .top) {
            Text(title).foregroundColor(.secondary)
            Spacer()
            Text(value).multilineTextAlignment(.trailing)
        }
        .font(.footnote)
    }
}
