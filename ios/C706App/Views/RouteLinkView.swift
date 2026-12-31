// SPDX-License-Identifier: GPL-3.0-or-later
//
// The "Route link" sheet (decision 261229-205643-103): the rider pastes a
// link; a link to a GPX or FIT file is downloaded and added; a Strava route
// link loads through strava.com's own GPX export in a web view, where the
// rider signs in to strava.com once (the website's sign-in, kept in the
// web view's default data store; this app never reads or stores the
// password, and logs nothing). The web view's policy is StravaExportFlow in
// C706Sync (tested on Linux); StravaWebLoader only forwards WebKit's calls.
// Not compiled on Linux: syntax-checked there, built by CI on macOS.
import C706Sync
import SwiftUI
import UIKit
import WebKit

struct RouteLinkRequest: Identifiable {
    let id = UUID()
    var text = ""
    /// The kept link entry the loaded file replaces.
    var replacing: String?
    /// Load at once (a kept link's "Load from Strava").
    var autoStart = false
}

struct RouteLinkSheet: View {
    let request: RouteLinkRequest
    @EnvironmentObject var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var text: String
    @State private var working = false
    @State private var problem: String?
    @State private var loader: StravaWebLoader?
    @State private var started = false

    init(request: RouteLinkRequest) {
        self.request = request
        _text = State(initialValue: request.text)
    }

    var body: some View {
        NavigationStack {
            Group {
                if let loader {
                    StravaWebPanel(loader: loader)
                } else {
                    entry
                }
            }
            .navigationTitle(loader == nil ? "Route link" : "Strava route")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(loader == nil ? "Cancel" : "Close") {
                        loader?.stop()
                        dismiss()
                    }
                }
                if loader == nil {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("Load") { load() }
                            .disabled(working || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }
                }
            }
        }
        .onAppear {
            guard !started else { return }
            started = true
            if request.autoStart { load() }
        }
    }

    private var entry: some View {
        Form {
            Section {
                TextField("https://www.strava.com/routes/…", text: $text)
                    .keyboardType(.URL)
                    .textContentType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.go)
                    .onSubmit { load() }
                PasteButton(payloadType: String.self) { strings in
                    DispatchQueue.main.async { text = strings.first ?? text }
                }
                if working {
                    HStack(spacing: 8) {
                        ProgressView()
                        Text("Loading the link").foregroundStyle(.secondary)
                    }
                }
                if let problem {
                    Text(problem).font(.footnote).foregroundStyle(.red)
                }
            } footer: {
                Text("A Strava route link (Share › Copy Link in Strava, or strava.com/routes/…) loads through strava.com's own GPX export: sign in to strava.com once in C706. C706 does not store your Strava password. A link to a GPX or FIT file is downloaded.")
            }
        }
    }

    private func load() {
        guard !working else { return }
        working = true
        problem = nil
        Task { @MainActor in
            let outcome = await model.loadRouteLink(text, replacing: request.replacing)
            working = false
            switch outcome {
            case .strava(let url): startStrava(url)
            case .problem(let p): problem = p
            case .file, .keepLink: dismiss()
            }
        }
    }

    private func startStrava(_ url: URL) {
        let l = StravaWebLoader(link: url)
        let replacing = request.replacing
        l.onRoute = { [weak l] data, name in
            if let p = model.addLoadedRoute(data, name: name, replacing: replacing) {
                l?.fail(p)
            } else {
                dismiss()
            }
        }
        loader = l
        l.start()
    }
}

struct StravaWebPanel: View {
    @ObservedObject var loader: StravaWebLoader

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 10) {
                if loader.busy { ProgressView() }
                Text(loader.status)
                    .font(.footnote)
                    .foregroundStyle(loader.failed ? Color.red : Color.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            Divider()
            WebViewHost(webView: loader.webView)
        }
    }
}

struct WebViewHost: UIViewRepresentable {
    let webView: WKWebView

    func makeUIView(context: Context) -> WKWebView { webView }
    func updateUIView(_ view: WKWebView, context: Context) {}
}

