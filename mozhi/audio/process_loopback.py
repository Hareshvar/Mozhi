"""Windows per-process loopback capture (Windows 10 2004+ / Windows 11).

Captures the audio rendered by a process tree *before* the endpoint's
volume/mute is applied, via ActivateAudioInterfaceAsync on the virtual
device "VAD\\Process_Loopback".

Mozhi uses EXCLUDE mode with its own PID so that it hears the call app (and
anything else on the system) but never its own translated output.
"""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import (
    POINTER,
    byref,
    c_int64,
    c_uint32,
    c_uint64,
    c_ulong,
    c_ushort,
    c_void_p,
    wintypes,
)

import comtypes
import numpy as np
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

from mozhi.audio.ringbuffer import RingBuffer

VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"

AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0
PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE = 1

AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2

VT_BLOB = 65
WAVE_FORMAT_PCM = 1


# ---------------------------------------------------------------- structures
class WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", c_ushort),
        ("nChannels", c_ushort),
        ("nSamplesPerSec", c_ulong),
        ("nAvgBytesPerSec", c_ulong),
        ("nBlockAlign", c_ushort),
        ("wBitsPerSample", c_ushort),
        ("cbSize", c_ushort),
    ]


class AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
    _fields_ = [("TargetProcessId", wintypes.DWORD), ("ProcessLoopbackMode", ctypes.c_int)]


class AUDIOCLIENT_ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [
        ("ActivationType", ctypes.c_int),
        ("ProcessLoopbackParams", AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
    ]


class BLOB(ctypes.Structure):
    _fields_ = [("cbSize", c_ulong), ("pBlobData", c_void_p)]


class PROPVARIANT_BLOB(ctypes.Structure):
    _fields_ = [
        ("vt", c_ushort),
        ("wReserved1", c_ushort),
        ("wReserved2", c_ushort),
        ("wReserved3", c_ushort),
        ("blob", BLOB),
    ]


# ---------------------------------------------------------------- interfaces
class IAudioClient(IUnknown):
    _iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "Initialize",
            (["in"], ctypes.c_int, "ShareMode"),
            (["in"], wintypes.DWORD, "StreamFlags"),
            (["in"], c_int64, "hnsBufferDuration"),
            (["in"], c_int64, "hnsPeriodicity"),
            (["in"], POINTER(WAVEFORMATEX), "pFormat"),
            (["in"], c_void_p, "AudioSessionGuid"),
        ),
        COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(c_uint32), "pNumBufferFrames")),
        COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(c_int64), "phnsLatency")),
        COMMETHOD(
            [], HRESULT, "GetCurrentPadding", (["out"], POINTER(c_uint32), "pNumPaddingFrames")
        ),
        COMMETHOD(
            [],
            HRESULT,
            "IsFormatSupported",
            (["in"], ctypes.c_int, "ShareMode"),
            (["in"], POINTER(WAVEFORMATEX), "pFormat"),
            (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppClosestMatch"),
        ),
        COMMETHOD(
            [], HRESULT, "GetMixFormat", (["out"], POINTER(POINTER(WAVEFORMATEX)), "ppDeviceFormat")
        ),
        COMMETHOD(
            [],
            HRESULT,
            "GetDevicePeriod",
            (["out"], POINTER(c_int64), "phnsDefault"),
            (["out"], POINTER(c_int64), "phnsMinimum"),
        ),
        COMMETHOD([], HRESULT, "Start"),
        COMMETHOD([], HRESULT, "Stop"),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wintypes.HANDLE, "eventHandle")),
        COMMETHOD(
            [],
            HRESULT,
            "GetService",
            (["in"], POINTER(GUID), "riid"),
            (["out"], POINTER(POINTER(IUnknown)), "ppv"),
        ),
    ]


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "GetBuffer",
            (["out"], POINTER(c_void_p), "ppData"),
            (["out"], POINTER(c_uint32), "pNumFramesToRead"),
            (["out"], POINTER(wintypes.DWORD), "pdwFlags"),
            (["out"], POINTER(c_uint64), "pu64DevicePosition"),
            (["out"], POINTER(c_uint64), "pu64QPCPosition"),
        ),
        COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
        COMMETHOD(
            [], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")
        ),
    ]


class IActivateAudioInterfaceAsyncOperation(IUnknown):
    _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "GetActivateResult",
            (["out"], POINTER(HRESULT), "activateResult"),
            (["out"], POINTER(POINTER(IUnknown)), "activatedInterface"),
        ),
    ]


class IActivateAudioInterfaceCompletionHandler(IUnknown):
    _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "ActivateCompleted",
            (["in"], POINTER(IActivateAudioInterfaceAsyncOperation), "activateOperation"),
        ),
    ]


class IAgileObject(IUnknown):
    """Marker interface: lets the completion handler be called from any MTA thread."""

    _iid_ = GUID("{94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90}")
    _methods_ = []


class _CompletionHandler(comtypes.COMObject):
    _com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

    def __init__(self):
        super().__init__()
        self.done = threading.Event()

    def ActivateCompleted(self, activateOperation):  # noqa: N802 (COM name)
        self.done.set()
        return 0


