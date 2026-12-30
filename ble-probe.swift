import CoreBluetooth
final class D:NSObject,CBCentralManagerDelegate{
 func centralManagerDidUpdateState(_ c:CBCentralManager){print("BLESTATE=\(c.state.rawValue)");exit(0)}
}
let d=D()
let m=CBCentralManager(delegate:d,queue:nil)
RunLoop.main.run()
