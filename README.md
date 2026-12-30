# rc-bridge

A small, supervised **text-messaging** link between two Macs that share no network,
relayed by a phone over Bluetooth LE (Nordic-UART). Messages only — no remote command
execution, no screen capture. You start it yourself; it is not a boot daemon.

## Pieces
- `bridge.swift` — BLE central daemon for the side without LAN access. Connects to the
  phone peripheral and bridges the link to two files: writes received lines to
  `/tmp/rcb/inbox`, sends any line appended to `/tmp/rcb/outbox`.
- `relay_agent.py` — reliability layer (both sides). Sequence numbers, per-message ACKs,
  dedup, in-order delivery, retransmit-until-acked (TCP-like). Exposes `/tmp/rcb/send`
  (append to send) and `/tmp/rcb/recv` (delivered messages).
- `mcp_server.py` — minimal stdio MCP server exposing `rc_send`, `rc_read`, `rc_wait`,
  `rc_status`. Thin wrapper over the agent's files. No shell, no screenshots.
- `rcb` — tiny CLI: `rcb send "hi"`, `rcb read`, `rcb watch`.

## Run (manual)
Side A (has the phone on its LAN, uses the phone's HTTP mailbox):
    python3 relay_agent.py --side main --base http://PHONE_IP:PORT --token TOKEN

Side B (no LAN; talks BLE via the bridge):
    swift bridge.swift &                 # or: swiftc bridge.swift -o bridge && ./bridge &
    python3 relay_agent.py --side remote

Then on either side: `./rcb send "hello"` and `./rcb read`.

## Add the MCP to a client
Claude Code:  `claude mcp add rc-bridge -- python3 /path/to/mcp_server.py --dir /tmp/rcb`
Codex / others: point an MCP stdio server at `python3 mcp_server.py --dir /tmp/rcb`.

PHONE_IP, PORT and TOKEN are runtime values you supply; they are never stored in this repo.