_mmdevapi = ctypes.WinDLL("Mmdevapi.dll")
_ActivateAudioInterfaceAsync = _mmdevapi.ActivateAudioInterfaceAsync
_ActivateAudioInterfaceAsync.restype = HRESULT
_ActivateAudioInterfaceAsync.argtypes = [
    wintypes.LPCWSTR,
    POINTER(GUID),
    POINTER(PROPVARIANT_BLOB),
    POINTER(IActivateAudioInterfaceCompletionHandler),
    POINTER(POINTER(IActivateAudioInterfaceAsyncOperation)),
]

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def _activate_process_loopback(pid: int, mode: int) -> IAudioClient:
    params = AUDIOCLIENT_ACTIVATION_PARAMS()
    params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
    params.ProcessLoopbackParams.TargetProcessId = pid
    params.ProcessLoopbackParams.ProcessLoopbackMode = mode

    pv = PROPVARIANT_BLOB()
    pv.vt = VT_BLOB
    pv.blob.cbSize = ctypes.sizeof(params)
    pv.blob.pBlobData = ctypes.cast(byref(params), c_void_p)

    handler = _CompletionHandler()
    handler_ptr = handler.QueryInterface(IActivateAudioInterfaceCompletionHandler)
    op = POINTER(IActivateAudioInterfaceAsyncOperation)()
    _ActivateAudioInterfaceAsync(
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
        byref(IAudioClient._iid_),
        byref(pv),
        handler_ptr,
        byref(op),
    )
    if not handler.done.wait(5):
        raise TimeoutError("Process loopback activation did not complete")
    hr, unk = op.GetActivateResult()
    if hr < 0:
        raise OSError(f"Process loopback activation failed: HRESULT 0x{hr & 0xFFFFFFFF:08X}")
    return unk.QueryInterface(IAudioClient)


class ProcessLoopbackCapture:
    """Background capture of a process tree's audio.

    Delivery, either or both:
    - ring: float32 frames (-1..1), shape (frames, channels), written into a RingBuffer
    - on_audio(block): called from the capture thread with int16 (frames, channels)

    Mozhi uses EXCLUDE mode with its own PID: everything except Mozhi's tree.
    """

    def __init__(
        self,
        pid: int,
        mode: int = PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE,
        samplerate: int = 48000,
        channels: int = 2,
        on_audio: Callable[[np.ndarray], None] | None = None,
        ring: RingBuffer | None = None,
    ):
        self.pid, self.mode = pid, mode
        self.samplerate, self.channels = samplerate, channels
        self.on_audio = on_audio
        self.ring = ring
        if ring is not None and ring.channels != channels:
            raise ValueError("ring buffer channel count must match the capture")
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="process-loopback", daemon=True)
        self._thread.start()
        self._ready.wait(10)
        if self._error:
            raise self._error

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()

    def _run(self) -> None:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        event = None
        try:
            client = _activate_process_loopback(self.pid, self.mode)
            fmt = WAVEFORMATEX()
            fmt.wFormatTag = WAVE_FORMAT_PCM
            fmt.nChannels = self.channels
            fmt.nSamplesPerSec = self.samplerate
            fmt.wBitsPerSample = 16
            fmt.nBlockAlign = self.channels * 2
            fmt.nAvgBytesPerSec = self.samplerate * fmt.nBlockAlign
            fmt.cbSize = 0
            client.Initialize(
                AUDCLNT_SHAREMODE_SHARED,
                AUDCLNT_STREAMFLAGS_LOOPBACK
                | AUDCLNT_STREAMFLAGS_EVENTCALLBACK
                | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
                | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
                200_000,  # 20 ms
                0,
                byref(fmt),
                None,
            )
            event = _kernel32.CreateEventW(None, False, False, None)
            client.SetEventHandle(event)
            capture = client.GetService(byref(IAudioCaptureClient._iid_)).QueryInterface(
                IAudioCaptureClient
            )
            client.Start()
            self._ready.set()
            block_align = fmt.nBlockAlign
            while not self._stop.is_set():
                _kernel32.WaitForSingleObject(event, 100)
                while True:
                    n = capture.GetNextPacketSize()
                    if n == 0:
                        break
                    data, frames, flags, _, _ = capture.GetBuffer()
                    if flags & AUDCLNT_BUFFERFLAGS_SILENT or not data:
                        block = np.zeros((frames, self.channels), dtype=np.int16)
                    else:
                        raw = ctypes.string_at(data, frames * block_align)
                        block = np.frombuffer(raw, dtype=np.int16).reshape(-1, self.channels).copy()
                    capture.ReleaseBuffer(frames)
                    if frames:
                        if self.ring is not None:
                            self.ring.write(block.astype(np.float32) / 32768.0)
                        if self.on_audio:
                            self.on_audio(block)
            client.Stop()
        except BaseException as e:  # surfaced to start() or logged by caller
            self._error = e
            self._ready.set()
        finally:
            if event:
                _kernel32.CloseHandle(event)
            comtypes.CoUninitialize()
