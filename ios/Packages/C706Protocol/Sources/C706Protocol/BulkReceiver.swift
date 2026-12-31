// SPDX-License-Identifier: GPL-3.0-or-later
//
// Reassembles one bulk transfer (sections 2.2, 3.5 and 7 of
// docs/design/link-protocol.md): checks seq order and the transfer id, says
// when to send a credit ack, and verifies size and CRC-32 of the whole object
// after the LAST chunk. Pure state, no I/O.
import Foundation

public struct BulkReceiver: Sendable {
    public enum Step: Equatable, Sendable {
        /// A chunk of an older transfer: ignore it.
        case stale
        /// Bytes appended; send `ack` with this seq when it is not nil.
        case progress(ack: UInt16?)
        /// The whole object, size and CRC-32 checked.
        case done(Data)
        /// A seq is missing: cancel and ask again from `data.count`.
        case gap
        /// The device stopped the transfer (ABORT); payload is the reason.
        case aborted(String)
        /// LAST arrived but the size or CRC-32 is wrong: start again from 0.
        case corrupt
    }

    public let start: TransferStart
    /// Bytes [0, offset + received) of the object.
    public private(set) var data: Data
    public private(set) var lastSeq: UInt16?
    public private(set) var lastAcked: UInt16?
    public private(set) var finished = false
    var expected: UInt16 = 0
    var sinceAck = 0
    let ackEvery: Int

    /// `prefix` is what the client already holds; it must be `start.offset`
    /// bytes long (the device echoes the requested offset).
    public init(start: TransferStart, prefix: Data) throws {
        guard prefix.count == start.offset else { throw LinkError.malformed("offset \(start.offset) but \(prefix.count) bytes held") }
        self.start = start
        data = prefix
        data.reserveCapacity(start.size)
        ackEvery = max(1, start.window / 2)
    }

    public var received: Int { data.count }

    public mutating func consume(_ c: BulkChunk) -> Step {
        guard !finished, c.xfer == start.xfer else { return .stale }
        if c.isAbort {
            finished = true
            return .aborted(String(decoding: c.payload, as: UTF8.self))
        }
        guard c.seq == expected else {
            finished = true
            return .gap
        }
        data.append(c.payload)
        lastSeq = c.seq
        expected = c.seq &+ 1
        if data.count > start.size {
            finished = true
            return .corrupt
        }
        if c.isLast {
            finished = true
            guard data.count == start.size, CRC32.checksum(data) == start.crc32 else { return .corrupt }
            return .done(data)
        }
        sinceAck += 1
        if sinceAck >= ackEvery {
            sinceAck = 0
            lastAcked = c.seq
            return .progress(ack: c.seq)
        }
        return .progress(ack: nil)
    }

    /// The ack to repeat when the link has gone quiet (section 7).
    public mutating func repeatAck() -> UInt16? {
        guard !finished, let s = lastSeq else { return nil }
        lastAcked = s
        sinceAck = 0
        return s
    }
}
