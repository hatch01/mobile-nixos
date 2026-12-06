#!/usr/bin/env python3
"""
s5123_cpd.py - Samsung SIPC5 <-> WWAN AT bridge + RFS0 handler + 4G/5G rmnet0 data for S5123 (c1s).
"""
import os
import select
import signal
import struct
import subprocess
import sys
import time

IPC_TYPE_EXEC = 0x01
IPC_TYPE_GET = 0x02
IPC_TYPE_SET = 0x03

PLMN_INFO = {
    "20801": ("Orange F", "orange"),
    "20802": ("Orange F", "orange"),
    "20810": ("SFR", "sl2sfr"),
    "20815": ("Free", "free"),
    "20820": ("Bouygues Telecom", "mmsbouygtel"),
}


class S5123Cpd:
    def __init__(self):
        self.running = True
        self.seq = 1
        self.at_buf = b""
        self.ipc_buf = b""
        self.rfs_rem = 0
        self.rfs_pending = None

        self.manufacturer = "Samsung"
        self.model = "Exynos Modem 5123 (c1s)"
        self.sw_ver = "S5123-7.2"
        self.imei = "000000000000000"
        self.imsi = "208150000000000"
        self.pin_state = "READY"
        self.plmn = "20815"
        self.reg_stat = 0  # 0=not reg, 1=home, 2=searching, 5=roaming
        self.act = 7       # 7=E-UTRAN (LTE)
        self.lac = "0000"
        self.ci = "00000000"
        self.rssi_csq = 20
        self.cfun = 1
        self.cmgf = 0
        self.cscs = "UTF-8"
        self.creg_mode = 0
        self.cereg_mode = 0
        self.cgreg_mode = 0
        self.pdp_ctx = {1: ("IP", "free")}
        self.pdp_active = {}  # cid -> {ip, dns1, dns2}
        self.pdp_requested = False
        self.active_call = None  # dict: {dir, state, num}
        self.call_audio = False  # ABOX calliope call route active
        self.last_radio_rx = time.time()  # any RSSI/NET traffic from the radio
        self.last_reg_ok = time.time()  # last HOME/ROAMING registration
        self.watchdog_stage = 0
        self.watchdog_ts = 0.0
        self.cops_fmt = 0        # 0=long alpha, 2=numeric
        self.sms_store = {}      # idx -> (tpdu_len, pdu_hex, status) status: 0=unread, 1=read
        self.sms_next_idx = 1
        self.cmgs_pending = False
        self.sms_mr = 1
        # Diagnostic: remember every (main,sub) SIPC group we could not map so
        # a message delivered through an unexpected group is still visible in
        # the journal (logged once per boot per group to avoid handshake spam).
        self.seen_groups = set()

        self.fd_ipc = os.open("/dev/umts_ipc0", os.O_RDWR | os.O_NONBLOCK)
        self.fd_rfs = os.open("/dev/umts_rfs0", os.O_RDWR | os.O_NONBLOCK)
        self.log("Opened /dev/umts_ipc0 and /dev/umts_rfs0")

        time.sleep(0.3)
        self.query_initial()

        t0 = time.time()
        while time.time() - t0 < 1.2:
            self.poll_once(0.15, include_at=False)

        self.fd_at = os.open("/dev/umts_atbridge", os.O_RDWR | os.O_NONBLOCK)
        self.log(
            f"Opened /dev/umts_atbridge -> /dev/wwan0at0 + rmnet0 ready! "
            f"(SW={self.sw_ver} IMSI={self.imsi} PIN={self.pin_state} PLMN={self.plmn} REG={self.reg_stat})"
        )

        # If already registered on home network, auto-activate 4G/5G PDP context!
        if self.pin_state == "READY" and self.reg_stat in (1, 5) and not self.pdp_requested:
            self.auto_activate_pdp()

    def query_initial(self):
        self.send_ipc(0x0A, 0x01, IPC_TYPE_GET, b"\xff")     # MISC_ME_VERSION
        self.send_ipc(0x0A, 0x02, IPC_TYPE_GET, b"")         # MISC_ME_IMSI
        self.send_ipc(0x05, 0x01, IPC_TYPE_GET, b"")         # SEC_PIN_STATUS
        self.send_ipc(0x08, 0x03, IPC_TYPE_GET, b"\xff\x03") # NET_REGIST

    def log(self, msg):
        ts = time.strftime("%H:%M:%S")
        print(f"[{ts}] {msg}", flush=True)

    def send_ipc(self, main_c, sub_c, typ, payload=b""):
        mseq = self.seq & 0xFF
        self.seq = (self.seq + 1) & 0xFF
        if self.seq == 0:
            self.seq = 1
        total = 7 + len(payload)
        pkt = struct.pack("<HBBBBB", total, mseq, 0xFF, main_c, sub_c, typ) + payload
        try:
            os.write(self.fd_ipc, pkt)
        except OSError as e:
            self.log(f"IPC write err: {e}")
        return mseq

    def send_at(self, text):
        if isinstance(text, str):
            text = text.encode("ascii", "ignore")
        try:
            os.write(self.fd_at, text)
        except OSError as e:
            self.log(f"AT write err: {e}")

    def handle_rfs_read(self):
        try:
            d = os.read(self.fd_rfs, 4096)
        except OSError:
            return
        if not d:
            return
        if self.rfs_rem > 0:
            self.rfs_rem = max(0, self.rfs_rem - len(d))
            if self.rfs_rem == 0 and self.rfs_pending:
                cmd, rid, off, dlen = self.rfs_pending
                self.rfs_pending = None
                os.write(self.fd_rfs, struct.pack("<IBBBIH", 13, cmd, rid, 1, off, dlen & 0xFFFF))
                self.log(f"RFS0 ACKed cmd=0x{cmd:02x} off=0x{off:x} len={dlen}")
            return
        if len(d) < 6:
            return
        rlen, cmd, rid = struct.unpack_from("<IBB", d, 0)
        if cmd == 0x11:
            # RFS_OPEN_FILE -> return ENOENT (-1, 2)
            os.write(self.fd_rfs, struct.pack("<IBBii", 14, 0x11, rid, -1, 2))
            self.log(f"RFS0 OpenFile id={rid} -> ENOENT")
        elif cmd in (0x02, 0x04) and len(d) >= 14:
            off, dlen = struct.unpack_from("<II", d, 6)
            if rlen > len(d):
                self.rfs_rem = rlen - len(d)
                self.rfs_pending = (cmd, rid, off, dlen)
            else:
                os.write(self.fd_rfs, struct.pack("<IBBBIH", 13, cmd, rid, 1, off, dlen & 0xFFFF))
                self.log(f"RFS0 ACKed cmd=0x{cmd:02x} off=0x{off:x} len={dlen}")

    def configure_rmnet(self, cid, ip, dns1, dns2):
        self.log(f"Configuring rmnet0: IP={ip} DNS1={dns1} DNS2={dns2}")
        ip_bin = "/run/current-system/sw/bin/ip" if os.path.exists("/run/current-system/sw/bin/ip") else "ip"
        try:
            subprocess.run([ip_bin, "addr", "flush", "dev", "rmnet0"], check=False)
            subprocess.run([ip_bin, "link", "set", "rmnet0", "up"], check=False)
            subprocess.run([ip_bin, "addr", "add", f"{ip}/32", "dev", "rmnet0"], check=False)
            # Fallback only: wifi's default (NM, metric 600) must win while
            # it is up - a metric of 200 here made the whole phone's traffic
            # stall on a dead-but-present rmnet0 every time the modem
            # degraded or cold-booted (seen again 06-12 11:01, "internet KO
            # avec wifi + 4G"). This is the TODO #5 "4G as fallback" shape.
            subprocess.run([ip_bin, "route", "replace", "default", "dev", "rmnet0", "metric", "2000"], check=False)
            # Add DNS servers if resolv.conf is writable and doesn't already have them
            dns_lines = []
            if dns1 and dns1 != "0.0.0.0":
                dns_lines.append(f"nameserver {dns1}\n")
            if dns2 and dns2 != "0.0.0.0":
                dns_lines.append(f"nameserver {dns2}\n")
            if dns_lines:
                try:
                    cur = open("/etc/resolv.conf").read() if os.path.exists("/etc/resolv.conf") else ""
                    if dns1 not in cur:
                        with open("/etc/resolv.conf", "a") as rf:
                            rf.write("".join(dns_lines))
                except OSError:
                    pass
        except Exception as e:
            self.log(f"rmnet0 config err: {e}")

    def auto_activate_pdp(self):
        apn = PLMN_INFO.get(self.plmn, (self.plmn, "free"))[1]
        self.pdp_ctx[1] = ("IP", apn)
        self.pdp_requested = True
        self.activate_pdp(1, apn=apn, ptype=2)

    def activate_pdp(self, cid=1, apn=None, ptype=2):
        if apn is None:
            apn = self.pdp_ctx.get(cid, ("IP", "free"))[1]
        self.log(f"Activating 4G/5G PDP cid={cid} apn={apn!r} ptype={ptype}")
        payload_def = struct.pack("<BBB", 1, cid, ptype) + apn.encode("ascii").ljust(139, b"\x00")
        self.send_ipc(0x0D, 0x01, IPC_TYPE_SET, payload_def)
        time.sleep(0.15)
        payload_set = struct.pack("<BB", 1, cid) + b"\x00" * 239
        self.send_ipc(0x0D, 0x04, IPC_TYPE_SET, payload_set)

    def handle_ipc_read(self):
        try:
            data = os.read(self.fd_ipc, 4096)
        except OSError:
            return
        if not data:
            return
        self.ipc_buf += data
        # A single read() can contain several SIPC5 messages, and it can also
        # stop in the middle of one.  Frame strictly on the 16-bit length
        # prefix instead of assuming "one read == one message".
        while len(self.ipc_buf) >= 7:
            plen, mseq, aseq, main_c, sub_c, typ = struct.unpack_from(
                "<HBBBBB", self.ipc_buf, 0
            )
            if plen < 7:
                self.log(f"IPC bad length {plen}, dropping buffer: {self.ipc_buf[:32].hex()}")
                self.ipc_buf = b""
                return
            if len(self.ipc_buf) < plen:
                if len(self.ipc_buf) > (1 << 20):
                    self.log("IPC buffer overflow, resetting")
                    self.ipc_buf = b""
                return
            pkt = self.ipc_buf[:plen]
            self.ipc_buf = self.ipc_buf[plen:]
            self.dispatch_ipc(pkt, main_c, sub_c, typ)

    def dispatch_ipc(self, data, main_c, sub_c, typ):
        p = data[7:]

        # radio-liveness for the watchdog: RSSI and NET traffic flow while
        # the radio sees a network, and stop in the degraded state
        if main_c in (0x07, 0x08):
            self.last_radio_rx = time.time()

        if main_c == 0x80 and sub_c == 0x01 and len(p) >= 5:
            rm, rs, rt, err = struct.unpack_from("<BBBH", p, 0)
            if rm in (0x05, 0x0D):
                self.log(f"IPC GEN_PHONE_RES 0x{rm:02x}/0x{rs:02x}: err=0x{err:04x}")

        elif main_c == 0x0A and sub_c == 0x01 and len(p) >= 33:
            sw = p[1:33].split(b"\x00")[0].decode("ascii", "ignore").strip()
            if sw:
                self.sw_ver = sw
                self.log(f"IPC MISC_ME_VERSION: {self.sw_ver}")
        elif main_c == 0x0A and sub_c == 0x02 and len(p) >= 2:
            digits = "".join(chr(b) for b in p if 48 <= b <= 57)
            if len(digits) >= 14 and not all(c == "0" for c in digits):
                self.imsi = digits[:15]
                self.log(f"IPC MISC_ME_IMSI: {self.imsi}")

        elif main_c == 0x05 and sub_c == 0x01 and len(p) >= 1:
            st = p[0]
            sub_st = p[1] if len(p) > 1 else 0
            self.log(f"IPC SEC_PIN_STATUS: st=0x{st:02x} sub=0x{sub_st:02x}")
            if st == 0x03 and sub_st == 0x01:
                self.pin_state = "SIM PIN"
                self.enter_sim_pin()
            elif st in (0x00, 0x02, 0x82, 0x8C, 0x91) or (st == 0x03 and sub_st == 0x00):
                self.pin_state = "READY"
                self.send_ipc(0x0A, 0x02, IPC_TYPE_GET, b"")
                self.send_ipc(0x08, 0x03, IPC_TYPE_GET, b"\xff\x03")
            elif st == 0x04:
                self.pin_state = "SIM PUK"

        elif main_c == 0x08 and sub_c in (0x02, 0x03, 0x05, 0x3B):
            txt = "".join(chr(b) if 48 <= b <= 57 else " " for b in p)
            for tok in txt.split():
                if len(tok) in (5, 6) and tok[:3] != "000":
                    self.plmn = tok
                    break
            if sub_c == 0x03 and len(p) >= 3:
                # S5123 NET_REGIST: p[1]=reg_state (0x02=HOME, 0x05=ROAMING, 0x01=SEARCHING) or p[2]
                if p[1] == 0x02 or p[2] == 0x02:
                    self.reg_stat = 1
                elif p[1] == 0x05 or p[2] == 0x05:
                    self.reg_stat = 5
                elif p[1] == 0x01:
                    self.reg_stat = 2
                else:
                    self.reg_stat = 0
                self.log(f"IPC NET_REGIST: plmn={self.plmn} reg_stat={self.reg_stat} raw={p[:12].hex()}")
                if self.pin_state == "READY" and self.reg_stat in (1, 5) and not self.pdp_requested and hasattr(self, "fd_at"):
                    self.auto_activate_pdp()

        elif main_c == 0x0D:
            self.log(f"IPC GPRS 0x0d/0x{sub_c:02x} t={typ} l={len(p)} {p[:36].hex()}")
            # S5123 IP_CONFIGURATION is sub=0x09 (313 bytes): p[0]=cid, p[3:7]=ipv4, p[7:11]=dns1, p[11:15]=dns2
            if sub_c == 0x09 and len(p) >= 15:
                cid = p[0]
                ip = ".".join(str(b) for b in p[3:7])
                dns1 = ".".join(str(b) for b in p[7:11])
                dns2 = ".".join(str(b) for b in p[11:15])
                if ip != "0.0.0.0":
                    self.pdp_active[cid] = {"ip": ip, "dns1": dns1, "dns2": dns2}
                    self.log(f"*** 4G/5G IP RECEIVED cid={cid}: IP={ip} DNS1={dns1} DNS2={dns2} ***")
                    self.configure_rmnet(cid, ip, dns1, dns2)

        elif main_c == 0x07 and sub_c in (0x01, 0x06) and len(p) >= 2:
            if sub_c == 0x06 and 1 <= p[0] <= 113:
                self.rssi_csq = max(0, min(31, (113 - p[0]) // 2))
            elif sub_c == 0x01 and p[1] <= 5:
                self.rssi_csq = min(31, p[1] * 6 + 1)

        # CALL group (0x02) - Incoming / status notifications
        elif main_c == 0x02:
            self.log(f"IPC CALL 0x02/0x{sub_c:02x} t={typ} l={len(p)} {p[:24].hex()}")
            if sub_c == 0x02:  # CALL_INCOMING
                self.active_call = {"dir": 1, "state": 4, "num": ""}
                self.send_at("\r\nRING\r\n")
                # The caller's number may ride in this payload or in a
                # CALL_LINE_ID that follows: try both, defensively.
                self.maybe_clip(p)
            elif sub_c == 0x0A:  # CALL_LINE_ID
                self.maybe_clip(p)
            elif sub_c == 0x05:  # CALL_STATUS
                # ipc_call_status_data: u8 unknown, u8 type, u8 id,
                #   u8 status, u8 reason, u8 end_cause
                #   status: 1=DIALING, 3=CONNECTED, 4=RELEASED, 5=CONNECTING
                if len(p) >= 4 and p[3] == 4:  # RELEASED
                    self.active_call = None
                    self.send_at("\r\nNO CARRIER\r\n")
                    self.callaudio_stop()
                elif len(p) >= 4 and p[3] == 3:  # CONNECTED
                    if self.active_call:
                        self.active_call["state"] = 0
                        self.callaudio_start()
                elif len(p) >= 4 and p[3] in (1, 5):  # DIALING / CONNECTING
                    if self.active_call and self.active_call.get("dir") == 0:
                        # Outgoing call progressed: the modem's voice PCM is
                        # on, route the call's audio inside ABOX.
                        self.callaudio_start()

        # SMS group (0x04)
        elif main_c == 0x04:
            self.handle_sms_packet(sub_c, typ, p)

        else:
            key = (main_c, sub_c)
            if key not in self.seen_groups:
                self.seen_groups.add(key)
                self.log(
                    f"IPC unhandled group 0x{main_c:02x}/0x{sub_c:02x} "
                    f"t={typ} l={len(p)} raw={p[:64].hex().upper()}"
                )

    # ---- SIM PIN (auto-unlock at modem boot) --------------------------
    PIN_FILE = "/var/lib/s5123/sim-pin"

    def enter_sim_pin(self):
        """Send the PIN1 to the modem when it reports SIM PIN required.
        The PIN is read from a root-only file; without it the user unlocks
        on the screen as before."""
        try:
            pin = open(self.PIN_FILE, "rb").read().strip()[:8]
        except OSError:
            self.log("SIM PIN required; no PIN file, unlock on the screen")
            return
        if not pin or not pin.isdigit() or not 4 <= len(pin) <= 8:
            self.log(f"SIM PIN file ignored ({len(pin)} bytes)")
            return
        # SIPC5 IPC_SEC_PIN_STATUS SET, ipc_sec_pin_status_request_data:
        #   u8 type (0x03 = PIN1), u8 pin1_len, u8 pin2_len,
        #   pin1[8], pin2[8]
        payload = struct.pack("<BBB", 0x03, len(pin), 0) + pin.ljust(8, b"\x00") + b"\x00" * 8
        self.send_ipc(0x05, 0x01, IPC_TYPE_SET, payload)
        self.log(f"SIM PIN entered from {self.PIN_FILE}")

    # ---- Radio watchdog ----------------------------------------------
    def watchdog(self):
        """Only a HOME/ROAMING registration counts as radio liveness: RSSI
        and NET traffic keep arriving while the modem sits unregistered (the
        post-call state, seen again 05-12 21:5x: searching, detached, but
        noisy), so chatter alone must not hold the watchdog back. Once
        unregistered for 150 s: re-register once, then cold-boot the modem
        (the unit's ExecStartPre re-runs s5123-boot) and let the auto-PIN
        take it from there."""
        now = time.time()
        if self.reg_stat in (1, 5):
            self.last_reg_ok = now
            self.watchdog_stage = 0
            return
        if now - self.last_reg_ok < 150:
            return
        if self.watchdog_stage == 0:
            self.log("Watchdog: unregistered for 150 s (chatter is not liveness); re-registering (COPS auto)")
            self.send_ipc(0x08, 0x02, IPC_TYPE_SET, struct.pack("<B6sB", 2, b"\x00" * 6, 0))
            self.watchdog_stage = 1
            self.watchdog_ts = now
        elif self.watchdog_stage == 1 and now - self.watchdog_ts > 120:
            if self.pin_state == "SIM PUK":
                self.log("Watchdog: PUK required, not restarting the modem")
                self.watchdog_stage = 2
                return
            self.log("Watchdog: radio still unregistered; cold-booting the modem")
            open("/run/s5123-force-boot", "w").close()
            subprocess.Popen(
                ["/run/current-system/sw/bin/systemctl", "restart", "c1s-s5123-modem"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
            self.watchdog_stage = 2

    # ---- Call audio (ABOX calliope firmware) --------------------------
    def callaudio_start(self):
        """Bring the ABOX call route up FIRST - firmware booted, modem
        doorbell registered, call routed - and only then switch the
        modem's voice PCM on (IPC SND 0x09/0x09 EXEC 01). The old order
        (SND first, firmware 2-4 s later) left the modem streaming into
        the voice area with no consumer, and the VSS handshake engaged
        only when it won that race: 06-12 11:18 the uplink died mid-call,
        11:25 the downlink was mute from the start. Synchronous so the
        voice PCM is really sequenced after the route (the boot takes
        a few seconds; the call state machine tolerates the wait)."""
        if self.call_audio:
            return
        self.call_audio = True
        self.log("Call audio: bringing up the ABOX call route")
        exe = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "exynos-callaudio")
        try:
            subprocess.run([exe, "start"], timeout=25,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            self.log("Call audio: route bring-up did not complete in 25 s")
        self.log("Call audio: SND 09:09 -> modem voice PCM on")
        self.send_ipc(0x09, 0x09, IPC_TYPE_EXEC, b"\x01")

    def callaudio_stop(self):
        if not self.call_audio:
            return
        self.call_audio = False
        # The voice PCM off: leaving it on with no call held the modem in a
        # state that lost the network (reg 0x07, no RSSI) after 17:47.
        self.log("Call audio: SND 09:09 -> modem voice PCM off")
        self.send_ipc(0x09, 0x09, IPC_TYPE_EXEC, b"\x00")
        # Synchronous: a rejected dial fires start and stop within the same
        # second, and the call must really be gone (route down, or the
        # racing start cancelled by its generation marker) once this
        # returns. Waiting out exynos-callaudio's flock is bounded by the
        # start script's own runtime.
        exe = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "exynos-callaudio")
        try:
            subprocess.run([exe, "stop"], timeout=25,
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            self.log("Call audio: stop did not complete in 25 s")

    def _run_callaudio(self, action):
        exe = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "exynos-callaudio")
        try:
            subprocess.Popen([exe, action], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except Exception as e:
            self.log(f"Call audio: exynos-callaudio {action} failed: {e}")

    def maybe_clip(self, p):
        """Best-effort caller ID: hunt an ASCII run of >= 8 digits in a CALL
        payload and report it as +CLIP (the exact LINE_ID layout is still
        unknown; the first real incoming call's raw log will settle it)."""
        try:
            txt = bytes(p).decode("ascii", "ignore")
        except Exception:
            return
        import re as _re
        m = _re.search(r"\d{8,15}", txt)
        if not m:
            return
        num = m.group(0)
        if len(num) < 9:  # skip the 5-digit PLMN fragments
            return
        self.log(f"CLIP: caller number candidate {num}")
        if self.active_call and self.active_call.get("dir") == 1:
            self.active_call["num"] = num
        self.send_at(f'\r\n+CLIP: "{num}",129\r\n')

    # ---- SMS PDU handling --------------------------------------------
    @staticmethod
    def _decode_alnum(data, nchars):
        """Decode a packed 7-bit alphanumeric TP-OA."""
        out = []
        bits = 0
        nbits = 0
        for byte in data:
            bits |= byte << nbits
            nbits += 8
            while nbits >= 7 and len(out) < nchars:
                out.append(bits & 0x7F)
                bits >>= 7
                nbits -= 7
        return "".join(chr(c) if 32 <= c < 127 else "." for c in out)

    def _decode_pdu(self, pdu):
        """Inspect an SMSC+TPDU block.

        Returns (tpdu_len, mti, sender) or None.  This is only used for
        logging: the PDU itself is forwarded to ModemManager byte-for-byte,
        so a wrong guess about DCS/UDH/UCS2 can never truncate a message.

        TP-OA address length is in semi-octets, so the value occupies
        ceil(length/2) bytes for both numeric and alphanumeric senders.
        Alphanumeric senders are then 7-bit packed ("Boursorama" = 9 bytes).
        """
        n = len(pdu)
        if n < 2:
            return None
        smsc_len = pdu[0]
        t = 1 + smsc_len
        if t + 1 > n:
            return None
        first = pdu[t]
        mti = first & 0x03
        if mti != 0:  # only SMS-DELIVER carries an originating address
            return (max(0, n - t), mti, "")
        if t + 2 > n:
            return None
        oa_len = pdu[t + 1]
        toa = pdu[t + 2]
        ton = (toa >> 4) & 0x07
        oa_bytes = (oa_len + 1) // 2
        if t + 3 + oa_bytes > n:
            return None
        if ton == 5:
            nchars = (oa_bytes * 8) // 7
            sender = self._decode_alnum(
                pdu[t + 3:t + 3 + oa_bytes], nchars
            ).rstrip("@\x00 ")
        else:
            raw = pdu[t + 3:t + 3 + oa_bytes]
            sender = "".join(f"{b & 0x0F}{b >> 4}" for b in raw)[:oa_len]
        return (max(0, n - t), mti, sender)

    def _ack_sms(self, p):
        """Send the RP-ACK back to the modem for an incoming SMS.

        Samsung RIL builds the 0x04/0x06 EXEC payload as::

            u8  type      # 2 = GSM/3GPP, 1 = CDMA
            u16 status    # 0 = success
            u8  msg_ref   # copied from the incoming notification (payload[4])
            u8  pad

        The previous code sent ``type=1`` and put the (GSM) type in the
        msg_ref slot.  The modem therefore never accepted the ack as a GSM
        RP-ACK, so the SMSC kept retrying the same SMS every ~60-90 s and
        newer messages stayed queued behind it.
        """
        mtype = p[0] if p else 0x02
        msgref = p[4] if len(p) > 4 else 0
        self.log(f"SMS ACK -> 0x04/0x06 type={mtype} status=0 msgref={msgref}")
        self.send_ipc(0x04, 0x06, IPC_TYPE_EXEC, struct.pack("<BHBB", mtype, 0, msgref, 0))

    def handle_sms_packet(self, sub_c, typ, p):
        nt = p[7] if len(p) > 7 else -1
        self.log(
            f"IPC SMS 0x04/0x{sub_c:02x} t={typ} l={len(p)} nt={nt} "
            f"raw={p.hex().upper()}"
        )
        # Outgoing-SMS status response (modem -> host, 0x04/0x01). The RIL
        # parses this as SendStatus (IpcRxSendMsg). We only log it so we can
        # see whether the network actually accepted the SMS; delivery to MM is
        # already acked in handle_cmgs_pdu.
        if sub_c == 0x01 and len(p) >= 2:
            # Observed layout (best-effort, log everything): [type, sca?, mr?, err?, ...]
            self.log(
                "SMS SEND STATUS <- 0x04/0x01 "
                f"type={p[0]} mr={p[3] if len(p)>3 else -1} "
                f"err={p[4] if len(p)>4 else -1} raw={p.hex().upper()}"
            )
            # Do not try to decode as an incoming DELIVER PDU.
            return
        if sub_c not in (0x01, 0x02) or len(p) < 8:
            return

        tpid = p[0]
        # Observed on c1s: p[0]=tpid, p[5]=PDU length, p[6:]=SMSC+TPDU.
        if sub_c == 0x02:
            pdu_off = 6
            pdu_len = p[5]
        else:
            pdu_off = 5
            pdu_len = len(p) - pdu_off

        if pdu_len and pdu_off + pdu_len <= len(p):
            raw_pdu = p[pdu_off:pdu_off + pdu_len]
        else:
            raw_pdu = p[pdu_off:]

        info = self._decode_pdu(raw_pdu)
        if info is None and sub_c == 0x02 and len(p) > 6:
            # p[5] was not a usable length; try the whole remaining payload.
            raw_pdu = p[6:]
            info = self._decode_pdu(raw_pdu)
        if info is None:
            self.log(f"*** SMS 0x04/0x{sub_c:02x} unparseable PDU, not delivering: {raw_pdu.hex().upper()} ***")
            self._ack_sms(p)
            return

        tpdu_len, mti, sender = info
        self.log(
            f"SMS parsed tpid={tpid} mti={mti} sender={sender!r} "
            f"len_field={p[5] if len(p) > 5 else -1} pdu={len(raw_pdu)}B tpdu={tpdu_len}B"
        )
        if mti != 0:
            # SMS-STATUS-REPORT / SMS-SUBMIT: accept it but do not expose it
            # as an incoming message (MTI 0 is SMS-DELIVER).
            self._ack_sms(p)
            return

        idx = self.sms_next_idx
        self.sms_next_idx += 1
        self.sms_store[idx] = (tpdu_len, raw_pdu.hex().upper(), 0)
        self.log(
            f"*** INCOMING SMS idx={idx} tpid={tpid} sender={sender!r} "
            f"pdu={len(raw_pdu)}B tpdu={tpdu_len}B ***"
        )
        # ModemManager sets AT+CNMI=2,1,... -> expects +CMTI: "ME",<idx>
        # then reads the PDU via AT+CMGR=<idx>.
        self.send_at(f'\r\n+CMTI: "ME",{idx}\r\n')
        # Acknowledge SMS delivery to the network (0x04/0x06 EXEC).
        self._ack_sms(p)

    def handle_at_cmd(self, line):
        cmd = line.strip()
        if not cmd:
            return
        u = cmd.upper()

        def reply(body=None, ok=True):
            out = ""
            if body:
                out += f"\r\n{body}\r\n"
            out += "\r\nOK\r\n" if ok else "\r\nERROR\r\n"
            self.send_at(out)

        if u in ("AT", "ATE0", "ATE1", "ATV1", "ATQ0", "AT&C1", "AT&D2", "ATZ", "AT+CMEE=1", "AT+CMEE=2", "AT+CMEE=0"):
            reply()
        elif u.startswith("ATE0") or u.startswith("AT&F") or u.startswith("ATX"):
            reply()
        elif u in ("AT+CGMI", "AT+GMI"):
            reply(self.manufacturer)
        elif u in ("AT+CGMM", "AT+GMM"):
            reply(self.model)
        elif u in ("AT+CGMR", "AT+GMR"):
            reply(self.sw_ver)
        elif u in ("AT+CGSN", "AT+GSN"):
            reply(self.imei)
        elif u == "AT+CIMI":
            reply(self.imsi)
        elif u == "AT+CPIN?":
            reply(f"+CPIN: {self.pin_state}")
        elif u.startswith("AT+CPIN="):
            pin = cmd.split("=", 1)[1].strip().strip('"').split(",")[0].strip('"')
            pin_b = pin.encode("ascii", "ignore")[:8]
            payload = struct.pack("<BBB", 0x03, len(pin_b), 0) + pin_b.ljust(8, b"\x00") + (b"\x00" * 8)
            self.send_ipc(0x05, 0x01, IPC_TYPE_SET, payload)
            t0 = time.time()
            while time.time() - t0 < 3.0 and self.pin_state != "READY":
                self.poll_once(0.15, include_at=False)
            if self.pin_state == "READY":
                reply()
            else:
                self.send_at("\r\n+CME ERROR: 16\r\n")
        elif u == "AT+CFUN?":
            reply(f"+CFUN: {self.cfun}")
        elif u.startswith("AT+CFUN="):
            try:
                self.cfun = int(u.split("=")[1].split(",")[0])
            except Exception:
                pass
            reply()
        elif u == "AT+CFUN=?":
            reply("+CFUN: (0,1,4),(0,1)")
        elif u == "AT+CREG?":
            reply(f'+CREG: {self.creg_mode},{self.reg_stat},"{self.lac}","{self.ci}",{self.act}')
        elif u.startswith("AT+CREG="):
            val = u.split("=")[1]
            if val == "?":
                reply("+CREG: (0-2)")
            else:
                try:
                    self.creg_mode = int(val)
                except Exception:
                    pass
                reply()
        elif u == "AT+CGREG?":
            reply(f'+CGREG: {self.cgreg_mode},{self.reg_stat},"{self.lac}","{self.ci}",{self.act}')
        elif u.startswith("AT+CGREG="):
            val = u.split("=")[1]
            if val == "?":
                reply("+CGREG: (0-2)")
            else:
                try:
                    self.cgreg_mode = int(val)
                except Exception:
                    pass
                reply()
        elif u == "AT+CEREG?":
            reply(f'+CEREG: {self.cereg_mode},{self.reg_stat},"{self.lac}","{self.ci}",{self.act}')
        elif u.startswith("AT+CEREG="):
            val = u.split("=")[1]
            if val == "?":
                reply("+CEREG: (0-2)")
            else:
                try:
                    self.cereg_mode = int(val)
                except Exception:
                    pass
                reply()
        elif u == "AT+COPS?":
            op_name = PLMN_INFO.get(self.plmn, (self.plmn, "free"))[0]
            if self.cops_fmt == 2:
                reply(f'+COPS: 0,2,"{self.plmn}",{self.act}')
            else:
                reply(f'+COPS: 0,0,"{op_name}",{self.act}')
        elif u.startswith("AT+COPS="):
            if u == "AT+COPS=?":
                op_name = PLMN_INFO.get(self.plmn, (self.plmn, "free"))[0]
                reply(f'+COPS: (2,"{op_name}","{op_name}","{self.plmn}",{self.act})')
            else:
                parts = u.split("=", 1)[1].split(",")
                if len(parts) >= 2 and parts[0] == "3":
                    try:
                        self.cops_fmt = int(parts[1])
                    except Exception:
                        pass
                elif parts and parts[0] in ("0", "1"):
                    # SIPC5 IPC_NET_PLMN_SEL (0x08/0x02 SET),
                    # ipc_net_plmn_sel_request_data:
                    #   u8 mode_sel (2=auto, 3=manual), plmn[6], u8 act
                    if parts[0] == "1" and len(parts) >= 3:
                        oper = parts[2].strip().strip('"')
                        mode, plmn_b = 3, oper.encode()[:6].ljust(6, b"\x00")
                        act = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0x02
                        self.log(f"COPS: manual PLMN select {oper!r} act={act}")
                    else:
                        mode, plmn_b, act = 2, b"\x00" * 6, 0
                        self.log("COPS: automatic PLMN select (re-register)")
                    payload = struct.pack("<B6sB", mode, plmn_b, act)
                    self.send_ipc(0x08, 0x02, IPC_TYPE_SET, payload)
                    if parts[0] == "0":
                        self.reg_stat = 2  # searching until the modem reports
                reply()
        elif u == "AT+CSQ":
            reply(f"+CSQ: {self.rssi_csq},99")
        elif u == "AT+CESQ":
            reply("+CESQ: 99,99,255,255,15,50")
        elif u == "AT+CSCS?":
            reply(f'+CSCS: "{self.cscs}"')
        elif u == "AT+CSCS=?":
            reply('+CSCS: ("IRA","GSM","UCS2","UTF-8")')
        elif u.startswith("AT+CSCS="):
            self.cscs = cmd.split("=", 1)[1].strip().strip('"')
            reply()
        elif u == "AT+CMGF?":
            reply(f"+CMGF: {self.cmgf}")
        elif u == "AT+CMGF=?":
            reply("+CMGF: (0,1)")
        elif u.startswith("AT+CMGF="):
            try:
                self.cmgf = int(u.split("=")[1])
            except Exception:
                pass
            reply()
        elif u == "AT+CPMS?":
            used = len(self.sms_store)
            reply(f'+CPMS: "ME",{used},50,"ME",{used},50,"ME",{used},50')
        elif u == "AT+CPMS=?":
            reply('+CPMS: ("ME","SM"),("ME","SM"),("ME","SM")')
        elif u.startswith("AT+CPMS="):
            used = len(self.sms_store)
            reply(f"+CPMS: {used},50,{used},50,{used},50")
        elif u.startswith("AT+CNMI"):
            if u.endswith("=?"):
                reply("+CNMI: (0-2),(0-3),(0,2),(0-2),(0,1)")
            elif u.endswith("?"):
                reply("+CNMI: 2,1,0,0,0")
            else:
                reply()
        elif u.startswith("AT+CMGL"):
            if u.endswith("=?"):
                reply("+CMGL: (0-4)")
                return
            # AT+CMGL / AT+CMGL="ALL" / AT+CMGL=4 -> every message.
            # AT+CMGL=0 -> unread, AT+CMGL=1 -> read.
            want = None
            if "=" in u:
                arg = u.split("=", 1)[1].strip().strip('"')
                if arg in ("0", "REC UNREAD"):
                    want = 0
                elif arg in ("1", "REC READ"):
                    want = 1
            lines = []
            for idx, (tlen, phex, stat) in sorted(self.sms_store.items()):
                if want is not None and stat != want:
                    continue
                lines.append(f"+CMGL: {idx},{stat},,{tlen}\r\n{phex}")
            reply("\r\n".join(lines) if lines else None)
        elif u.startswith("AT+CMGR="):
            try:
                idx = int(u.split("=", 1)[1].strip())
            except Exception:
                idx = -1
            if idx in self.sms_store:
                tlen, phex, stat = self.sms_store[idx]
                self.sms_store[idx] = (tlen, phex, 1)
                self.log(f"AT+CMGR {idx} -> hit ({tlen}B)")
                reply(f"+CMGR: {stat},,{tlen}\r\n{phex}")
            else:
                self.log(f"AT+CMGR {idx} -> miss")
                reply(ok=False)
        elif u.startswith("AT+CMGD="):
            try:
                parts = u.split("=", 1)[1].split(",")
                idx = int(parts[0].strip())
                flag = int(parts[1].strip()) if len(parts) > 1 and parts[1].strip() else 0
            except Exception:
                idx, flag = -1, 0
            if flag == 4:
                self.sms_store.clear()          # delete all messages
            elif flag == 1:
                self.sms_store = {i: v for i, v in self.sms_store.items() if v[2] != 1}
            else:
                self.sms_store.pop(idx, None)
            reply()
        elif u.startswith("AT+CMGS="):
            self.cmgs_pending = True
            self.send_at("\r\n> ")
        elif u == "AT+CSCA?":
            reply('+CSCA: "+33695000660",145')
        elif u == "AT+CGDCONT?":
            lines = [f'+CGDCONT: {cid},"{pt}","{apn}","",0,0' for cid, (pt, apn) in self.pdp_ctx.items()]
            reply("\r\n".join(lines))
        elif u == "AT+CGDCONT=?":
            reply('+CGDCONT: (1-8),"IP",,,(0-3),(0-4)\r\n+CGDCONT: (1-8),"IPV6",,,(0-3),(0-4)\r\n+CGDCONT: (1-8),"IPV4V6",,,(0-3),(0-4)')
        elif u.startswith("AT+CGDCONT="):
            parts = cmd.split("=", 1)[1].split(",")
            try:
                cid = int(parts[0])
                pt = parts[1].strip('"') if len(parts) > 1 else "IP"
                apn = parts[2].strip('"') if len(parts) > 2 else "free"
                self.pdp_ctx[cid] = (pt, apn)
            except Exception:
                pass
            reply()
        elif u == "AT+CGACT?":
            st = 1 if 1 in self.pdp_active else 0
            reply(f"+CGACT: 1,{st}")
        elif u == "AT+CGACT=?":
            reply("+CGACT: (0,1)")
        elif u.startswith("AT+CGACT="):
            parts = u.split("=", 1)[1].split(",")
            state = int(parts[0]) if parts else 1
            cid = int(parts[1]) if len(parts) > 1 else 1
            if state == 1:
                if cid not in self.pdp_active:
                    self.activate_pdp(cid)
                    t0 = time.time()
                    while time.time() - t0 < 4.0 and cid not in self.pdp_active:
                        self.poll_once(0.15, include_at=False)
            reply()
        elif u.startswith("AT+CGPADDR"):
            if 1 in self.pdp_active:
                reply(f'+CGPADDR: 1,"{self.pdp_active[1]["ip"]}"')
            else:
                reply('+CGPADDR: 1,"0.0.0.0"')
        elif u.startswith("AT+CGCONTRDP"):
            if 1 in self.pdp_active:
                c = self.pdp_active[1]
                apn = self.pdp_ctx.get(1, ("IP", "free"))[1]
                reply(f'+CGCONTRDP: 1,5,"{apn}","{c["ip"]}.255.255.255.255","{c["ip"]}","{c["dns1"]}","{c["dns2"]}"')
            else:
                reply()
        elif u.startswith("ATD*99"):
            # Legacy PPP/data dial fallback
            if 1 not in self.pdp_active:
                self.activate_pdp(1)
            self.send_at("\r\nCONNECT\r\n")
        elif u == "AT+CGATT?":
            reply("+CGATT: 1" if self.reg_stat in (1, 5) else "+CGATT: 0")
        elif u.startswith("AT+CGATT="):
            reply()
        elif u == "AT+GCAP":
            reply("+GCAP: +CGSM,+FCLASS")
        elif u == "AT+FCLASS=?":
            reply("(0,1,8)")
        elif u == "AT+FCLASS?":
            reply("0")
        elif u.startswith("AT+FCLASS="):
            reply()
        elif u == "AT+CVHU=?":
            reply("+CVHU: (0-2)")
        elif u.startswith("AT+CVHU="):
            reply()
        elif u == "AT+VTS=?":
            reply("+VTS: (0-9,#,*,A-D),(1-255)")
        elif u.startswith("AT+VTS="):
            # SIPC5 IPC_CALL_BURST_DTMF (0x02/0x07 EXEC): u8 count,
            # then per tone { u8 status (1=start), u8 tone } entries
            digit = cmd[7:8]
            if digit and digit.upper() in "0123456789ABCD*#":
                payload = struct.pack("<BBB", 1, 1, ord(digit.upper()))
                self.send_ipc(0x02, 0x07, IPC_TYPE_EXEC, payload)
            reply()
        elif u == "AT+CMUT=?":
            reply("+CMUT: (0,1)")
        elif u.startswith("AT+CMUT"):
            reply("+CMUT: 0" if u.endswith("?") else None)
        elif u.startswith("AT+CCWA"):
            reply("+CCWA: (0,1)" if u.endswith("=?") else None)
        elif u == "AT+CHUP" or u == "ATH" or u == "ATH0":
            # SIPC5 IPC_CALL_RELEASE (0x02/0x03 EXEC), empty payload
            self.send_ipc(0x02, 0x03, IPC_TYPE_EXEC, b"")
            self.active_call = None
            self.callaudio_stop()
            reply()
        elif u == "ATA":
            # SIPC5 IPC_CALL_ANSWER (0x02/0x04 EXEC), empty payload
            self.send_ipc(0x02, 0x04, IPC_TYPE_EXEC, b"")
            if self.active_call:
                self.active_call["state"] = 0
            self.callaudio_start()
            reply()
        elif u.startswith("ATD") and u.endswith(";"):
            num = cmd[3:-1].strip()
            self.log(f"Voice dial: {num}")
            # SIPC5 IPC_CALL_OUTGOING (0x02/0x01 EXEC), ipc_call_outgoing_data:
            #   u8 unknown, u8 type (1=voice), u8 identity (0=default),
            #   u8 number_length, u8 prefix (0x11=international else 0),
            #   number[86] without the leading '+'
            num_b = num.encode("ascii", "ignore")[:80]
            prefix = 0x11 if num_b.startswith(b"+") else 0x00
            num_b = num_b.lstrip(b"+")
            payload = struct.pack("<BBBBB", 0, 1, 0, len(num_b), prefix) + num_b.ljust(86, b"\x00")
            self.send_ipc(0x02, 0x01, IPC_TYPE_EXEC, payload)
            self.active_call = {"dir": 0, "state": 2, "num": num}
            reply()
        elif u == "AT+CLCC":
            if self.active_call:
                c = self.active_call
                reply(f'+CLCC: 1,{c["dir"]},{c["state"]},0,0,"{c["num"]}",129')
            else:
                reply()
        elif u == "AT+WS46?":
            reply("25")
        elif u == "AT+WS46=?":
            reply("(12,22,25,28)")
        elif u.startswith("AT+CIND"):
            if u.endswith("=?"):
                reply('+CIND: ("battchg",(0-5)),("signal",(0-5)),("service",(0,1)),("roam",(0,1))')
            elif u.endswith("?"):
                reply("+CIND: 5,4,1,0")
            else:
                reply()
        elif u.startswith("AT+CMER"):
            if u.endswith("=?"):
                reply("+CMER: (0-3),(0),(0),(0-2),(0-1)")
            else:
                reply()
        elif u.startswith("AT+CLIP") or u.startswith("AT+CLIR") or u.startswith("AT+CSSN") or u.startswith("AT+CUSD") or u.startswith("AT+CNUM") or u.startswith("AT+CRC") or u.startswith("AT+COLP") or u.startswith("AT+CHLD"):
            reply()
        else:
            self.log(f"AT UNHANDLED <- {cmd}")
            reply(ok=False)

    def handle_cmgs_pdu(self, pdu_hex):
        pdu_hex = pdu_hex.strip()
        self.log(f"AT CMGS PDU ({len(pdu_hex)} hex chars): {pdu_hex[:80]}...")
        try:
            pdu = bytes.fromhex(pdu_hex)
            # If ModemManager used 00 (default SMSC), inject Free Mobile SMSC when on 20815
            if pdu and pdu[0] == 0x00 and self.plmn == "20815":
                pdu = bytes.fromhex("07913396050066F0") + pdu[1:]
            # SIPC5 IpcTxSendSms (0x04/0x01 EXEC), matched to
            # libsec-ril IpcProtocol41Sms::IpcTxSendSms payload layout:
            #   u8 type      (2 = P2P/GSM)
            #   u8 mr        (message reference)
            #   u8 msg_type  (from vtable, usually 2 = SINGLE)
            #   u8 pdu_len
            #   u8 pdu[pdu_len]
            mr = self.sms_mr & 0xFF
            self.sms_mr = (self.sms_mr + 1) & 0xFF
            payload = struct.pack("<BBBB", 2, mr, 2, len(pdu)) + pdu
            self.log(f"SMS SEND -> 0x04/0x01 mr={mr} msg_type=2 type=2 pdu_len={len(pdu)} payload={payload[:16].hex()}")
            self.send_ipc(0x04, 0x01, IPC_TYPE_EXEC, payload)
            # NOTE: we answer OK immediately so MM is not blocked; the modem's
            # real send status arrives as an async 0x04/0x01 response (logged by
            # handle_sms_packet) which tells us if the SMS was actually accepted.
            self.send_at(f"\r\n+CMGS: {mr}\r\n\r\nOK\r\n")
        except Exception as e:
            self.log(f"CMGS err: {e}")
            self.send_at("\r\n+CMS ERROR: 500\r\n")

    def handle_at_read(self):
        try:
            data = os.read(self.fd_at, 4096)
        except OSError:
            return
        if not data:
            return
        self.at_buf += data
        while True:
            if self.cmgs_pending:
                # Wait for Ctrl-Z (0x1A) or ESC (0x1B)
                idx_z = self.at_buf.find(b"\x1a")
                idx_e = self.at_buf.find(b"\x1b")
                if idx_e != -1 and (idx_z == -1 or idx_e < idx_z):
                    self.at_buf = self.at_buf[idx_e + 1 :]
                    self.cmgs_pending = False
                    self.send_at("\r\nOK\r\n")
                    continue
                if idx_z == -1:
                    break
                pdu_hex = self.at_buf[:idx_z].decode("ascii", "ignore")
                self.at_buf = self.at_buf[idx_z + 1 :]
                self.cmgs_pending = False
                self.handle_cmgs_pdu(pdu_hex)
                continue
            if b"\r" not in self.at_buf and b"\n" not in self.at_buf:
                break
            idx_r = self.at_buf.find(b"\r")
            idx_n = self.at_buf.find(b"\n")
            idx = idx_n if idx_r == -1 else (idx_r if idx_n == -1 else min(idx_r, idx_n))
            line = self.at_buf[:idx].decode("ascii", "ignore")
            self.at_buf = self.at_buf[idx + 1 :]
            if line.strip():
                self.handle_at_cmd(line)

    def poll_once(self, timeout=1.0, include_at=True):
        fds = [self.fd_ipc, self.fd_rfs] + ([self.fd_at] if include_at else [])
        r, _, _ = select.select(fds, [], [], timeout)
        for fd in r:
            if fd == self.fd_ipc:
                self.handle_ipc_read()
            elif fd == self.fd_rfs:
                self.handle_rfs_read()
            elif include_at and fd == self.fd_at:
                self.handle_at_read()

    def run(self):
        def stop(_sig, _frm):
            self.running = False

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            while self.running:
                self.poll_once(1.0, include_at=True)
                self.watchdog()
        finally:
            for fd in (self.fd_at, self.fd_rfs, self.fd_ipc):
                try:
                    os.close(fd)
                except OSError:
                    pass
            self.log("s5123_cpd stopped cleanly.")


if __name__ == "__main__":
    S5123Cpd().run()
