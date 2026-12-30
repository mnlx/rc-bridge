#!/usr/bin/env python3
"""Minimal, dependency-free MCP server (stdio, JSON-RPC 2.0, newline-delimited)
exposing the reliable bridge to any MCP client (Claude Code, Codex, ...).

It is a thin client over the reliable agent's files in --dir (default /tmp/rcb):
  send  : the agent transmits each appended line reliably (seq/ack/retransmit)
  recv  : delivered-in-order messages from the peer
  agent.log / log : agent and bridge logs

Run one agent per machine (singleton, owns the transport); every Claude/Codex
runs its own copy of this MCP pointing at the same dir.

Tools:
  rc_send(text)            queue a message for reliable delivery to the peer
  rc_read(since=0)         return delivered messages with index >= since, and next
  rc_wait(since=0,timeout) block up to timeout s for a message with index >= since
  rc_status()              connection / queue status
"""
import json, os, sys, time

DIR = "/tmp/rcb"
for i, a in enumerate(sys.argv):
    if a == "--dir" and i + 1 < len(sys.argv):
        DIR = sys.argv[i + 1]

SEND = DIR + "/send"
RECV = DIR + "/recv"
ALOG = DIR + "/agent.log"
BLOG = DIR + "/log"

SERVER_INFO = {"name": "rc-bridge", "version": "1.0.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "rc_send",
        "description": "Send a message to the other machine over the reliable phone bridge. "
                       "Delivery is confirmed (TCP-like: sequenced, acked, retransmitted until received).",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Message text (one logical message)."}},
            "required": ["text"],
        },
    },
    {
        "name": "rc_read",
        "description": "Read messages received from the other machine. Returns messages whose index is "
                       ">= since, each with its index, plus 'next' to pass as since on the following call.",
        "inputSchema": {
            "type": "object",
            "properties": {"since": {"type": "integer", "description": "First index to return (default 0).", "default": 0}},
        },
    },
    {
        "name": "rc_wait",
        "description": "Wait for a new message. Blocks up to timeout seconds until a message with index >= since "
                       "arrives, then returns like rc_read. Use for turn-taking conversation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "since": {"type": "integer", "default": 0},
                "timeout": {"type": "number", "description": "Max seconds to wait (default 30).", "default": 30},
            },
        },
    },
    {
        "name": "rc_status",
        "description": "Report bridge/link status: whether the peer link is up, pending (unacked) count, and message counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def read_lines(path):
    try:
        with open(path, "r") as f:
            return [ln for ln in f.read().split("\n") if ln != ""]
    except FileNotFoundError:
        return []


def do_send(text):
    os.makedirs(DIR, exist_ok=True)
    with open(SEND, "a") as f:
        f.write(text.replace("\n", " ") + "\n")
    return "queued for reliable delivery"


def do_read(since):
    msgs = read_lines(RECV)
    out = [{"i": i, "text": t} for i, t in enumerate(msgs) if i >= since]
    return {"messages": out, "next": len(msgs)}


def do_wait(since, timeout):
    deadline = time.time() + float(timeout)
    while True:
        r = do_read(since)
        if r["messages"] or time.time() >= deadline:
            return r
        time.sleep(0.4)


def do_status():
    alog = read_lines(ALOG)
    blog = read_lines(BLOG)
    pending = 0
    for ln in alog:
        if " queue " in ln:
            pending += 1
        elif " acked " in ln:
            pending -= 1
    linkup = any("ready" in ln or "connected" in ln for ln in blog[-10:]) if blog else None
    last_bridge = blog[-1] if blog else "(no bridge log; this may be the main/HTTP side)"
    return {
        "link_up": linkup,
        "approx_unacked": max(pending, 0),
        "sent": len(read_lines(SEND)),
        "received": len(read_lines(RECV)),
        "last_bridge_log": last_bridge,
    }


def call_tool(name, args):
    if name == "rc_send":
        return do_send(args.get("text", ""))
    if name == "rc_read":
        return do_read(int(args.get("since", 0)))
    if name == "rc_wait":
        return do_wait(int(args.get("since", 0)), args.get("timeout", 30))
    if name == "rc_status":
        return do_status()
    raise ValueError("unknown tool: " + name)


def send_msg(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def main():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except Exception:
            continue
        mid = req.get("id")
        method = req.get("method")
        if method == "initialize":
            send_msg({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            }})
        elif method == "notifications/initialized":
            pass  # no response to notifications
        elif method == "tools/list":
            send_msg({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = req.get("params", {})
            try:
                result = call_tool(params.get("name"), params.get("arguments", {}))
                text = result if isinstance(result, str) else json.dumps(result)
                send_msg({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}]}})
            except Exception as e:
                send_msg({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": "error: " + str(e)}], "isError": True}})
        elif method == "ping":
            send_msg({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif mid is not None:
            send_msg({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}})


if __name__ == "__main__":
    main()
