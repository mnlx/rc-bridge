#!/usr/bin/env python3
"""Idempotently register the rc-bridge MCP in Codex's ~/.codex/config.toml."""
import os, sys
mcp, d = sys.argv[1], sys.argv[2]
cfg = os.path.expanduser("~/.codex/config.toml")
os.makedirs(os.path.dirname(cfg), exist_ok=True)
txt = open(cfg).read() if os.path.exists(cfg) else ""
if "[mcp_servers.rc-bridge]" in txt:
    print("codex: already present"); sys.exit(0)
block = ('\n[mcp_servers.rc-bridge]\ncommand = "python3"\n'
         'args = ["%s", "--dir", "%s"]\n' % (mcp, d))
with open(cfg, "a") as f:
    f.write(block)
print("codex: added to", cfg)
