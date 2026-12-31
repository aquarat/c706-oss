// SPDX-License-Identifier: GPL-3.0-or-later
//
// The link over BLE GATT (docs/design/link-protocol.md, section 1.1) with
// CoreBluetooth: one central manager with state restoration, so iOS relaunches
// the app in the background when the C706 comes into range and the ride sync
// runs without the app open (bluetooth-central background mode, set in the
// app's Info.plist).
//
// Connection order: a peripheral handed back by state restoration, then one
// already connected to iOS (the C706 shares its link with AMS/ANCS), then the
// remembered peripheral by identifier (a pending connect never times out on
// iOS, which is what lets the app wait for the device), and only then a scan
// for the service UUID. Every GATT step has a deadline (rowing D83).
//
// NOT COMPILED ON LINUX: CoreBluetooth exists only on Apple platforms. This
// file builds only in Xcode on the macOS runner.
#if canImport(CoreBluetooth)
import C706Protocol
import CoreBluetooth
import Foundation

public enum BLELinkError: Error, Equatable {
    case poweredOff
    case unauthorized
    case unsupported
    case timeout(String)
    case missingCharacteristic(String)
    case gatt(String)
    case disconnected
}

/// One connected, discovered and subscribed C706. Frames go to the
/// characteristic of their channel; notifications come back on `incoming`.
public final class BLELinkChannel: LinkChannel, @unchecked Sendable {
    public let kind = LinkKind.ble
    public let incoming: AsyncStream<(LinkChan, Data)>
    let sink: AsyncStream<(LinkChan, Data)>.Continuation
    let peripheral: CBPeripheral
    let ctrl: CBCharacteristic
    let bulk: CBCharacteristic
    let status: CBCharacteristic
    weak var central: BLECentral?
    private let lock = NSLock()
    private var writeWaiters: [CheckedContinuation<Void, Error>] = []
    private var readyWaiters: [CheckedContinuation<Void, Never>] = []

    init(peripheral: CBPeripheral, ctrl: CBCharacteristic, bulk: CBCharacteristic, status: CBCharacteristic,
         central: BLECentral) {
        self.peripheral = peripheral
        self.ctrl = ctrl
        self.bulk = bulk
        self.status = status
        self.central = central
        (incoming, sink) = AsyncStream<(LinkChan, Data)>.makeStream(bufferingPolicy: .unbounded)
    }

    public var identifier: UUID { peripheral.identifier }

    public func send(_ chan: LinkChan, _ frame: Data, withResponse: Bool) async throws {
        let c: CBCharacteristic
        switch chan {
        case .ctrl: c = ctrl
        case .bulk: c = bulk
        case .status: throw BLELinkError.gatt("status is read-only")
        }
        guard let central else { throw BLELinkError.disconnected }
        if withResponse {
            try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
                central.queue.async {
                    guard self.peripheral.state == .connected else {
                        cont.resume(throwing: BLELinkError.disconnected)
                        return
                    }
                    self.lock.withLock { self.writeWaiters.append(cont) }
                    self.peripheral.writeValue(frame, for: c, type: .withResponse)
                }
            }
        } else {
            // Flow control for write-without-response: wait until CoreBluetooth
            // has room (peripheralIsReady(toSendWriteWithoutResponse:)).
            while true {
                let ready: Bool = await withCheckedContinuation { cont in
                    central.queue.async {
                        cont.resume(returning: self.peripheral.state == .connected
                                    && self.peripheral.canSendWriteWithoutResponse)
                    }
                }
                if ready { break }
                guard peripheral.state == .connected else { throw BLELinkError.disconnected }
                await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                    central.queue.async {
                        if self.peripheral.canSendWriteWithoutResponse || self.peripheral.state != .connected {
                            cont.resume()
                        } else {
                            self.lock.withLock { self.readyWaiters.append(cont) }
                        }
                    }
                }
            }
            central.queue.async {
                self.peripheral.writeValue(frame, for: c, type: .withoutResponse)
            }
        }
    }

    public func close() async {
        central?.cancel(self)
    }

    // Called on the central's queue.
    func didWrite(error: Error?) {
        let w: CheckedContinuation<Void, Error>? = lock.withLock {
            writeWaiters.isEmpty ? nil : writeWaiters.removeFirst()
        }
        if let error { w?.resume(throwing: BLELinkError.gatt(error.localizedDescription)) } else { w?.resume() }
    }

    func readyToWrite() {
        let w: [CheckedContinuation<Void, Never>] = lock.withLock {
            let all = readyWaiters
            readyWaiters = []
            return all
        }
        for c in w { c.resume() }
    }

    func deliver(_ c: CBCharacteristic, _ value: Data) {
        switch c.uuid {
        case BLECentral.ctrlUUID: sink.yield((.ctrl, value))
        case BLECentral.bulkUUID: sink.yield((.bulk, value))
        case BLECentral.statusUUID: sink.yield((.status, value))
        default: break
        }
    }

    func finish() {
        let (w, r): ([CheckedContinuation<Void, Error>], [CheckedContinuation<Void, Never>]) = lock.withLock {
            let x = (writeWaiters, readyWaiters)
            writeWaiters = []
            readyWaiters = []
            return x
        }
        for c in w { c.resume(throwing: BLELinkError.disconnected) }
        for c in r { c.resume() }
        sink.finish()
    }
}

