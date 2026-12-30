// BLE (Nordic-UART) central bridge. Connects to the phone peripheral and bridges
// the link to two files so a terminal app can talk over it:
//   inbox  <- messages received from the peer (one per line, appended)
//   outbox -> lines you append here are sent to the peer
// Usage: swift bridge.swift   (run in background; tail inbox, echo >> outbox)
import CoreBluetooth
import Foundation

let SVC = CBUUID(string: "6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
let RX  = CBUUID(string: "6E400002-B5A3-F393-E0A9-E50E24DCCA9E") // write  central->peripheral
let TX  = CBUUID(string: "6E400003-B5A3-F393-E0A9-E50E24DCCA9E") // notify peripheral->central

let dir = "/tmp/rcb"
let inboxPath  = dir + "/inbox"
let outboxPath = dir + "/outbox"

func log(_ s: String) { FileHandle.standardError.write((s + "\n").data(using: .utf8)!) }

final class Bridge: NSObject, CBCentralManagerDelegate, CBPeripheralDelegate {
    var central: CBCentralManager!
    var periph: CBPeripheral?
    var rxChar: CBCharacteristic?
    var outOffset: UInt64 = 0
    var rxBuf = Data()

    override init() {
        super.init()
        let fm = FileManager.default
        try? fm.createDirectory(atPath: dir, withIntermediateDirectories: true)
        if !fm.fileExists(atPath: inboxPath)  { fm.createFile(atPath: inboxPath,  contents: nil) }
        if !fm.fileExists(atPath: outboxPath) { fm.createFile(atPath: outboxPath, contents: nil) }
        // start reading outbox from its current end, so old content isn't resent
        if let h = try? FileHandle(forReadingFrom: URL(fileURLWithPath: outboxPath)) {
            outOffset = (try? h.seekToEnd()) ?? 0; try? h.close()
        }
        central = CBCentralManager(delegate: self, queue: nil)
    }

    func centralManagerDidUpdateState(_ c: CBCentralManager) {
        if c.state == .poweredOn {
            log("scanning"); c.scanForPeripherals(withServices: [SVC], options: nil)
        } else { log("state=\(c.state.rawValue)") }
    }

    func centralManager(_ c: CBCentralManager, didDiscover p: CBPeripheral,
                        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        log("found \(p.name ?? "?") rssi=\(RSSI)")
        periph = p; c.stopScan(); c.connect(p, options: nil)
    }

    func centralManager(_ c: CBCentralManager, didConnect p: CBPeripheral) {
        log("connected"); p.delegate = self; p.discoverServices([SVC])
    }

    func centralManager(_ c: CBCentralManager, didFailToConnect p: CBPeripheral, error: Error?) {
        log("connect failed; rescan"); c.scanForPeripherals(withServices: [SVC], options: nil)
    }

    func centralManager(_ c: CBCentralManager, didDisconnectPeripheral p: CBPeripheral, error: Error?) {
        log("disconnected; rescan"); rxChar = nil
        c.scanForPeripherals(withServices: [SVC], options: nil)
    }

    func peripheral(_ p: CBPeripheral, didDiscoverServices error: Error?) {
        for s in p.services ?? [] where s.uuid == SVC { p.discoverCharacteristics([RX, TX], for: s) }
    }

    func peripheral(_ p: CBPeripheral, didDiscoverCharacteristicsFor s: CBService, error: Error?) {
        for ch in s.characteristics ?? [] {
            if ch.uuid == RX { rxChar = ch }
            if ch.uuid == TX { p.setNotifyValue(true, for: ch) }
        }
        log("ready")
        startOutboxPump()
    }

    func peripheral(_ p: CBPeripheral, didUpdateValueFor ch: CBCharacteristic, error: Error?) {
        guard ch.uuid == TX, let d = ch.value else { return }
        rxBuf.append(d)
        while let nl = rxBuf.firstIndex(of: 0x0a) {
            let line = rxBuf.subdata(in: rxBuf.startIndex..<nl)
            rxBuf.removeSubrange(rxBuf.startIndex...nl)
            guard let s = String(data: line, encoding: .utf8) else { continue }
            let out = (s + "\n").data(using: .utf8)!
            if let h = try? FileHandle(forWritingTo: URL(fileURLWithPath: inboxPath)) {
                h.seekToEndOfFile(); h.write(out); try? h.close()
            }
            FileHandle.standardOutput.write(("<< " + s + "\n").data(using: .utf8)!)
        }
    }

    func send(_ text: String) {
        guard let p = periph, let ch = rxChar else { return }
        var data = (text + "\n").data(using: .utf8)!
        while !data.isEmpty {
            let n = min(20, data.count)
            p.writeValue(data.prefix(n), for: ch, type: .withoutResponse)
            data.removeFirst(n)
            usleep(12000)
        }
    }

    func startOutboxPump() {
        DispatchQueue.global().async {
            while true {
                if let h = try? FileHandle(forReadingFrom: URL(fileURLWithPath: outboxPath)) {
                    try? h.seek(toOffset: self.outOffset)
                    let d = h.readDataToEndOfFile()
                    self.outOffset = (try? h.offset()) ?? self.outOffset
                    try? h.close()
                    if !d.isEmpty, let s = String(data: d, encoding: .utf8) {
                        for line in s.split(separator: "\n", omittingEmptySubsequences: true) {
                            let t = String(line)
                            DispatchQueue.main.async { self.send(t) }
                        }
                    }
                }
                usleep(250_000)
            }
        }
    }
}

let b = Bridge()
withExtendedLifetime(b) { RunLoop.main.run() }