/// One Strava route load: a WKWebView on the default (persistent) website
/// data store, so the strava.com sign-in is kept between loads.
@MainActor
final class StravaWebLoader: NSObject, ObservableObject {
    @Published private(set) var flow: StravaExportFlow
    @Published private var override: String?
    let webView: WKWebView
    var onRoute: ((Data, String) -> Void)?
    private var started = false
    private var mainStatus: Int?
    private var suggestedName: String?
    private var downloadFile: URL?
    private var download: WKDownload?

    init(link: URL) {
        flow = StravaExportFlow(link: link)
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        webView = WKWebView(frame: .zero, configuration: config)
        super.init()
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
    }

    var failed: Bool {
        if override != nil { return true }
        if case .failed = flow.phase { return true }
        return false
    }

    var busy: Bool {
        switch flow.phase {
        case .resolving, .loading, .downloading: return override == nil
        default: return false
        }
    }

    var status: String {
        if let override { return override }
        switch flow.phase {
        case .resolving: return "Opening the Strava link."
        case .loading: return "Loading the route's GPX from strava.com."
        case .signingIn:
            return "Sign in to strava.com below; the route's GPX loads after that. The sign-in is kept in C706 for next time. C706 does not store your password."
        case .downloading: return "Downloading the GPX."
        case .done: return "Route loaded."
        case .failed(let m): return m
        }
    }

    func start() {
        guard !started else { return }
        started = true
        webView.load(URLRequest(url: flow.start))
    }

    func stop() {
        webView.stopLoading()
        download?.cancel { _ in }
        download = nil
        removeDownloadFile()
    }

    /// A problem after the file arrived (storing it failed).
    func fail(_ message: String) {
        override = message
    }

    private func removeDownloadFile() {
        if let f = downloadFile { try? FileManager.default.removeItem(at: f) }
        downloadFile = nil
    }

    private func attach(_ d: WKDownload) {
        download = d
        d.delegate = self
    }

    private func loadFailed(_ error: Error) {
        let e = error as NSError
        flow.loadFailed(domain: e.domain, code: e.code, description: e.localizedDescription)
    }
}

extension StravaWebLoader: WKNavigationDelegate {
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }
        switch flow.navigation(to: url, mainFrame: navigationAction.targetFrame?.isMainFrame ?? true) {
        case .allow:
            decisionHandler(.allow)
        case .cancel:
            decisionHandler(.cancel)
        case .load(let next):
            decisionHandler(.cancel)
            webView.load(URLRequest(url: next))
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let http = navigationResponse.response as? HTTPURLResponse
        if navigationResponse.isForMainFrame { mainStatus = http?.statusCode }
        let action = flow.response(url: navigationResponse.response.url, mainFrame: navigationResponse.isForMainFrame,
                                   mimeType: navigationResponse.response.mimeType,
                                   contentDisposition: http?.value(forHTTPHeaderField: "Content-Disposition"))
        decisionHandler(action == .download ? .download : .allow)
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        attach(download)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        attach(download)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = webView.url else { return }
        if let next = flow.pageLoaded(url, status: mainStatus) {
            webView.load(URLRequest(url: next))
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        loadFailed(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        loadFailed(error)
    }
}

extension StravaWebLoader: WKUIDelegate {
    /// Sign-in pop-ups (Sign in with Apple, Google, Facebook) open in the
    /// same web view.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if navigationAction.targetFrame == nil { webView.load(navigationAction.request) }
        return nil
    }
}

extension StravaWebLoader: WKDownloadDelegate {
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        suggestedName = suggestedFilename
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("Strava route", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let file = dir.appendingPathComponent(UUID().uuidString + ".download")
        downloadFile = file
        completionHandler(file)
    }

    func downloadDidFinish(_ download: WKDownload) {
        self.download = nil
        guard let file = downloadFile else { return }
        let data = try? Data(contentsOf: file)
        removeDownloadFile()
        guard let data else {
            flow.downloadFailed("the file could not be read.")
            return
        }
        guard let fmt = flow.downloaded(data) else { return }
        let name = RouteLinks.fileName(for: data, format: fmt, fromStrava: true, suggested: suggestedName, url: nil,
                                       fallback: "Strava route \(flow.routeID ?? "")")
        onRoute?(data, name)
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        self.download = nil
        removeDownloadFile()
        flow.downloadFailed(error.localizedDescription)
    }
}
