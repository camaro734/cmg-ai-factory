import SwiftUI

@main
struct WiFiAuditorApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}

struct ContentView: View {
    var body: some View {
        TabView {
            EstimatorView()
                .tabItem { Label("Estimar", systemImage: "clock.badge.questionmark") }
            AnalyzerView()
                .tabItem { Label("Analizar", systemImage: "wifi.exclamationmark") }
            AboutView()
                .tabItem { Label("Acerca de", systemImage: "info.circle") }
        }
    }
}
