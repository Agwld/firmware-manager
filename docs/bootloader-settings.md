# Bootloader settings block

The app installs one OpenBLT bootloader build per chip family, for example one for every
STM32F746 board. Nothing about a board is set by hand:

- **CAN IDs.** The app gives each board a free bootloader ID pair when the board is added
  (CMD 0x7E5 + 2n, RESP CMD + 1) and writes it into a 64-byte settings block when it installs
  the bootloader over an ST-Link. This is the only thing that has to differ per board, and
  the bootloader has no way to choose it alone without two boards clashing.
- **CAN pins and buses.** The bootloader finds them itself by listening (see below). A board
  on both CAN-S and CAN-T is found on both, so it can be programmed from either bus.
- **Bitrates.** Detected the same way, per bus.

## Where

The block is the last 64 bytes of the bootloader's 32 KiB: **0x08007FC0 to 0x08007FFF**.

- The bootloader build must leave this range empty. The app refuses a file that uses it.
- The app writes the block in the same pass as the bootloader, after a full chip erase.

## Layout

All values are little-endian.

| Offset | Size | Field | Notes |
| --- | --- | --- | --- |
| 0 | 4 | magic | `0x4C424653` ("SFBL" in memory) |
| 4 | 2 | version | 2 |
| 6 | 2 | size | 64 |
| 8 | 4 | rx_id | ID the bootloader receives on (PC → board, OpenBLT `BOOT_COM_CAN_RX_MSG_ID`), for example 0x7E5 |
| 12 | 4 | tx_id | ID the bootloader answers on (board → PC, `BOOT_COM_CAN_TX_MSG_ID`), for example 0x7E6 |
| 16 | 1 | flags | bit 0: 29-bit IDs |
| 17 | 43 | reserved | 0 |
| 60 | 4 | crc32 | zlib/IEEE CRC-32 of bytes 0 to 59 |

## Bootloader side (not done: firmware work)

1. At start-up, read the 64 bytes at 0x08007FC0. If the magic, version and CRC are valid,
   accept on `rx_id` and answer on `tx_id` in place of the compiled-in IDs. If not, keep the
   compiled-in IDs, so a board that never got a block still works.
2. Find the buses (below), then poll every bus that was found. Stock OpenBLT has one CAN
   channel (`BOOT_COM_CAN_CHANNEL_INDEX`), so the port's `can.c` has to poll several. Answer
   on the bus the CONNECT came in on and stay on it for the rest of the session.

### Finding pins, buses and bitrates

Everything here is passive: the bootloader never transmits and never ACKs until it has
locked onto a bus, so a wrong guess can't disturb a running car.

1. For each CAN peripheral the chip has (CAN1, CAN2, CAN3 on F76x/F77x), run its probe in
   parallel with the others. CAN2 needs the CAN1 clock on, since it shares CAN1's filters.
2. Set the peripheral to silent mode (`CAN_BTR.SILM = 1`). In silent mode the TX pin isn't
   needed, so leave every TX candidate as a plain input (high impedance).
3. For each RX pin option of that peripheral, set only that pin to its CAN alternate function
   (input), and try 1000, 500, 250 and 125 kbit/s, about 50 ms each. Watch FIFO 0 and the
   error counters (`CAN_ESR.REC`, `LEC`).
4. The first pin and rate that receive a frame with no new errors win. Only then set the
   paired TX pin to its alternate function, clear `SILM`, and run that bus normally.
5. If a peripheral finds nothing, keep cycling while the bootloader waits, so a CONNECT sent
   later still gets through.

RX pin options and their paired TX pins (STM32F7; the alternate function numbers come from
the chip's datasheet):

| Peripheral | RX | TX |
| --- | --- | --- |
| CAN1 | PA11 | PA12 |
| CAN1 | PB8 | PB9 |
| CAN1 | PD0 | PD1 |
| CAN2 | PB12 | PB13 |
| CAN2 | PB5 | PB6 |
| CAN3 (F76x/F77x) | PA8 | PA15 |
| CAN3 (F76x/F77x) | PB3 | PB4 |

The VCU's CAN-S is CAN1 PB8/PB9 and the dash's is CAN1 PA11/PA12, so both are covered.

Limits:

- Detection needs frames on the bus. On the car there is always traffic. On a bench with only
  the laptop, the PC's repeated CONNECT frames are enough.
- A board wired with RX and TX from different rows (for example RX PA11 with TX PB9) isn't
  covered, because finding its TX pin would mean driving pins blindly. No SUFST board does
  this today. If one ever does, the probe table needs that pair added.
- Probing takes up to about 600 ms per peripheral on a quiet bus, so the bootloader's wait
  before starting the application has to be at least that long.

The block sits inside the bootloader's own sector, so programming an application over CAN
never erases it.

## Applications over ST-Link

When the app programs an application over the ST-Link link, it fills in the checksum word
that OpenBLT writes after a CAN download. The word goes at application base + 0x1C8 and holds
the two's complement of the sum of the first 7 vector table words. Without it, the
bootloader would not start the application.