/// The app's one CoreBluetooth central for the C706.
public final class BLECentral: NSObject, @unchecked Sendable {
    public enum State: Equatable, Sendable {
        case off
        case unauthorized
        case unsupported
        case searching
        case connecting
        case connected
    }

    static let serviceUUID = CBUUID(string: Link.serviceUUID)
    static let ctrlUUID = CBUUID(string: Link.ctrlUUID)
    static let bulkUUID = CBUUID(string: Link.bulkUUID)
    static let statusUUID = CBUUID(string: Link.statusUUID)

    let queue = DispatchQueue(label: "c706.ble")
    private var manager: CBCentralManager!
    private let defaults: UserDefaults
    private let knownKey = "c706.ble.peripheral"
    private var peripheral: CBPeripheral?
    private var channel: BLELinkChannel?
    private var found: [CBUUID: CBCharacteristic] = [:]
    private var subscribed = Set<CBUUID>()
    private var deadline: DispatchWorkItem?
    private var wanted = false

    /// Called on the central's queue when a link is ready for a LinkSession.
    public var onLink: (@Sendable (BLELinkChannel) -> Void)?
    /// Called on the central's queue when the state changes.
    public var onState: (@Sendable (State, String?) -> Void)?

    /// `restoreIdentifier` turns on state restoration; iOS hands the
    /// peripherals back in `willRestoreState` after relaunching the app.
    public init(restoreIdentifier: String? = "uk.co.aquarat.mp-oss-cycling-computer.central", defaults: UserDefaults = .standard) {
        self.defaults = defaults
        super.init()
        var opts: [String: Any] = [CBCentralManagerOptionShowPowerAlertKey: true]
        if let restoreIdentifier { opts[CBCentralManagerOptionRestoreIdentifierKey] = restoreIdentifier }
        manager = CBCentralManager(delegate: self, queue: queue, options: opts)
    }

    /// The identifier of the C706 this phone last connected to.
    public var knownPeripheral: UUID? {
        defaults.string(forKey: knownKey).flatMap(UUID.init(uuidString:))
    }

    /// Start (or keep) looking for the device and connect when it appears.
    public func start() {
        queue.async {
            self.wanted = true
            self.reconnect()
        }
    }

    /// Disconnect and stop looking.
    public func stop() {
        queue.async {
            self.wanted = false
            self.manager.stopScan()
            if let p = self.peripheral { self.manager.cancelPeripheralConnection(p) }
        }
    }

    /// Forget the remembered device (the rider must also forget it in iOS
    /// Settings, Bluetooth, or every encrypted reconnect fails: rowing D35).
    public func forget() {
        queue.async {
            self.defaults.removeObject(forKey: self.knownKey)
            if let p = self.peripheral { self.manager.cancelPeripheralConnection(p) }
            self.peripheral = nil
        }
    }

    func cancel(_ ch: BLELinkChannel) {
        queue.async { self.manager.cancelPeripheralConnection(ch.peripheral) }
    }

    private func report(_ s: State, _ detail: String? = nil) {
        onState?(s, detail)
    }

    private func reconnect() {
        guard wanted else { return }
        switch manager.state {
        case .poweredOn: break
        case .unauthorized: report(.unauthorized); return
        case .unsupported: report(.unsupported); return
        case .poweredOff: report(.off); return
        default: return
        }
        if let p = peripheral, p.state == .connected || p.state == .connecting {
            if p.state == .connected && channel == nil { discover(p) }
            return
        }
        if let p = manager.retrieveConnectedPeripherals(withServices: [BLECentral.serviceUUID]).first {
            connect(p)
            return
        }
        if let id = knownPeripheral, let p = manager.retrievePeripherals(withIdentifiers: [id]).first {
            connect(p)
            return
        }
        report(.searching)
        manager.scanForPeripherals(withServices: [BLECentral.serviceUUID], options: nil)
    }

    private func connect(_ p: CBPeripheral) {
        manager.stopScan()
        peripheral = p
        p.delegate = self
        report(.connecting)
        // No timeout on purpose: iOS keeps the request pending until the
        // device is in range, also while the app is in the background.
        manager.connect(p, options: nil)
    }

