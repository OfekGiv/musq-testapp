#!/usr/bin/env python3
"""Read or write MSR 0x1A4 (MISC_FEATURE_CONTROL, the hardware prefetcher switches) on a list of CPUs; run as root.

Bits (1 = that prefetcher is OFF): 0 L2 streamer, 1 L2 adjacent line, 2 L1 (DCU) next line, 3 L1 (DCU) IP stride.
Only those four bits are changed; the others keep what they hold.

  msr.py read <cpu,cpu,...>            -> "cpu value" per line (hex)
  msr.py write <value> <cpu,cpu,...>   -> writes bits 0-3, then prints as read
"""
import os
import struct
import sys

MSR = 0x1A4
MASK = 0xF


def rd(cpu):
    fd = os.open(f'/dev/cpu/{cpu}/msr', os.O_RDONLY)
    try:
        return struct.unpack('<Q', os.pread(fd, 8, MSR))[0]
    finally:
        os.close(fd)


def wr(cpu, value):
    fd = os.open(f'/dev/cpu/{cpu}/msr', os.O_RDWR)
    try:
        cur = struct.unpack('<Q', os.pread(fd, 8, MSR))[0]
        os.pwrite(fd, struct.pack('<Q', (cur & ~MASK) | (value & MASK)), MSR)
    finally:
        os.close(fd)


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ('read', 'write'):
        sys.exit(__doc__)
    if sys.argv[1] == 'write':
        value, cpus = int(sys.argv[2], 0), sys.argv[3]
        for c in cpus.split(','):
            wr(int(c), value)
    else:
        cpus = sys.argv[2]
    for c in cpus.split(','):
        print(c, hex(rd(int(c))))


if __name__ == '__main__':
    main()
