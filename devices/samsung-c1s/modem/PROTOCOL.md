# S5123 SIPC5 protocol — validated knowledge (frozen for the rewrite)

Every format below was exercised on a live N981B (Free Mobile SIM) on
2026-12-05, unless noted. Payloads are little-endian, after the 7-byte
SIPC5 header (`u16 len, u8 seq, u8 aseq=0xFF, u8 main, u8 sub, u8 type`).
Raw traces in this file are golden vectors for the future Rust codecs.

## Framing

    struct frame { u16 len; u8 seq; u8 aseq; u8 main; u8 sub; u8 type; u8 payload[len-7]; }

One read() can carry several frames and split one; frame strictly on len.
Responses echo the main/sub of the request with type RESP; notifications
arrive with type 3 (SET-like).

## Groups

| main | name | proven on c1s |
|---|---|---|
| 0x01 | PWR | – |
| 0x02 | CALL | ✅ dial, answer, release, status, DTMF |
| 0x04 | SMS | ✅ send/receive (in service since before) |
| 0x05 | SEC | ✅ PIN status, PIN1 entry |
| 0x07 | DISP (RSSI) | ✅ notifications while registered |
| 0x08 | NET | ✅ REGIST/SERVING_NETWORK, PLMN_SEL |
| 0x09 | SND | ✅ CLOCK_CTRL (voice PCM on/off) |
| 0x0A | MISC | ✅ ME_VERSION, ME_IMSI |
| 0x0D | GPRS | ✅ IP_CONFIGURATION |
| 0x80 | GEN | ✅ PHONE_RES (ack with err code) |

## CALL (0x02)

Subcommands (libsamsung-ipc + imeiplus/shannon-exynos-modem agree; we had
ANSWER/RELEASE swapped before 2026-12-05 — validated live today):

    0x01 CALL_OUTGOING (EXEC)
        struct { u8 unknown=0; u8 type=1 (VOICE); u8 identity=0 (DEFAULT);
                 u8 number_len; u8 prefix (0x00 none, 0x11 international);
                 char number[86]; }  // number without '+'
    0x02 CALL_INCOMING (notification)
        struct { u8 unknown; u8 type; u8 id; u8 line; }   // number via 0x0A LINE_ID, TODO
    0x03 CALL_RELEASE (EXEC, empty)          // validated: releases the call
    0x04 CALL_ANSWER (EXEC, empty)            // validated: answers
    0x05 CALL_STATUS (notification, len 6)
        struct { u8 unknown; u8 type; u8 id; u8 status; u8 reason; u8 end_cause; }
        status: 1 DIALING, 3 CONNECTED, 4 RELEASED, 5 CONNECTING
        end_cause 0x05 = NORMAL
        traces: 000100010000 (dialing)  000100030000 (connected)
                000100040005 (released, normal)
    0x07 CALL_BURST_DTMF (EXEC)
        { u8 count; { u8 status=1 (START); u8 tone (ASCII); } * count }
        validated: the voicemail menu reacted to '3'
    0x16 unknown (len 24, seen right after call end; ASCII PLMN inside)

A connected call's audio runs in the ABOX calliope firmware (see
audio/exynos-callaudio); the AP only tells the modem to switch its voice
PCM on (below) and keeps the amps/mic path powered.

