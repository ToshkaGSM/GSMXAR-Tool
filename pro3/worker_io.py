"""Text pipes shared by the console-free desktop subprocesses."""
import os
import sys


def connect_pipes():
    for name, mode, handle_id in (("stdin", "r", -10), ("stdout", "w", -11), ("stderr", "w", -12)):
        original = getattr(sys, name)
        if original is not None:
            if hasattr(original, "reconfigure"):
                original.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            continue
        if os.name != "nt":
            raise RuntimeError("Missing worker pipes")
        import ctypes
        import msvcrt
        from ctypes import wintypes
        fn = ctypes.windll.kernel32.GetStdHandle
        fn.argtypes = [wintypes.DWORD]
        fn.restype = wintypes.HANDLE
        handle = fn(handle_id)
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise RuntimeError("Missing worker pipe: " + name)
        flags = os.O_BINARY | (os.O_RDONLY if mode == "r" else os.O_WRONLY)
        fd = msvcrt.open_osfhandle(handle, flags)
        stream = os.fdopen(fd, mode, buffering=1, encoding="utf-8", errors="replace")
        setattr(sys, name, stream)
        setattr(sys, "__" + name + "__", stream)
