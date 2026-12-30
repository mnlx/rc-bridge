#!/usr/bin/env python3
"""Reliable (TCP-like) messaging over the phone bridge.

Runs on both Macs. Adds sequence numbers, per-message ACKs, dedup, in-order
delivery and automatic retransmit-until-acked on top of the raw link.

Wire frames (one per line through the transport):
  D <epoch> <seq> <base64(text)>   data
  A <epoch> <seq>                  acknowledgement of a received data frame
The epoch is random per process start; the receiver resets its stream when it
sees a new epoch, so a restart/reboot on either side resyncs cleanly.

User interface (plaintext, one message per line):
  --send-file : append a line here to send it reliably
  --recv-file : delivered messages appear here, in order, exactly once

Transports:
  --side remote : read raw <--inbox>, write raw <--outbox>  (the Swift BLE bridge)
  --side main   : HTTP to the phone (/send?to&from&text, /recv?peer&since)
"""
import argparse, base64, json, os, sys, threading, time, urllib.parse, urllib.request

RTO = 2.0          # seconds before retransmitting an unacked frame
TICK = 0.3         # main loop period


def b64e(s): return base64.b64encode(s.encode("utf-8")).decode("ascii")
def b64d(s): return base64.b64decode(s.encode("ascii")).decode("utf-8", "replace")


class Transport:
    def send(self, line): raise NotImplementedError
    def poll(self):       raise NotImplementedError  # -> list[str] new wire lines


class FileTransport(Transport):
    """Remote side: talk to the Swift BLE bridge via its inbox/outbox files."""
    def __init__(self, inbox, outbox):
        self.inbox, self.outbox = inbox, outbox
        open(self.outbox, "a").close(); open(self.inbox, "a").close()
        self.off = os.path.getsize(self.inbox)
    def send(self, line):
        with open(self.outbox, "a") as f:
            f.write(line + "\n"); f.flush()
    def poll(self):
        out = []
        with open(self.inbox, "r") as f:
            f.seek(self.off)
            data = f.read()
            self.off = f.tell()
        for ln in data.splitlines():
            if ln.strip():
                out.append(ln.strip())
        return out


class HttpTransport(Transport):
    """Main side: talk to the phone's HTTP mailbox."""
    def __init__(self, base, token, to, frm, peer):
        self.base, self.token, self.to, self.frm, self.peer = base, token, to, frm, peer
        self.since = 0
    def _get(self, path, **params):
        params["token"] = self.token
        url = self.base + path + "?" + urllib.parse.urlencode(params)
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.read().decode("utf-8")
    def send(self, line):
        self._get("/send", to=self.to, **{"from": self.frm}, text=line)
    def poll(self):
        try:
            body = self._get("/recv", peer=self.peer, since=self.since)
            obj = json.loads(body)
        except Exception:
            return []
        out = [m["text"] for m in obj.get("messages", [])]
        self.since = obj.get("next", self.since)
        return out


class Reliable:
    def __init__(self, tr, send_file, recv_file, log_file):
        self.tr = tr
        self.send_file, self.recv_file, self.log_file = send_file, recv_file, log_file
        for p in (send_file, recv_file, log_file):
            open(p, "a").close()
        self.send_off = os.path.getsize(send_file)
        # a fresh random epoch each process start; the peer resets its receive
        # stream when it sees a new epoch, so a restart/reboot resyncs cleanly.
        self.epoch = "%08x" % (int(time.time() * 1000) & 0xffffffff ^ (os.getpid() << 8))
        self.send_seq = 0
        self.pending = {}          # seq -> [b64text, last_sent]
        self.recv_epoch = None     # peer's current epoch
        self.recv_next = 1         # next in-order seq to deliver
        self.buf = {}              # seq -> text held for in-order delivery
        self.lock = threading.Lock()

    def log(self, *a):
        with open(self.log_file, "a") as f:
            f.write("%.3f " % time.time() + " ".join(str(x) for x in a) + "\n")

    def _read_user_sends(self):
        with open(self.send_file, "r") as f:
            f.seek(self.send_off)
            data = f.read()
            self.send_off = f.tell()
        for ln in data.splitlines():
            if ln == "":
                continue
            self.send_seq += 1
            seq = self.send_seq
            b = b64e(ln)
            self.pending[seq] = [b, 0.0]       # last_sent=0 -> send immediately
            self.log("queue", seq, repr(ln))

    def _deliver(self, seq, text):
        if seq < self.recv_next:
            return                              # already delivered
        self.buf[seq] = text
        while self.recv_next in self.buf:
            t = self.buf.pop(self.recv_next)
            with open(self.recv_file, "a") as f:
                f.write(t + "\n"); f.flush()
            self.log("deliver", self.recv_next, repr(t))
            self.recv_next += 1

    def _handle(self, line):
        parts = line.split(" ", 3)
        if parts[0] == "A" and len(parts) >= 3:
            ep = parts[1]
            try: seq = int(parts[2])
            except ValueError: return
            if ep == self.epoch and seq in self.pending:   # ack for our current epoch
                self.pending.pop(seq)
                self.log("acked", seq)
        elif parts[0] == "D" and len(parts) >= 4:
            ep = parts[1]
            try: seq = int(parts[2])
            except ValueError: return
            if ep != self.recv_epoch:                      # peer (re)started: resync
                self.recv_epoch = ep
                self.recv_next = 1
                self.buf = {}
                self.log("peer epoch", ep)
            self.tr.send("A %s %d" % (ep, seq))            # always ack (even duplicates)
            self._deliver(seq, b64d(parts[3]))

    def loop(self):
        self.log("agent up")
        while True:
            self._read_user_sends()
            for ln in self.tr.poll():
                self._handle(ln)
            now = time.time()
            for seq, st in list(self.pending.items()):
                if now - st[1] >= RTO:
                    self.tr.send("D %s %d %s" % (self.epoch, seq, st[0]))
                    st[1] = now
                    self.log("tx", seq)
            time.sleep(TICK)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", required=True, choices=["main", "remote"])
    ap.add_argument("--dir", default="/tmp/rcb")
    # file transport (remote)
    ap.add_argument("--inbox"); ap.add_argument("--outbox")
    # http transport (main)
    ap.add_argument("--base"); ap.add_argument("--token")
    ap.add_argument("--to", default="b"); ap.add_argument("--from", dest="frm", default="a")
    ap.add_argument("--peer", default="a")
    a = ap.parse_args()
    os.makedirs(a.dir, exist_ok=True)
    if a.side == "remote":
        tr = FileTransport(a.inbox or a.dir + "/inbox", a.outbox or a.dir + "/outbox")
    else:
        tr = HttpTransport(a.base, a.token, a.to, a.frm, a.peer)
    r = Reliable(tr, a.dir + "/send", a.dir + "/recv", a.dir + "/agent.log")
    r.loop()


if __name__ == "__main__":
    main()
