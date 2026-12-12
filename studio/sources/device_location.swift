import AppKit
import CoreLocation

final class LocationProbe: NSObject, NSApplicationDelegate, CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private let geocoder = CLGeocoder()
    private var started = false
    private var requestedPermission = false
    private var finished = false
    private let output: URL
    private let mayPrompt: Bool

    init(output: URL, mayPrompt: Bool) {
        self.output = output
        self.mayPrompt = mayPrompt
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        manager.desiredAccuracy = kCLLocationAccuracyThreeKilometers
        manager.delegate = self
        locationManagerDidChangeAuthorization(manager)
        DispatchQueue.main.asyncAfter(deadline: .now() + (mayPrompt ? 90 : 24)) { [weak self] in
            self?.finish(["status": "unavailable"])
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        switch manager.authorizationStatus {
        case .authorizedAlways, .authorizedWhenInUse:
            if !started {
                started = true
                manager.requestLocation()
            }
        case .notDetermined:
            if mayPrompt {
                if !requestedPermission {
                    requestedPermission = true
                    NSApplication.shared.activate(ignoringOtherApps: true)
                    manager.requestWhenInUseAuthorization()
                }
            } else {
                finish(["status": "permission_required"])
            }
        case .restricted, .denied:
            finish(["status": "denied"])
        @unknown default:
            finish(["status": "unavailable"])
        }
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let fix = locations.last, fix.horizontalAccuracy >= 0,
              fix.horizontalAccuracy <= 15_000, abs(fix.timestamp.timeIntervalSinceNow) < 120 else {
            finish(["status": "unavailable"])
            return
        }
        geocoder.reverseGeocodeLocation(fix, preferredLocale: Locale(identifier: "en_US")) { [weak self] marks, _ in
            guard let self else { return }
            guard let mark = marks?.first, let city = mark.locality, let country = mark.isoCountryCode else {
                self.finish(["status": "unavailable"])
                return
            }
            self.finish([
                "status": "located", "city": city, "region": mark.administrativeArea ?? "",
                "country": country,
                "latitude": (fix.coordinate.latitude * 10).rounded() / 10,
                "longitude": (fix.coordinate.longitude * 10).rounded() / 10,
            ])
        }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        finish(["status": (error as? CLError)?.code == .denied ? "denied" : "unavailable"])
    }

    private func finish(_ value: [String: Any]) {
        guard !finished else { return }
        finished = true
        if let data = try? JSONSerialization.data(withJSONObject: value) {
            try? data.write(to: output, options: [.atomic])
        }
        NSApplication.shared.stop(nil)
        // No UI or event source needs to survive this single request.
        exit(0)
    }
}

guard CommandLine.arguments.count == 3 else { exit(2) }
let mayPrompt = CommandLine.arguments[2] == "prompt"
let app = NSApplication.shared
app.setActivationPolicy(mayPrompt ? .accessory : .prohibited)
let probe = LocationProbe(output: URL(fileURLWithPath: CommandLine.arguments[1]), mayPrompt: mayPrompt)
app.delegate = probe
app.run()
