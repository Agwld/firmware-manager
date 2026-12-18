"""A tiny OpenBLT bootloader simulator speaking XCP on TCP/IP (OpenBLT's NET transport).

Good enough to drive LibOpenBLT through a whole firmware update in tests, so the
ctypes wrapper and flash sequence are checked without hardware.
"""

from __future__ import annotations

import socket
import threading

PID_RES, PID_ERR = 0xFF, 0xFE
ERR_CMD_UNKNOWN = 0x20


class XcpTarget:
    def __init__(self, max_cto: int = 64, connect_mode: int | None = None):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.max_cto = max_cto
        self.require_mode = connect_mode
        self.memory: dict[int, int] = {}
        self.erased: list[tuple[int, int]] = []
        self.connected_mode: int | None = None
        self.reset = False
        self.mta = 0
        self._stop = False
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self._stop = True
        self.server.close()

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        # Each TCP message is a 4 byte counter followed by one XCP packet.
        with conn:
            while not self._stop:
                try:
                    data = conn.recv(4096)
                except OSError:
                    return
                if not data:
                    return
                resp = self.handle(data[4:])
                if resp is not None:
                    conn.sendall(data[:4] + resp)

    def handle(self, p: bytes) -> bytes | None:
        cmd = p[0]
        if cmd == 0xFF:  # CONNECT
            mode = p[1]
            if self.require_mode is not None and mode != self.require_mode:
                return None  # some other node: stay silent
            self.connected_mode = mode
            # resource, comm_mode_basic (bit0=0 -> Intel), max_cto, max_dto(LE), versions
            return bytes([PID_RES, 0x15, 0x00, self.max_cto, self.max_cto, 0x00, 0x01, 0x01])
        if cmd == 0xFD:  # GET_STATUS
            return bytes([PID_RES, 0x00, 0x00, 0x00, 0x00, 0x00])
        if cmd == 0xF1:  # USER (info table) -> not supported
            return bytes([PID_ERR, ERR_CMD_UNKNOWN])
        if cmd == 0xF6:  # SET_MTA
            self.mta = int.from_bytes(p[4:8], "little")
            return bytes([PID_RES])
        if cmd == 0xD2:  # PROGRAM_START
            return bytes([PID_RES, 0x00, 0x00, self.max_cto, 0x00, 0x00, 0x00])
        if cmd == 0xD1:  # PROGRAM_CLEAR
            length = int.from_bytes(p[4:8], "little")
            self.erased.append((self.mta, length))
            return bytes([PID_RES])
        if cmd == 0xD0:  # PROGRAM
            n = p[1]
            if n == 0:
                return bytes([PID_RES])  # end of programming
            for i, b in enumerate(p[2:2 + n]):
                self.memory[self.mta + i] = b
            self.mta += n
            return bytes([PID_RES])
        if cmd == 0xC9:  # PROGRAM_MAX
            data = p[1:]
            for i, b in enumerate(data):
                self.memory[self.mta + i] = b
            self.mta += len(data)
            return bytes([PID_RES])
        if cmd == 0xCF:  # PROGRAM_RESET
            self.reset = True
            return bytes([PID_RES])
        if cmd == 0xFE:  # DISCONNECT
            return bytes([PID_RES])
        return bytes([PID_ERR, ERR_CMD_UNKNOWN])

    def read(self, base: int, length: int) -> bytes:
        return bytes(self.memory.get(base + i, 0xFF) for i in range(length))
