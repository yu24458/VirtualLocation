import MapKit
import SwiftUI

/// Coordinate input, preset shortcuts and a tap-to-select MKMapView.
struct LocationPickerView: View {
    @EnvironmentObject private var viewModel: LocationViewModel
    @State private var region = MKCoordinateRegion(
        center: CLLocationCoordinate2D(latitude: 39.9087, longitude: 116.3975),
        span: MKCoordinateSpan(latitudeDelta: 0.05, longitudeDelta: 0.05)
    )
    @State private var selectedCoordinate: CLLocationCoordinate2D?

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField("地点名称（可选）", text: $viewModel.targetNameInput)
                .textFieldStyle(.roundedBorder)

            HStack(spacing: 8) {
                TextField("纬度 -90~90", text: $viewModel.latitudeInput)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                TextField("经度 -180~180", text: $viewModel.longitudeInput)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
            }

            MapPointPicker(region: $region, selected: $selectedCoordinate) { coordinate in
                viewModel.applyMapCoordinate(
                    latitude: coordinate.latitude,
                    longitude: coordinate.longitude
                )
            }
            .frame(height: 220)
            .cornerRadius(10)

            Text("轻点地图取点，或直接输入经纬度。仅用于选择坐标，不含导航或路线功能。")
                .font(.caption)
                .foregroundColor(.secondary)

            Text("快捷地点")
                .font(.subheadline)
                .fontWeight(.semibold)

            ForEach(LocationTarget.presets) { preset in
                Button {
                    viewModel.selectPreset(preset)
                    selectedCoordinate = preset.coordinate
                    region.center = preset.coordinate
                } label: {
                    HStack {
                        Image(systemName: viewModel.selectedPresetID == preset.id
                            ? "checkmark.circle.fill" : "circle")
                        VStack(alignment: .leading) {
                            Text(preset.name)
                            Text(String(format: "%.4f, %.4f",
                                        preset.latitude, preset.longitude))
                                .font(.caption)
                                .foregroundColor(.secondary)
                        }
                    }
                }
                .buttonStyle(.plain)
            }
        }
    }
}

/// UIViewRepresentable wrapper that turns a map tap into a coordinate.
struct MapPointPicker: UIViewRepresentable {
    @Binding var region: MKCoordinateRegion
    @Binding var selected: CLLocationCoordinate2D?
    var onTap: (CLLocationCoordinate2D) -> Void

    func makeUIView(context: Context) -> MKMapView {
        let mapView = MKMapView(frame: .zero)
        mapView.delegate = context.coordinator
        mapView.setRegion(region, animated: false)
        let tap = UITapGestureRecognizer(
            target: context.coordinator,
            action: #selector(Coordinator.handleTap(_:))
        )
        tap.delegate = context.coordinator
        mapView.addGestureRecognizer(tap)
        return mapView
    }

    func updateUIView(_ mapView: MKMapView, context: Context) {
        let centerChanged = abs(mapView.region.center.latitude - region.center.latitude) > 0.000001
            || abs(mapView.region.center.longitude - region.center.longitude) > 0.000001
        if centerChanged {
            mapView.setRegion(region, animated: false)
        }

        mapView.removeAnnotations(mapView.annotations)
        if let coordinate = selected {
            let annotation = MKPointAnnotation()
            annotation.coordinate = coordinate
            annotation.title = "目标位置"
            mapView.addAnnotation(annotation)
        }
        context.coordinator.parent = self
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    final class Coordinator: NSObject, MKMapViewDelegate, UIGestureRecognizerDelegate {
        var parent: MapPointPicker

        init(_ parent: MapPointPicker) {
            self.parent = parent
        }

        @objc func handleTap(_ recognizer: UITapGestureRecognizer) {
            guard let mapView = recognizer.view as? MKMapView else { return }
            let point = recognizer.location(in: mapView)
            let coordinate = mapView.convert(point, toCoordinateFrom: mapView)
            parent.selected = coordinate
            parent.onTap(coordinate)
        }

        func mapView(_ mapView: MKMapView, regionDidChangeAnimated animated: Bool) {
            let newRegion = mapView.region
            let current = parent.region
            if abs(current.center.latitude - newRegion.center.latitude) > 0.000001
                || abs(current.center.longitude - newRegion.center.longitude) > 0.000001 {
                parent.region = newRegion
            }
        }

        func gestureRecognizer(
            _ gestureRecognizer: UIGestureRecognizer,
            shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer
        ) -> Bool {
            true
        }
    }
}
