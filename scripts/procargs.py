"""Print a process's command line without ps (for environments that restrict ps).

Reads sysctl KERN.PROCARGS2, through the system call. Usage: procargs.py PID
"""
import ctypes
import os
import struct
import sys

libc = ctypes.CDLL(None, use_errno=True)
mib = (ctypes.c_int * 3)(1, 49, int(sys.argv[1]))  # CTL_KERN, KERN_PROCARGS2, pid
size = ctypes.c_size_t(262144)
buf = ctypes.create_string_buffer(size.value)
if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
    sys.exit(1)
raw = buf.raw[: size.value]
argc = struct.unpack("i", raw[:4])[0]
rest = raw[4:]
rest = rest[rest.index(b"\0"):].lstrip(b"\0")  # skip the executable path
print(" ".join(a.decode(errors="replace") for a in rest.split(b"\0")[:argc]))
