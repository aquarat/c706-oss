// SPDX-License-Identifier: GPL-3.0-or-later
//
// Where the Strava tokens live: the Keychain on Apple platforms (this device
// only, readable after the first unlock so background uploads work while the
// phone is locked), memory in tests.
import Foundation
#if canImport(Security)
import Security
#endif

public protocol StravaTokenStore: Sendable {
    func load() throws -> StravaTokens?
    func save(_ tokens: StravaTokens) throws
    func clear() throws
}

public final class InMemoryTokenStore: StravaTokenStore, @unchecked Sendable {
    private let lock = NSLock()
    private var tokens: StravaTokens?

    public init(_ tokens: StravaTokens? = nil) { self.tokens = tokens }

    public func load() throws -> StravaTokens? {
        lock.lock(); defer { lock.unlock() }
        return tokens
    }

    public func save(_ tokens: StravaTokens) throws {
        lock.lock(); defer { lock.unlock() }
        self.tokens = tokens
    }

    public func clear() throws {
        lock.lock(); defer { lock.unlock() }
        tokens = nil
    }
}

#if canImport(Security)
public struct KeychainError: Error, Equatable, Sendable {
    public let status: Int32
}

public struct KeychainTokenStore: StravaTokenStore {
    let service: String
    let account: String

    public init(service: String = "uk.co.aquarat.mp-oss-cycling-computer.strava", account: String = "tokens") {
        self.service = service
        self.account = account
    }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account]
    }

    public func load() throws -> StravaTokens? {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: CFTypeRef?
        let status = SecItemCopyMatching(q as CFDictionary, &out)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = out as? Data else { throw KeychainError(status: status) }
        return try JSONDecoder().decode(StravaTokens.self, from: data)
    }

    public func save(_ tokens: StravaTokens) throws {
        let data = try JSONEncoder().encode(tokens)
        let update: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        var status = SecItemUpdate(query as CFDictionary, update as CFDictionary)
        if status == errSecItemNotFound {
            var add = query
            for (k, v) in update { add[k] = v }
            status = SecItemAdd(add as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw KeychainError(status: status) }
    }

    public func clear() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw KeychainError(status: status) }
    }
}
#endif