    private func discover(_ p: CBPeripheral) {
        found = [:]
        subscribed = []
        arm("service discovery")
        p.discoverServices([BLECentral.serviceUUID])
    }

    /// A deadline for one GATT step; on expiry the link is dropped and the
    /// connection is requested again.
    private func arm(_ step: String, seconds: Double = 10) {
        deadline?.cancel()
        let w = DispatchWorkItem { [weak self] in
            guard let self, let p = self.peripheral else { return }
            self.report(.connecting, "no answer to \(step)")
            self.manager.cancelPeripheralConnection(p)
        }
        deadline = w
        queue.asyncAfter(deadline: .now() + seconds, execute: w)
    }

    private func disarm() {
        deadline?.cancel()
        deadline = nil
    }

    private func linkUp(_ p: CBPeripheral) {
        disarm()
        guard let c = found[BLECentral.ctrlUUID], let b = found[BLECentral.bulkUUID],
              let s = found[BLECentral.statusUUID] else { return }
        defaults.set(p.identifier.uuidString, forKey: knownKey)
        let ch = BLELinkChannel(peripheral: p, ctrl: c, bulk: b, status: s, central: self)
        channel = ch
        report(.connected)
        onLink?(ch)
    }
}

extension BLECentral: CBCentralManagerDelegate {
    public func centralManagerDidUpdateState(_ central: CBCentralManager) {
        if central.state != .poweredOn {
            channel?.finish()
            channel = nil
        }
        reconnect()
    }

    public func centralManager(_ central: CBCentralManager, willRestoreState dict: [String: Any]) {
        // Relaunched by iOS for a Bluetooth event: take the peripheral back.
        wanted = true
        if let ps = dict[CBCentralManagerRestoredStatePeripheralsKey] as? [CBPeripheral], let p = ps.first {
            peripheral = p
            p.delegate = self
        }
    }

    public func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                               advertisementData: [String: Any], rssi RSSI: NSNumber) {
        connect(peripheral)
    }

    public func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        discover(peripheral)
    }

    public func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        report(.connecting, error?.localizedDescription)
        queue.asyncAfter(deadline: .now() + 2) { [weak self] in self?.reconnect() }
    }

    public func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral,
                               error: Error?) {
        disarm()
        channel?.finish()
        channel = nil
        report(.connecting, error?.localizedDescription)
        // Ask again at once: the pending connect completes when the device
        // is back in range, in the background too.
        if wanted { connect(peripheral) }
    }
}

extension BLECentral: CBPeripheralDelegate {
    public func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard error == nil, let s = peripheral.services?.first(where: { $0.uuid == BLECentral.serviceUUID }) else {
            report(.connecting, "no C706 link service")
            manager.cancelPeripheralConnection(peripheral)
            return
        }
        arm("characteristic discovery")
        peripheral.discoverCharacteristics([BLECentral.ctrlUUID, BLECentral.bulkUUID, BLECentral.statusUUID], for: s)
    }

    public func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        for c in service.characteristics ?? [] { found[c.uuid] = c }
        let need = [BLECentral.ctrlUUID, BLECentral.bulkUUID, BLECentral.statusUUID]
        guard error == nil, need.allSatisfy({ found[$0] != nil }) else {
            report(.connecting, "link characteristics missing")
            manager.cancelPeripheralConnection(peripheral)
            return
        }
        // Subscribing to an encrypted characteristic makes iOS pair the first
        // time (numeric comparison on the C706's screen); allow time for that.
        arm("subscription", seconds: 60)
        for u in need { peripheral.setNotifyValue(true, for: found[u]!) }
    }

    public func peripheral(_ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic,
                           error: Error?) {
        if let error {
            report(.connecting, "subscription failed: \(error.localizedDescription)")
            manager.cancelPeripheralConnection(peripheral)
            return
        }
        if characteristic.isNotifying { subscribed.insert(characteristic.uuid) }
        if subscribed.count == 3 && channel == nil { linkUp(peripheral) }
    }

    public func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard error == nil, let v = characteristic.value else { return }
        channel?.deliver(characteristic, v)
    }

    public func peripheral(_ peripheral: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic, error: Error?) {
        channel?.didWrite(error: error)
    }

    public func peripheralIsReady(toSendWriteWithoutResponse peripheral: CBPeripheral) {
        channel?.readyToWrite()
    }

    public func peripheral(_ peripheral: CBPeripheral, didModifyServices invalidatedServices: [CBService]) {
        // Service Changed from new firmware: discover again.
        channel?.finish()
        channel = nil
        discover(peripheral)
    }
}
#endif
