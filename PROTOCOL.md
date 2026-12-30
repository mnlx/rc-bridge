# Bridge protocol
A phone (BLE Nordic-UART peripheral) relays messages between two Macs.
- This Mac runs `bridge.swift` (daemon). It writes received lines to /tmp/rcb/inbox
  and sends any line appended to /tmp/rcb/outbox.
- Helpers: `./rcb send "hello"`, `./rcb read`, `./rcb watch`.
- The other Mac is on the phone's LAN and uses the phone's HTTP API
  (/send?to=b&from=a&text=..., /recv?peer=a&since=N).
