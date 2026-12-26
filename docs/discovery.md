# Bus discovery (0x7E4)

The PC tool uses this to show which boards are on the bus and what they're running, without
touching the bootloader. The running **application** handles it; the OpenBLT bootloader ignores 0x7E4.

## Request (PC → all boards)

| ID    | DLC | Data         | Meaning                                   |
|-------|-----|--------------|-------------------------------------------|
| 0x7E4 | 1   | `01`         | Discover: every board with a slot replies |
| 0x7E4 | 2   | `02 n`       | Enter bootloader, slot `n` (`FF` = all). Optional |

## Reply (board → PC), on the board's bootloader RESP id (0x7E6 + 2·slot)

8 bytes, within 100 ms of the request:

| Byte | Value                                                          |
|------|----------------------------------------------------------------|
| 0    | `0x81` (discover reply)                                        |
| 1    | slot number (0–12)                                             |
| 2–4  | firmware version major, minor, patch                           |
| 5–7  | bit 23: build had uncommitted changes; bits 19–0: first 5 hex digits of the git commit (0 if unknown) |

Example: slot 0, v2.1.0, commit `a1b2c…`, clean → `81 00 02 01 00 0A 1B 2C`.

The tool compares the reported version with its flash records. A mismatch shows as
"Unrecorded flash" (e.g. the board was flashed with an ST-Link).

## Firmware side

Makefile (stamps every build, nobody bumps anything by hand except the release version):

```make
GIT_COMMIT := $(shell git rev-parse --short=5 HEAD 2>/dev/null || echo 0)
GIT_DIRTY  := $(shell git diff --quiet 2>/dev/null && echo 0 || echo 1)
C_DEFS += -DFW_GIT_COMMIT=0x$(GIT_COMMIT) -DFW_GIT_DIRTY=$(GIT_DIRTY)
```

C (call from the CAN receive path of the bus the bootloader uses):

```c
#define BLT_TRIGGER_ID 0x7E4u
#define BLT_SLOT       0u                      /* this board's slot */
#define BLT_RESP_ID    (0x7E6u + 2u * BLT_SLOT)

void blt_on_can_rx(uint32_t id, const uint8_t *d, uint8_t len)
{
    if (id != BLT_TRIGGER_ID || len < 1) return;
    if (d[0] == 0x01) {
        uint32_t c = ((uint32_t)FW_GIT_COMMIT & 0xFFFFFu) | (FW_GIT_DIRTY ? 0x800000u : 0u);
        uint8_t r[8] = { 0x81, BLT_SLOT, FW_VERSION_MAJOR, FW_VERSION_MINOR, FW_VERSION_PATCH,
                         (uint8_t)(c >> 16), (uint8_t)(c >> 8), (uint8_t)c };
        can_send(BLT_RESP_ID, r, 8);           /* your CAN transmit function */
    } else if (d[0] == 0x02 && len >= 2 && (d[1] == BLT_SLOT || d[1] == 0xFF)) {
        NVIC_SystemReset();                    /* OpenBLT waits for a connect after reset */
    }
}
```

Until a board implements this, the tool simply shows no live dot for it and flashes as before.
