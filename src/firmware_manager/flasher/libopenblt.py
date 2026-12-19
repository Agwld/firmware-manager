"""Flash through LibOpenBLT, OpenBLT's host library (the one BootCommander is built on).

A small ctypes wrapper is used instead of Feaser's python package, because that package
only looks for the shared library in the current working directory.

The sequence mirrors BootCommander's main.c: load S-record, connect (retrying for the
backdoor window), check info table, erase each segment in 32 KiB chunks, program in
256 byte chunks, then stop the session so the bootloader starts the new firmware.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

from ..config import Settings
from .base import FlashCancelled, FlashError, FlashJob, NotConnected, Reporter, openblt_search_dirs

BLT_RESULT_OK = 0
BLT_RESULT_ERROR_SESSION_INFO_TABLE_NOT_SUPPORTED = 33
BLT_RESULT_ERROR_SESSION_INFO_TABLE = 34
BLT_FIRMWARE_PARSER_SRECORD = 0
BLT_SESSION_XCP_V10 = 0
BLT_TRANSPORT_XCP_V10_RS232 = 0
BLT_TRANSPORT_XCP_V10_CAN = 1
BLT_TRANSPORT_XCP_V10_USB = 2
BLT_TRANSPORT_XCP_V10_NET = 3

ERASE_CHUNK = 32768
WRITE_CHUNK = 256


class _SessionXcpV10(ctypes.Structure):
    _fields_ = [
        ("timeoutT1", ctypes.c_uint16),
        ("timeoutT3", ctypes.c_uint16),
        ("timeoutT4", ctypes.c_uint16),
        ("timeoutT5", ctypes.c_uint16),
        ("timeoutT6", ctypes.c_uint16),
        ("timeoutT7", ctypes.c_uint16),
        ("seedKeyFile", ctypes.c_char_p),
        ("connectMode", ctypes.c_uint8),
        ("bypassFirmwareStart", ctypes.c_uint8),
    ]


class _TransportRs232(ctypes.Structure):
    _fields_ = [("portName", ctypes.c_char_p), ("baudrate", ctypes.c_uint32), ("csType", ctypes.c_uint8)]


class _TransportNet(ctypes.Structure):
    _fields_ = [("address", ctypes.c_char_p), ("port", ctypes.c_uint16)]


class _TransportCan(ctypes.Structure):
    _fields_ = [
        ("deviceName", ctypes.c_char_p),
        ("deviceChannel", ctypes.c_uint32),
        ("baudrate", ctypes.c_uint32),
        ("transmitId", ctypes.c_uint32),
        ("receiveId", ctypes.c_uint32),
        ("useExtended", ctypes.c_uint32),
        ("brsBaudrate", ctypes.c_uint32),
    ]


def _lib_filename() -> str:
    if sys.platform == "win32":
        return "libopenblt.dll"
    if sys.platform == "darwin":
        return "libopenblt.dylib"
    return "libopenblt.so"


def load_library(settings: Settings) -> ctypes.CDLL:
    name = _lib_filename()
    tried = []
    for d in openblt_search_dirs(settings):
        candidate = d / name
        tried.append(str(candidate))
        if candidate.exists():
            if sys.platform == "win32":
                os.add_dll_directory(str(d))  # for any DLLs libopenblt pulls in
            return _bind(ctypes.CDLL(str(candidate)))
    try:
        return _bind(ctypes.CDLL(name))
    except OSError as exc:
        raise FlashError(
            f"Could not load {name}. Looked in: {', '.join(tried) or '(no folders)'} and the "
            "system path. Set the OpenBLT folder in Settings."
        ) from exc


def _bind(lib: ctypes.CDLL) -> ctypes.CDLL:
    u32, u16, u8p = ctypes.c_uint32, ctypes.c_uint16, ctypes.POINTER(ctypes.c_uint8)
    sigs = {
        "BltVersionGetString": ([], ctypes.c_char_p),
        "BltSessionInit": ([u32, ctypes.c_void_p, u32, ctypes.c_void_p], None),
        "BltSessionTerminate": ([], None),
        "BltSessionStart": ([], u32),
        "BltSessionStop": ([], None),
        "BltSessionClearMemory": ([u32, u32], u32),
        "BltSessionWriteData": ([u32, u32, u8p], u32),
        "BltSessionCheckInfoTable": ([], u32),
        "BltFirmwareInit": ([u32], None),
        "BltFirmwareTerminate": ([], None),
        "BltFirmwareLoadFromFile": ([ctypes.c_char_p, u32], u32),
        "BltFirmwareGetSegmentCount": ([], u32),
        "BltFirmwareGetSegment": ([u32, ctypes.POINTER(u32), ctypes.POINTER(u32)], u8p),
        "BltUtilTimeDelayMs": ([u16], None),
    }
    for fn, (args, res) in sigs.items():
        f = getattr(lib, fn)
        f.argtypes = args
        f.restype = res
    return lib


def library_version(settings: Settings) -> str:
    return load_library(settings).BltVersionGetString().decode()


class LibOpenBltFlasher:
    name = "libopenblt"

    #: how long to keep retrying the connect while the user resets the board
    connect_window_s = 30.0

    def __init__(self, settings: Settings):
        self.settings = settings
        self.lib = load_library(settings)

    # ------------------------------------------------------------------ setup
    def _session_init(self, job: FlashJob) -> list:
        s = job.settings
        keep = []  # keep ctypes buffers alive until terminate

        sess = _SessionXcpV10(
            timeoutT1=1000, timeoutT3=2000, timeoutT4=s.timeout_t4_ms, timeoutT5=1000,
            timeoutT6=50, timeoutT7=2000, seedKeyFile=b"",
            connectMode=job.board.connect_mode, bypassFirmwareStart=0,
        )
        keep.append(sess)

        if s.transport == "can":
            tp = _TransportCan(
                deviceName=s.can_device.encode(), deviceChannel=s.can_channel, baudrate=s.can_bitrate,
                transmitId=job.board.can.tx_id, receiveId=job.board.can.rx_id,
                useExtended=int(job.board.can.extended), brsBaudrate=0,
            )
            ttype = BLT_TRANSPORT_XCP_V10_CAN
            tptr = ctypes.byref(tp)
            keep.append(tp)
        elif s.transport == "usb":
            ttype, tptr = BLT_TRANSPORT_XCP_V10_USB, None
        elif s.transport == "rs232":
            tp = _TransportRs232(portName=s.serial_port.encode(), baudrate=s.serial_baud, csType=0)
            ttype, tptr = BLT_TRANSPORT_XCP_V10_RS232, ctypes.byref(tp)
            keep.append(tp)
        elif s.transport == "net":
            if not s.net_address:
                raise FlashError("No IP address/hostname set for the TCP/IP link")
            tp = _TransportNet(address=s.net_address.encode(), port=s.net_port)
            ttype, tptr = BLT_TRANSPORT_XCP_V10_NET, ctypes.byref(tp)
            keep.append(tp)
        else:
            raise FlashError(f"Unknown transport '{s.transport}'")

        self.lib.BltSessionInit(BLT_SESSION_XCP_V10, ctypes.byref(sess), ttype, tptr)
        return keep

    # ------------------------------------------------------------------ flash
    def flash(self, job: FlashJob, report: Reporter) -> None:
        lib = self.lib
        report.log(f"LibOpenBLT {lib.BltVersionGetString().decode()}")
        report.log(f"Loading {job.firmware.name}...")
        lib.BltFirmwareInit(BLT_FIRMWARE_PARSER_SRECORD)
        session_open = False
        try:
            if lib.BltFirmwareLoadFromFile(str(job.firmware).encode(), 0) != BLT_RESULT_OK:
                raise FlashError(f"Could not parse {job.firmware.name} as an S-record file")
            segments = self._segments()
            if not segments:
                raise FlashError("Firmware file contains no data")
            total = sum(n for _, n, _ in segments)
            report.log(f"  {len(segments)} segment(s), {total} bytes")

            report.log(self._describe_link(job))
            keep = self._session_init(job)
            session_open = True
            self._connect(report)

            res = lib.BltSessionCheckInfoTable()
            if res == BLT_RESULT_ERROR_SESSION_INFO_TABLE:
                raise FlashError("Bootloader rejected this firmware (info table check failed). "
                                 "Is it built for this board?")
            if res not in (BLT_RESULT_OK, BLT_RESULT_ERROR_SESSION_INFO_TABLE_NOT_SUPPORTED):
                raise FlashError("Info table check failed to run")

            self._erase(segments, total, report)
            self._program(segments, total, report)

            report.log("Finishing session, starting new firmware...")
            lib.BltSessionStop()
            report.progress("Done", 100)
            del keep
        finally:
            if session_open:
                lib.BltSessionTerminate()
            lib.BltFirmwareTerminate()

    def _segments(self) -> list[tuple[int, int, object]]:
        out = []
        for i in range(self.lib.BltFirmwareGetSegmentCount()):
            addr, length = ctypes.c_uint32(), ctypes.c_uint32()
            ptr = self.lib.BltFirmwareGetSegment(i, ctypes.byref(addr), ctypes.byref(length))
            if ptr and length.value:
                out.append((addr.value, length.value, ptr))
        return out

    def _describe_link(self, job: FlashJob) -> str:
        s = job.settings
        if s.transport == "can":
            return (f"Connecting over CAN: {s.can_device} ch{s.can_channel} @ {s.can_bitrate} bit/s, "
                    f"tx 0x{job.board.can.tx_id:X} rx 0x{job.board.can.rx_id:X}, "
                    f"connect mode {job.board.connect_mode}")
        if s.transport == "usb":
            return "Connecting over USB..."
        if s.transport == "net":
            return f"Connecting over TCP/IP to {s.net_address}:{s.net_port}"
        return f"Connecting over serial {s.serial_port} @ {s.serial_baud}"

    def _connect(self, report: Reporter) -> None:
        report.progress("Connecting", 0)
        if self.lib.BltSessionStart() == BLT_RESULT_OK:
            report.log("Connected to bootloader")
            return
        report.log("No answer yet. Reset or power-cycle the board if it does not respond...")
        deadline = time.monotonic() + self.connect_window_s
        while time.monotonic() < deadline:
            if report.cancelled():
                raise FlashCancelled("Cancelled while connecting")
            if self.lib.BltSessionStart() == BLT_RESULT_OK:
                report.log("Connected to bootloader")
                return
            self.lib.BltUtilTimeDelayMs(20)
        raise NotConnected(f"The board didn't respond within {self.connect_window_s:g} s. "
                           "Check it is powered and connected.")

    def _erase(self, segments, total, report: Reporter) -> None:
        done = 0
        for base, length, _ in segments:
            report.log(f"Erasing {length} bytes at 0x{base:08X}")
            off = 0
            while off < length:
                if report.cancelled():
                    raise FlashCancelled("Cancelled during erase (board has no valid firmware now)")
                n = min(ERASE_CHUNK, length - off)
                if self.lib.BltSessionClearMemory(base + off, n) != BLT_RESULT_OK:
                    raise FlashError(f"Erase failed at 0x{base + off:08X}")
                off += n
                done += n
                report.progress("Erasing", done * 100 // total)

    def _program(self, segments, total, report: Reporter) -> None:
        done = 0
        u8p = ctypes.POINTER(ctypes.c_uint8)
        for base, length, ptr in segments:
            report.log(f"Programming {length} bytes at 0x{base:08X}")
            addr0 = ctypes.cast(ptr, ctypes.c_void_p).value
            off = 0
            while off < length:
                if report.cancelled():
                    raise FlashCancelled("Cancelled during programming (board has no valid firmware now)")
                n = min(WRITE_CHUNK, length - off)
                chunk = ctypes.cast(addr0 + off, u8p)
                if self.lib.BltSessionWriteData(base + off, n, chunk) != BLT_RESULT_OK:
                    raise FlashError(f"Write failed at 0x{base + off:08X}")
                off += n
                done += n
                report.progress("Programming", done * 100 // total)
