# Bootloader settings block

One OpenBLT bootloader build per chip family (e.g. one for every STM32F746 board). What
differs between boards is written by the firmware manager into a 32-byte settings block when
it installs the bootloader over an ST-Link:

- the board's CAN IDs (from its "Bootloader CAN IDs" in the app),
- which CAN peripheral and pins carry CAN-S (from "CAN-S pins" in Edit board),
- the bus bitrate (from Settings).

## Where

The last 32 bytes of the bootloader's 32 KiB: **0x08007FE0 to 0x08007FFF**. The bootloader
build must leave this range empty (the app refuses a file that uses it). The app writes it in
the same pass as the bootloader, after a full chip erase.

## Layout

Little-endian.

| Offset | Size | Field | Notes |
| --- | --- | --- | --- |
| 0 | 4 | magic | `0x4C424653` ("SFBL" in memory) |
| 4 | 2 | version | 1 |
| 6 | 2 | size | 32 |
| 8 | 4 | rx_id | ID the bootloader receives on (PC → board, OpenBLT `BOOT_COM_CAN_RX_MSG_ID`), e.g. 0x7E5 |
| 12 | 4 | tx_id | ID the bootloader answers on (board → PC, `BOOT_COM_CAN_TX_MSG_ID`), e.g. 0x7E6 |
| 16 | 1 | flags | bit 0: 29-bit IDs |
| 17 | 1 | can | 1 = CAN1, 2 = CAN2 |
| 18 | 1 | rx_port | ASCII port letter, e.g. `'B'` |
| 19 | 1 | rx_pin | pin number, e.g. 8 |
| 20 | 1 | tx_port | e.g. `'B'` |
| 21 | 1 | tx_pin | e.g. 9 |
| 22 | 2 | bitrate_kbps | e.g. 1000 |
| 24 | 4 | reserved | 0 |
| 28 | 4 | crc32 | zlib/IEEE CRC-32 of bytes 0 to 27 |

Pin sets the app offers (STM32F7, AF9): CAN1 PA11/PA12, CAN1 PB8/PB9, CAN1 PD0/PD1,
CAN2 PB12/PB13, CAN2 PB5/PB6. VCU uses CAN1 PB8/PB9; the dash uses CAN1 PA11/PA12.

## Bootloader side (not done: firmware work)

In the bootloader's CAN driver and pin setup, before the CAN peripheral is initialised:

1. Read the 32 bytes at 0x08007FE0.
2. If the magic, version and CRC are right, use its IDs, peripheral, pins and bitrate in
   place of `BOOT_COM_CAN_RX_MSG_ID`, `BOOT_COM_CAN_TX_MSG_ID`, `BOOT_COM_CAN_BAUDRATE` and
   the fixed GPIO setup.
3. Otherwise keep the compiled-in values, so a board that was never given a block still works.

The block sits inside the bootloader's own sector, so programming an application over CAN
never erases it.

## Applications over ST-Link

When the app programs an application over ST-Link (the ST-Link link), it fills in the
checksum word OpenBLT writes after a CAN download: at application base + 0x1C8, the two's
complement of the sum of the first 7 vector table words. Without it the bootloader would not
start the application.
