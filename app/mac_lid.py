"""Whether the Mac's lid is shut while the built-in microphone is the one in use:
the hardware then cuts that microphone off, and no permission has anything to do
with it. Reading this opens no device, records nothing and asks for nothing."""
import ctypes


def fourcc(code: str) -> int:
    return int.from_bytes(code.encode("ascii"), "big")


BUILT_IN = fourcc("bltn")    # kAudioDeviceTransportTypeBuiltIn
INTERNAL = fourcc("imic")    # the data source of the microphone in the case
EXTERNAL = fourcc("emic")    # and of one plugged into the jack
BUILT_IN_UID = "BuiltInMicrophoneDevice"


def blocked(lid_shut, microphone) -> bool:
    """`lid_shut`: None on a Mac without a lid. `microphone`: the default input
    (transport, uid, source), or None where there is none."""
    if lid_shut is not True:
        return False
    if microphone is None:
        return True
    if microphone.get("transport") != BUILT_IN or microphone.get("source") == EXTERNAL:
        return False
    return microphone.get("source") == INTERNAL or microphone.get("uid") == BUILT_IN_UID


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


_UTF8 = 0x08000100
_libraries = None


def _load():
    global _libraries
    if _libraries is None:
        found = "/System/Library/Frameworks/{0}.framework/{0}"
        iokit, cf, audio = (ctypes.CDLL(found.format(name)) for name in ("IOKit", "CoreFoundation", "CoreAudio"))
        pointer, number = ctypes.c_void_p, ctypes.c_uint32
        for function, result, arguments in (
                (iokit.IOServiceMatching, pointer, [ctypes.c_char_p]),
                (iokit.IOServiceGetMatchingService, number, [number, pointer]),
                (iokit.IORegistryEntryCreateCFProperty, pointer, [number, pointer, pointer, number]),
                (iokit.IOObjectRelease, ctypes.c_int, [number]),
                (cf.CFStringCreateWithCString, pointer, [pointer, ctypes.c_char_p, number]),
                (cf.CFStringGetCString, ctypes.c_bool, [pointer, ctypes.c_char_p, ctypes.c_long, number]),
                (cf.CFBooleanGetValue, ctypes.c_bool, [pointer]),
                (cf.CFRelease, None, [pointer]),
                (audio.AudioObjectGetPropertyData, ctypes.c_int32,
                 [number, ctypes.POINTER(_Address), number, pointer, ctypes.POINTER(number), pointer])):
            function.restype, function.argtypes = result, arguments
        _libraries = iokit, cf, audio
    return _libraries


def _lid_shut():
    iokit, cf, _ = _load()
    service = iokit.IOServiceGetMatchingService(0, iokit.IOServiceMatching(b"IOPMrootDomain"))
    if not service:
        return None
    try:
        key = cf.CFStringCreateWithCString(None, b"AppleClamshellState", _UTF8)
        try:
            value = iokit.IORegistryEntryCreateCFProperty(service, key, None, 0)
        finally:
            cf.CFRelease(key)
        if not value:
            return None  # no lid
        try:
            return bool(cf.CFBooleanGetValue(value))
        finally:
            cf.CFRelease(value)
    finally:
        iokit.IOObjectRelease(service)


def _property(device, selector, kind, scope="glob"):
    """One value of an audio object, or None where it has none."""
    address = _Address(fourcc(selector), fourcc(scope), 0)
    value = kind()
    size = ctypes.c_uint32(ctypes.sizeof(value))
    status = _load()[2].AudioObjectGetPropertyData(device, ctypes.byref(address), 0, None, ctypes.byref(size),
                                                   ctypes.byref(value))
    return value.value if status == 0 else None


def _microphone():
    device = _property(1, "dIn ", ctypes.c_uint32)  # kAudioObjectSystemObject, the default input
    if device is None:
        raise OSError("the default input could not be read")
    if device == 0:
        return None
    _, cf, _ = _load()
    uid, name = "", _property(device, "uid ", ctypes.c_void_p)
    if name:
        text = ctypes.create_string_buffer(256)
        if cf.CFStringGetCString(name, text, len(text), _UTF8):
            uid = text.value.decode("utf-8", "replace")
        cf.CFRelease(name)
    return {"transport": _property(device, "tran", ctypes.c_uint32), "uid": uid,
            "source": _property(device, "ssrc", ctypes.c_uint32, "inpt")}


def read() -> bool:
    """`blocked`, as things are now. False where it cannot be told."""
    try:
        shut = _lid_shut()
        return blocked(shut, _microphone() if shut else None)
    except (OSError, AttributeError):
        return False
