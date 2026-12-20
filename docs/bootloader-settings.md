# Bootloader settings block

The app installs one OpenBLT bootloader build per chip family, for example one for every
STM32F746 board. What differs between boards is written by the firmware manager into a
64-byte settings block when it installs the bootloader over an ST-Link. The block holds:

- the board's CAN IDs, from its "Bootloader CAN IDs" in the app;
- each CAN bus the board is on (CAN-S, and CAN-T if it has one), with the peripheral and pins
  from "CAN-S pins" and "CAN-T pins" in Edit board;
- the bitrate of each bus. CAN-S uses the bus bitrate in Settings. CAN-T is 1 Mbit/s until
  that is confirmed.

The bootloader listens on every bus in the block, so a board can be programmed from either
bus.

## Where

The block is the last 64 bytes of the bootloader's 32 KiB: **0x08007FC0 to 0x08007FFF**.

- The bootloader build must leave this range empty. The app refuses a file that uses it.
- The app writes the block in the same pass as the bootloader, after a full chip erase.

## Layout

All values are little-endian.

| Offset | Size | Field | Notes |
| --- | --- | --- | --- |
| 0 | 4 | magic | `0x4C424653` ("SFBL" in memory) |
| 4 | 2 | version | 1 |
| 6 | 2 | size | 64 |
| 8 | 4 | rx_id | ID the bootloader receives on (PC → board, OpenBLT `BOOT_COM_CAN_RX_MSG_ID`), for example 0x7E5 |
| 12 | 4 | tx_id | ID the bootloader answers on (board → PC, `BOOT_COM_CAN_TX_MSG_ID`), for example 0x7E6 |
| 16 | 1 | flags | bit 0: 29-bit IDs |
| 17 | 1 | channels | number of CAN channels that follow (1 to 3); the first is CAN-S |
| 18 | 2 | reserved | 0 |
| 20 | 8 × n | channel | see below, one per bus |
| 44 | 16 | reserved | 0 |
| 60 | 4 | crc32 | zlib/IEEE CRC-32 of bytes 0 to 59 |

Each channel takes 8 bytes:

| Offset | Size | Field | Notes |
| --- | --- | --- | --- |
| 0 | 1 | can | 1 = CAN1, 2 = CAN2, 3 = CAN3 |
| 1 | 1 | rx_port | ASCII port letter, for example `'B'` |
| 2 | 1 | rx_pin | pin number, for example 8 |
| 3 | 1 | tx_port | |
| 4 | 1 | tx_pin | |
| 5 | 1 | reserved | 0 |
| 6 | 2 | bitrate_kbps | for example 1000; 0 = detect automatically (see below) |

The app offers these pin sets (STM32F7):

| Peripheral | RX | TX |
| --- | --- | --- |
| CAN1 | PA11 | PA12 |
| CAN1 | PB8 | PB9 |
| CAN1 | PD0 | PD1 |
| CAN2 | PB12 | PB13 |
| CAN2 | PB5 | PB6 |
| CAN3 (F76x/F77x) | PA8 | PA15 |
| CAN3 (F76x/F77x) | PB3 | PB4 |

The alternate function number for each pin comes from the chip's datasheet. The VCU's CAN-S
is CAN1 PB8/PB9, and the dash's is CAN1 PA11/PA12. The app refuses a board whose CAN-S and
CAN-T are on the same peripheral.

## Bootloader side (not done: firmware work)

1. At start-up, read the 64 bytes at 0x08007FC0.
2. If the magic, version and CRC are all valid, use the block's settings:
   - Set up every listed channel: GPIO alternate function, CAN peripheral and bitrate.
   - A channel with bitrate 0 detects its bitrate. The app writes 0 for CAN-T (500 kbit/s
     today) and the Settings bus bitrate for CAN-S.
   - Accept on `rx_id` and answer on `tx_id`, in place of `BOOT_COM_CAN_RX_MSG_ID`,
     `BOOT_COM_CAN_TX_MSG_ID`, `BOOT_COM_CAN_BAUDRATE` and the fixed pin setup.
3. Stock OpenBLT has one CAN channel (`BOOT_COM_CAN_CHANNEL_INDEX`), so the CAN driver
   (`can.c` in the port) has to poll every listed channel. It answers on the channel the
   CONNECT came in on, and stays on that channel for the rest of the session.
4. If the block is missing or invalid, keep the compiled-in values, so a board that never
   got a block still works.

### Bitrate detection (bitrate_kbps = 0)

1. Put the peripheral in silent (listen-only) mode, so it never drives the bus or ACKs:
   `CAN_BTR.SILM = 1`. A wrong guess can't disturb a running car.
2. Try 1000, 500, 250 and 125 kbit/s in turn. At each rate, wait up to 50 ms and watch
   the error counters (`CAN_ESR.REC`, `LEC`) and FIFO 0.
3. Take the first rate that receives a frame with no new errors. Clear `SILM` and run the
   channel normally at that rate.
4. If no rate works (bus silent), keep cycling through the rates while the bootloader
   waits, so a CONNECT sent later still gets through.

CAN-T carries traffic whenever the car is on, so detection finishes within a few
frames. On a quiet bus the PC's repeated CONNECT frames are enough.

The block sits inside the bootloader's own sector, so programming an application over CAN
never erases it.

## Applications over ST-Link

When the app programs an application over the ST-Link link, it fills in the checksum word
that OpenBLT writes after a CAN download. The word goes at application base + 0x1C8 and holds
the two's complement of the sum of the first 7 vector table words. Without it, the
bootloader would not start the application.
