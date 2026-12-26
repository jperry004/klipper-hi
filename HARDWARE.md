# Creality Hi hardware facts

Read from one Hi's config and `klippy.log` unless marked **K2**. Anything marked K2 is unproven on the Hi.

## Boards
| Board | Port | Chip | Firmware |
|---|---|---|---|
| mcu | /dev/ttyS2 | gd32f303xe | cf1eac2d-dirty-20250210 |
| nozzle_mcu | /dev/ttyS3 | gd32f303xb | 23f337b2 |
| bed_mcu | /dev/ttyS4 | gd32e230x8 | 54872883-dirty-20240605 |

- All at 230400 baud. Also `[mcu rpi]` at /tmp/klipper_host_mcu.
- Computer: Allwinner T113, 2 cores, Python 3.9.12, glibc 2.29.
- Every command each board supports is in `board_lists/`, read from a Hi. Use them instead of the fake Hi's stand-ins.
- Stock Klipper branched from mainline `9b60daf6` (Dec 2022).

## X/Y motors
- Normal step/dir. X: PB10 / !PB9. Y: PB8 / PB7. Enable !PA11 (shared with Z).
- RS-485 on /dev/ttyS5, 230400: wake-up, stall mode, settings, faults. Addresses: X 0x81, Y 0x82.
- Stall pins: X PA8, Y PA6. **Not the home switches.** Stock most likely uses them to notice a motor fault.
- Stock sets both motors to stall mode 1 before homing and mode 2 after.
- Electrical values: X R 0.6, L 0.001, Ke 0.101859. Y R 0.78, L 0.0014, Ke 0.098676.
- Fault reply seen for key789: `f7 81 0b 02 0c 00 01 00 ...`. Decoded with the K2 notes: bit 8, position tracking error.
- **K2:** live current and temperature reads use function 08.
- **K2:** parameter 0x5e (speed loop FAL) can knock the motors off the bus until a power cycle.

## X/Y home switches
X and Y home with switches, not by motor stall.
- X: switch on nozzle_mcu PB0. The nozzle board passes it on through PA15 (`io_remap`) to the main board's !PC7. Homes to -19 at 30 mm/s, no retract.
- Y: switch on ^PB13. Homes to -7 at 100 mm/s, 10 mm retract, then 20 mm/s.
- The probe uses PA15 and PC7 too, so on stock, homing X and probing must take turns. Our config reads the X switch directly on nozzle_mcu PB0 instead, so only the probe uses PA15 and PC7. Not tried on a real Hi yet.

## Z and probe
- Z and Z1: PB4/PA5 and PB6/PB5, tmc2208. Top switches: PB15 and PB14.
- Nozzle sensor on nozzle_mcu PB13/PB14. Swap pins !PC7 and nozzle_mcu:PA15.
- Top switches: about 294.6 mm above the bed on one printer. This is the owner's own measurement: the distance from Z 0 (nozzle touching the middle of the bed) up to the switches, worked out from stock's homing values. Differs per printer. How far the gantry can go above the switches is not known.
- Travel: X -19..285, Y -7..273, Z max 310. Filament cutter near X 280.

## Known traps
- The new Klipper refuses the Hi's `[temperature_sensor mcu_temp]` (not supported on gd32f303xe). Leave it out.
- FIRMWARE_RESTART locks up the Hi until a power cycle.
- **K2:** Klipper runs on the second CPU core with `[gcode_arcs] resolution: 1.0`. Finer arcs caused "Timer too close".
