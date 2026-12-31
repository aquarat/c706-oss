// SPDX-License-Identifier: GPL-3.0-or-later
//
// The root: rides, routes and destinations in three tabs (the Destinations
// tab is selected when a place was shared to the app), the app's one alert,
// and the share sheet for ride files (AppModel.share).
import SwiftUI
import UIKit

struct MainView: View {
    @EnvironmentObject var model: AppModel

    var body: some View {
        TabView(selection: $model.tab) {
            RidesView()
                .tabItem { Label("Rides", systemImage: "bicycle") }
                .tag(AppModel.Tab.rides)
            RoutesView()
                .tabItem { Label("Routes", systemImage: "map") }
                .tag(AppModel.Tab.routes)
            DestinationsView()
                .tabItem { Label("Destinations", systemImage: "mappin.and.ellipse") }
                .badge(model.openDestinations.count)
                .tag(AppModel.Tab.destinations)
        }
        .alert(model.message ?? "", isPresented: Binding(get: { model.message != nil },
                                                         set: { if !$0 { model.message = nil } })) {
            Button("OK", role: .cancel) {}
        }
        .sheet(item: $model.sharing) { items in
            ActivitySheet(items: items.urls)
                .presentationDetents([.medium, .large])
                .ignoresSafeArea()
        }
    }
}

/// The system share sheet for files: Save to Files (iCloud Drive), AirDrop,
/// Mail, and apps that take the file type.
struct ActivitySheet: UIViewControllerRepresentable {
    let items: [URL]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}
