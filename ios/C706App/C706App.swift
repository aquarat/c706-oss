// SPDX-License-Identifier: GPL-3.0-or-later
//
// App entry point, background refresh for the Strava queue, and the scene.
import BackgroundTasks
import SwiftUI
import UIKit

@main
struct C706App: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @StateObject private var model = AppModel.shared
    @StateObject private var library = RideLibrary.shared
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            MainView()
                .environmentObject(model)
                .environmentObject(library)
                // GPX / FIT files from "Open in" and other apps' share sheets
                // (document types in Info.plist); map links become places on
                // the Destinations tab, other links are kept with guidance.
                .onOpenURL { model.open($0) }
        }
        .onChange(of: phase) { _, p in
            switch p {
            case .active:
                model.kickUploads()
                // the share extension may have added routes or places meanwhile
                model.reloadRouteItems()
                model.sendRoutesNow()
                model.takeSharedPlaces()
                // copies into a picked folder that was out of reach (locked phone)
                model.saveCopies()
                Task { await model.refreshStrava() }
            case .background:
                Task { await model.scheduleRefresh() }
            default:
                break
            }
        }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UploadRefresh.register()
        // Also on a background relaunch by CoreBluetooth state restoration
        // (launchOptions has .bluetoothCentrals): the central must exist
        // before this method returns for iOS to hand the peripheral back.
        AppModel.shared.start()
        return true
    }
}

/// BGAppRefreshTask that retries the Strava queue while the app is not
/// running (identifier in Info.plist, BGTaskSchedulerPermittedIdentifiers).
enum UploadRefresh {
    static let uploadID = "uk.co.aquarat.mp-oss-cycling-computer.upload"

    static func register() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: uploadID, using: nil) { task in
            guard let task = task as? BGAppRefreshTask else { return }
            let work = Task { @MainActor in
                await AppModel.shared.queue.process()
                await AppModel.shared.scheduleRefresh()
                task.setTaskCompleted(success: true)
            }
            task.expirationHandler = { work.cancel() }
        }
    }

    /// Ask iOS to wake the app when the next queued upload is due (iOS
    /// decides the actual time). Nothing waiting: nothing scheduled.
    static func schedule(after due: Date?) {
        BGTaskScheduler.shared.cancel(taskRequestWithIdentifier: uploadID)
        guard let due else { return }
        let r = BGAppRefreshTaskRequest(identifier: uploadID)
        r.earliestBeginDate = max(due, Date().addingTimeInterval(15 * 60))
        try? BGTaskScheduler.shared.submit(r)
    }
}
