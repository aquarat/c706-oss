// SPDX-License-Identifier: GPL-3.0-or-later
//
// Strava sign-in on iOS through ASWebAuthenticationSession, which Apple
// requires for OAuth (no embedded web views). Strava's mobile authorize page
// (https://www.strava.com/oauth/mobile/authorize) redirects to the app's
// custom URL scheme; the session catches that redirect itself.
//
// Its own target in Swift 5 language mode: whether the SDK marks
// ASWebAuthenticationPresentationContextProviding @MainActor varies, and this
// file cannot be compiled on Linux to find out. NOT COMPILED ON LINUX (the
// whole file is inside #if); Xcode builds it on the macOS runner.
#if canImport(AuthenticationServices) && os(iOS)
import AuthenticationServices
import Foundation
import Strava
import UIKit

@MainActor
public final class StravaWebAuthenticator: NSObject, ASWebAuthenticationPresentationContextProviding {
    private var session: ASWebAuthenticationSession?

    public override init() {}

    /// Runs the consent flow; the client stores the tokens.
    public func connect(client: StravaClient) async throws -> StravaTokens {
        guard client.config.isConfigured, let scheme = client.config.callbackScheme else {
            throw StravaError.notConfigured
        }
        let state = UUID().uuidString
        let url = client.authorizeURL(state: state)
        let callback: URL = try await withCheckedThrowingContinuation { cont in
            let s = ASWebAuthenticationSession(url: url, callbackURLScheme: scheme) { url, error in
                if let url {
                    cont.resume(returning: url)
                } else if let e = error as? ASWebAuthenticationSessionError, e.code == .canceledLogin {
                    cont.resume(throwing: StravaError.authorizationDenied)
                } else {
                    cont.resume(throwing: StravaError.transient(error.map { String(describing: $0) } ?? "no callback"))
                }
            }
            s.presentationContextProvider = self
            // Share Safari's cookies, so a rider signed in to Strava there
            // only has to approve.
            s.prefersEphemeralWebBrowserSession = false
            self.session = s
            if !s.start() {
                cont.resume(throwing: StravaError.transient("the sign-in sheet did not open"))
            }
        }
        session = nil
        return try await client.completeAuthorization(callback: callback, expectedState: state)
    }

    public func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        return scenes.flatMap(\.windows).first(where: \.isKeyWindow) ?? ASPresentationAnchor()
    }
}
#endif
