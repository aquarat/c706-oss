// SPDX-License-Identifier: GPL-3.0-or-later
//
// The share extension ("C706" in other apps' share sheets). It takes
//
//   - GPX and FIT files, and links (a Strava route link is kept; the app
//     loads it with "Load from Strava" through strava.com's web export,
//     which needs a web sign-in an extension cannot comfortably show;
//     decision 261229-205643-103): into the RouteInbox;
//   - places from Google Maps, Apple Maps and other apps (a map link with
//     the place's name as text, a vCard, a map item, a geo: URI, text with
//     coordinates or an address; decision 261230-160000-150): what was
//     shared goes as it came into the DestinationStore.
//
// Both stores are in the App Group. The extension says what it did and
// closes; the app does the rest: it sends route files on its next
// connection, and for a place it finds the position (which can need the
// network: a short link, Apple's geocoder) and sends it to the C706. An
// extension has no Bluetooth and little memory and time, so nothing is
// resolved here.
import C706Sync
import MapKit
import UIKit
import UniformTypeIdentifiers

final class ShareViewController: UIViewController {
    private let label = UILabel()

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        label.numberOfLines = 0
        label.textAlignment = .center
        label.font = .preferredFont(forTextStyle: .body)
        label.text = "Adding to C706"
        label.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(label)
        NSLayoutConstraint.activate([
            label.leadingAnchor.constraint(equalTo: view.layoutMarginsGuide.leadingAnchor),
            label.trailingAnchor.constraint(equalTo: view.layoutMarginsGuide.trailingAnchor),
            label.centerYAnchor.constraint(equalTo: view.centerYAnchor),
        ])
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        Task { @MainActor in
            let text = await self.handle()
            self.label.text = text
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            self.extensionContext?.completeRequest(returningItems: nil)
        }
    }

    private func handle() async -> String {
        let items = extensionContext?.inputItems as? [NSExtensionItem] ?? []
        // What was shared: web links, texts (plain text, a vCard, a map
        // item as "name / geo:"), and the providers that may be route files.
        var urls: [URL] = []
        var texts: [String] = []
        var files: [NSItemProvider] = []
        for item in items {
            if let t = item.attributedContentText?.string { append(t, to: &texts) }
            for p in item.attachments ?? [] {
                if isRouteFile(p) {
                    files.append(p)
                } else if p.hasItemConformingToTypeIdentifier(ShareTypes.mapItem) {
                    if let t = await loadMapItem(p) { append(t, to: &texts) }
                } else if p.hasItemConformingToTypeIdentifier(UTType.vCard.identifier) {
                    if let t = await loadText(p, type: UTType.vCard) { append(t, to: &texts) }
                } else if isWebLink(p) {
                    if let u = await loadURL(p), !urls.contains(u) { urls.append(u) }
                } else if isPlainText(p) {
                    if let t = await loadString(p) { append(t, to: &texts) }
                } else {
                    files.append(p)
                }
            }
        }
        // A GPX or FIT file makes it a route share. Any other file beside a
        // text (a caption) means the text alone is not taken for an address.
        let routeFile = files.contains { isRouteFile($0) }
        if !routeFile, PlaceLinks.isPlaceShare(urls: urls.map(\.absoluteString), texts: texts, textAlone: files.isEmpty) {
            return keepPlace(urls: urls, texts: texts)
        }
        return await addRoutes(urls: urls, texts: texts, files: files)
    }

    // MARK: Places

    private func keepPlace(urls: [URL], texts: [String]) -> String {
        guard let store = AppGroup.destinationStore() else {
            return "C706 cannot store places: its App Group is not set up in this build."
        }
        // Texts first (the place's name is the first line), then the links.
        var raw = (texts + urls.map(\.absoluteString)).joined(separator: "\n")
        if raw.utf8.count > DestinationStore.maxRaw {
            // a long text or a vCard with a photo: the links and the first lines are what count
            raw = (urls.map(\.absoluteString) + texts.map { String($0.prefix(600)) }).joined(separator: "\n")
            raw = String(raw.prefix(DestinationStore.maxRaw / 4))
        }
        do {
            let item = try store.add(raw: raw)
            return "Place kept: \(item.title).\n\nOpen C706 to send it to the C706."
        } catch {
            return "Nothing to add: the share has no place in it."
        }
    }

    // MARK: Routes

    private func addRoutes(urls: [URL], texts: [String], files: [NSItemProvider]) async -> String {
        guard let inbox = AppGroup.routeInbox() else {
            return "C706 cannot store routes: its App Group is not set up in this build."
        }
        var added = 0
        var links = 0
        var strava = false
        var problems: [String] = []
        // A link shared as a link, or else the first one in the shared text
        // (Strava's "Check out my route on Strava! https://…").
        var routeLinks = urls
        if routeLinks.isEmpty {
            for t in texts {
                if let input = RouteLinks.parse(t), let u = ShareTypes.url(of: input) {
                    routeLinks = [u]
                    break
                }
            }
        }
        for url in routeLinks {
            if (try? inbox.addLink(url)) != nil {
                links += 1
                strava = strava || RouteInbox.isStravaRoute(url)
            }
        }
        for p in files {
            guard let file = await loadFile(p) else { continue }
            let (data, name) = file
            do {
                try inbox.addFile(data: data, name: name)
                added += 1
            } catch RouteInboxError.tooLarge {
                problems.append("\(name) is larger than the C706 takes (16 MB).")
            } catch {
                problems.append("\(name) is not a GPX or FIT file.")
            }
        }
        var out: [String] = []
        if added > 0 {
            out.append(added == 1 ? "Route added. It goes to the C706 when the app connects."
                : "\(added) routes added. They go to the C706 when the app connects.")
        }
        if links > 0 {
            out.append(strava ? RouteInbox.stravaLinkKept : RouteInbox.linkNote)
        }
        out += problems
        return out.isEmpty ? "Nothing to add: share a GPX or FIT file, or a place from a maps app." : out.joined(separator: "\n\n")
    }

    // MARK: Item providers

    private func append(_ text: String, to texts: inout [String]) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty, !texts.contains(t) { texts.append(t) }
    }

    private func isRouteFile(_ p: NSItemProvider) -> Bool {
        p.hasItemConformingToTypeIdentifier(RouteTypes.gpx.identifier)
            || p.hasItemConformingToTypeIdentifier(RouteTypes.fit.identifier)
    }

    /// A link to a web page (public.url conforms to public.data, so this is
    /// asked before files): not a file URL.
    private func isWebLink(_ p: NSItemProvider) -> Bool {
        p.hasItemConformingToTypeIdentifier(UTType.url.identifier)
            && !p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier)
    }

    /// Text shared as text, not a text file.
    private func isPlainText(_ p: NSItemProvider) -> Bool {
        p.hasItemConformingToTypeIdentifier(UTType.plainText.identifier)
            && !p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier)
    }

    /// A GPX or FIT file (or any file whose name says so), copied while
    /// the provider's temporary file exists.
    private func loadFile(_ p: NSItemProvider) async -> (Data, String)? {
        let types = [RouteTypes.gpx, RouteTypes.fit, UTType.xml, UTType.data]
        guard let t = types.first(where: { p.hasItemConformingToTypeIdentifier($0.identifier) }) else { return nil }
        return await withCheckedContinuation { (c: CheckedContinuation<(Data, String)?, Never>) in
            _ = p.loadFileRepresentation(forTypeIdentifier: t.identifier) { url, _ in
                guard let url, let data = try? Data(contentsOf: url) else {
                    c.resume(returning: nil)
                    return
                }
                c.resume(returning: (data, p.suggestedName.map { n in
                    (n as NSString).pathExtension.isEmpty ? n + "." + url.pathExtension : n
                } ?? url.lastPathComponent))
            }
        }
    }

    private func loadURL(_ p: NSItemProvider) async -> URL? {
        guard p.hasItemConformingToTypeIdentifier(UTType.url.identifier) else { return nil }
        return await withCheckedContinuation { (c: CheckedContinuation<URL?, Never>) in
            _ = p.loadObject(ofClass: URL.self) { url, _ in c.resume(returning: url) }
        }
    }

    private func loadString(_ p: NSItemProvider) async -> String? {
        await withCheckedContinuation { (c: CheckedContinuation<String?, Never>) in
            _ = p.loadObject(ofClass: String.self) { text, _ in c.resume(returning: text) }
        }
    }

    /// The item's bytes as text (a vCard). At most 64 KB are read into text.
    private func loadText(_ p: NSItemProvider, type: UTType) async -> String? {
        await withCheckedContinuation { (c: CheckedContinuation<String?, Never>) in
            _ = p.loadDataRepresentation(forTypeIdentifier: type.identifier) { data, _ in
                c.resume(returning: data.map { String(decoding: $0.prefix(64 * 1024), as: UTF8.self) })
            }
        }
    }

    /// Apple Maps' own item for a place: its name and position, written
    /// as the lines "name" and "geo:lat,lon" that PlaceLinks reads.
    private func loadMapItem(_ p: NSItemProvider) async -> String? {
        guard p.canLoadObject(ofClass: MKMapItem.self) else { return nil }
        return await withCheckedContinuation { (c: CheckedContinuation<String?, Never>) in
            _ = p.loadObject(ofClass: MKMapItem.self) { object, _ in
                guard let item = object as? MKMapItem else {
                    c.resume(returning: nil)
                    return
                }
                let at = item.placemark.coordinate
                var lines: [String] = []
                if let n = item.name, !n.isEmpty { lines.append(n) }
                if CLLocationCoordinate2DIsValid(at), at.latitude != 0 || at.longitude != 0 {
                    lines.append(String(format: "geo:%.6f,%.6f", at.latitude, at.longitude))
                }
                c.resume(returning: lines.isEmpty ? nil : lines.joined(separator: "\n"))
            }
        }
    }
}

enum ShareTypes {
    /// Apple Maps' item type for a place (MKMapItem).
    static let mapItem = "com.apple.mapkit.map-item"

    /// The link of a parsed route link, for the inbox.
    static func url(of input: RouteLinkInput) -> URL? {
        switch input {
        case .stravaRoute(let id): return RouteLinks.stravaRouteURL(id: id)
        case .stravaShortLink(let url), .stravaOther(let url), .web(let url): return url
        }
    }
}
