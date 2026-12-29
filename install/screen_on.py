#!/usr/bin/env python3
# Switches the touchscreen's display and its light on. HelixScreen switches
# both off when it sleeps, and Creality's screen never switches them on again.
# HI_ROOT is only set in tests, on a copy of the Hi's files.
import fcntl
import os
import struct

FBIOBLANK, UNBLANK = 0x4611, 0
LIGHT_ON, SET_BRIGHTNESS, BRIGHTNESS = 0x104, 0x102, 204  # of 255


def light(command, value):
    return command, struct.pack('@4L', 0, value, 0, 0)


def main():
    root = os.environ.get('HI_ROOT', '')
    for path, calls in (('/dev/fb0', [(FBIOBLANK, UNBLANK)]),
                        ('/dev/disp', [light(LIGHT_ON, 0),
                                       light(SET_BRIGHTNESS, BRIGHTNESS)])):
        try:
            with open(root + path, 'r+b', buffering=0) as f:
                for command, value in calls:
                    fcntl.ioctl(f, command, value)
            print("%s: on" % (path,))
        except OSError as e:
            print("%s: %s" % (path, e))


if __name__ == '__main__':
    main()