## SND (0x09)

    0x09 SND_CLOCK_CTRL (EXEC, u8)
        01 = modem voice PCM on  (send when the call's audio starts)
        00 = off                 (send when the last call ends)
    Both validated. Leaving it on did not alone explain the post-call
    radio degradation; the watchdog covers it either way.

## SEC (0x05)

    0x01 SEC_PIN_STATUS (GET, empty)
        response: struct { u8 status; u8 sub; }
        status 0x00 READY, 0x03/0x01 SIM PIN required, 0x04 SIM PUK,
        0x82/0x83 init-complete variants
    0x01 SEC_PIN_STATUS (SET) — enter PIN1:
        struct { u8 type=0x03 (PIN1); u8 pin1_len; u8 pin2_len=0;
                 u8 pin1[8]; u8 pin2[8]; }
    (auto-unlock validated: the daemon reads /var/lib/s5123/sim-pin)

## NET (0x08)

    0x02 NET_PLMN_SEL (SET)
        struct { u8 mode (2 auto, 3 manual); char plmn[6]; u8 act; }
        validated: COPS auto re-registration request
    0x03 NET_SERVING_NETWORK (GET, "\xff\x03") — response, len 12:
        { u8 act (0x05 LTE); u8 status; u8 unknown 0x21; char plmn[5]; ... }
        status: 0x01 NONE, 0x02 HOME, 0x03 SEARCHING(?), 0x05..0x06..,
        0x07 = post-call idle state seen while the radio was degraded
        traces: 050221323038313523000000 (home, Free 20815)
                050721323038313523000000 (the 0x07 state)
    0x05 NET_REGIST (notification) — status word at p[1], same codes

    The radio has dropped to "0x07, no RSSI, no re-registration" within
    minutes after some calls; a forced modem cold boot (s5123-boot with
    /run/s5123-force-boot) recovers it in ~10 s. The daemon's watchdog
    automates: 150 s silence -> PLMN_SEL; 120 s more -> cold boot.

## MISC (0x0A)

    0x01 ME_VERSION (GET) -> ASCII sw (N981BXXSHHYG1)
    0x02 ME_IMSI (GET) -> BCD digits

## GEN (0x80)

    0x01 PHONE_RES: struct { u8 main; u8 sub; u8 type; u16 err; }

## AT bridge (the daemon's AT port, ModemManager is the client)

Implemented: ATI, A/AT, CGMI/CGMM/CGMR/CGSN, CIMI/COPS(+COPS=0/1 now real
PLMN_SEL), CREG/CGREG/CEREG, CSQ/CIND/CMER/CMEE, CFUN/CIMM, CGATT/CGDCONT/
CGACT/CGPADDR/CGCONTRDP/ATD*99, CMGF/CMGS/CMGR/CMGD/+CMGL/+CMTI/CMGW,
DIAL/ATA/CHUP/CLCC/CCWA/CHLD/CLIP/CLIR/CSSN/CUSD/CNUM/CRC/COLP/VTS/CMUT/
CVHU/VTD/FCLASS/GCAP/WS46/CPIN...

## Open questions

- NET status 0x07's exact meaning (post-call idle vs degraded)
- the post-call radio degradation's root cause (watchdog now escalates on it, cause is still unknown)
- CALL_LINE_ID (0x0A) for the incoming caller's number (CLIP)
- CALL_LIST (0x06) GET for a real AT+CLCC (we synthesize from active_call)
- 5G RAT selection (IPC "NET mode" group, unexplored)

---

## Annex: ABOX calliope call audio (validated 05-12 evening)

Not SIPC5, but the other side of a call; frozen here for the rewrite
(`s5123 boot|cpd|callaudio`). All paths are debugfs under
`/sys/kernel/debug/exynos990-abox/`: `firmware` (write verbs + status
incl. peaks), `fwlog` (the firmware's own log ring), `regs` (ABOX SFR
dump), `pci` (which pages of the modem voice area changed).

### The capture path under the firmware

WDMA4 is programmed by the firmware, and it stages the mics into
ABOX SRAM (`BUF_STR 0x18d66000`, 4 x 960 B), ignoring the kernel's
PCM_SET_BUFFER. A "primcom" copies each full period into fw-DRAM
entities at 0x811941C8/0x81194588/0x81194948/0x81193E08 (peek offsets
0x11941C8...) — the fwlog `in-full: 4, cpy 0x18D66xxx -> 0x8119xxxx`
lines. **The kernel's `peaks: WDMA4` reads the kernel-allocated buffer
at IOVA 0x92400000, which the firmware never touches: it is always 0
and proves nothing.** The downlink is the opposite: the firmware's BD
mixer writes its own RDMA8 buffer (IOVA 0x91800000), so `peaks: RDMA8`
is a valid downlink meter. To probe the uplink: `peek 0x11941C8` and
read the words (S16 stereo pairs; speech shows as +-thousands).

### States observed

- No call (route armed, `SND 09:09` off): `_txadapter_source_update -
  Voice call status is not ready: 0` every 5 ms — the firmware refuses
  the uplink; and without the SND pulse at bring-up the mic input
  freezes after ~1-3 s (the entities hold the last period; the DMA and
  the in-full copies keep running). Harmless: the daemon's flow (SND on
  at Voice dial, callaudio boot right after) keeps the input live for
  the whole call.
- Call connected: the txadapter relays continuously
  (`_txadapter_prepare`, `txadapter_signaling_next`, 960 B/5 ms into
  the modem's voice area). The voice area runs at **32 kHz**: the
  downlink shows `srccom_update_buffer ... 32000 -> 48000` (2545 lines
  in one call). A healthy uplink converts 48->32k the same way.
- Route `loop` is unreliable as an audible mic test: RDMA8 stays
  stopped under it (no watchdog for ROUTE_LOOP; the mux update logs
  `__rdma_primcom_source_update-8: Signaled but not updated`). Trust
  entity peeks instead.

### The blob root cause (the "dead mic" of 05-12)

The first deployed blobs came from an **x1s** (Note20 Ultra) vendor
tree, fw version `54554b30`: entities filled with real speech, but the
uplink arrived at the 32 kHz modem unconverted — the far end heard
crackle then nothing, and `48000 -> 32000` never appeared in the fwlog.
The official **LineageOS c1s** vendor blobs (fw version `54574230`,
now in `devices/samsung-c1s/firmware/abx/`) relay correctly: a 666
voicemail call records the greeting and plays it back. rxse and txse2
are shared with the S20 FE (VibeOS pins the same sha256); calliope and
txse1 are per-model. Lesson: **the ABOX firmware is model-specific;
validate call audio on real calls (voicemail record/replay is
self-serve), never trust the WDMA4 peak meter.**

### Testing blobs without a rebuild

`echo /path/to/dir > /sys/module/firmware_class/parameters/path` (raw
.bin files, the kernel falls back from .zst), then stop/boot the
firmware; the version word in the status line identifies the build.
Restore the path afterwards (NixOS default:
`/nix/store/...-firmware/lib/firmware`).

### Radio notes (call adjacent)

- Every call leaves the modem in `searching` within ~1-2 min
  (root cause unknown). Dials placed on the degraded radio are
  rejected by the network instantly: CALL_STATUS RELEASED with cause
  `0x18`. A cold boot (`touch /run/s5123-force-boot` + restart
  `c1s-s5123-modem`) recovers HOME in ~10 s — and only a HOME/ROAMING
  registration counts as liveness now (see the watchdog).
- The voicemail (666, Free) answers with a menu and can record+replay
  the greeting: the self-serve uplink oracle. DTMF `0x02/0x07` works
  in its menus.
