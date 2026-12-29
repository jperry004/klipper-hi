# Creality Hi hardware facts

Read from one Hi's config and `klippy.log` unless marked **K2**. Anything marked K2 is unproven on the Hi.

## Boards
| Board | Port | Chip | Firmware |
|---|---|---|---|
| mcu | /dev/ttyS2 | gd32f303xe | `cf1eac2d-dirty-20250210_192534-ubuntu` |
| nozzle_mcu | /dev/ttyS3 | gd32f303xb | `23f337b2` |
| bed_mcu | /dev/ttyS4 | gd32e230x8 | `54872883-dirty-20240605_163644-longer-virtual-machine` |

- This is the only board firmware klipper-hi was tested with. The installer reads the versions from stock's `klippy.log` and refuses others (`TESTED_BOARDS` in `install/hi_switch.py`).
- All at 230400 baud. Also `[mcu rpi]` at /tmp/klipper_host_mcu.
- Computer: Allwinner T113, 2 cores, Python 3.9.12, glibc 2.29.
- Every command each board supports was read from a Hi (the development repo's `board_lists/`).
- Stock Klipper branched from mainline `9b60daf6` (Dec 2022).

## X/Y motors
- Normal step/dir. X: PB10 / !PB9. Y: PB8 / PB7. Enable !PA11 (shared with Z).
- RS-485 on /dev/ttyS5, 230400: wake-up, stall mode, settings, faults. Addresses: X 0x81, Y 0x82.
- Stall pins: X PA8, Y PA6. **Not the home switches.** Stock most likely uses them to notice a motor fault.
- Stock sets both motors to stall mode 1 before homing and mode 2 after.
- Electrical values: X R 0.6, L 0.001, Ke 0.101859. Y R 0.78, L 0.0014, Ke 0.098676.
- **After a power-on the motors run on other settings than stock prints with.** Stock corrects 19 of them at its first start after every power-on (Hi log: the same 19 in all 21 logged starts, on 5 printers). It writes them to the motors' working memory only (function `06 01`), so they are gone at the next power-off. A restart of Klipper or of the boards doesn't lose them. `hi_motor` does the same at every wake: it reads each of them and writes only those that differ (`HI_MOTOR_SETTINGS` shows them). Byte for byte the same as stock on the fake Hi; not yet tried on a printer after a power-on.

  | Motor | Setting | Meaning (K2 docs) | After power-on | Stock writes | Bytes |
  |---|---|---|---|---|---|
  | X, Y | `0x46` | position loop kp | 300 | 100 | `0000c842` |
  | X | `0x56` | speed loop kp | 0.035 | 0.085 | `7b14ae3d` |
  | Y | `0x56` | speed loop kp | 0.035 | 0.065 | `b81e853d` |
  | X, Y | `0x57` | speed loop ki | 15 | 50 | `00004842` |
  | X, Y | `0x66` | current loop kp | 2.5 | 2 | `00000040` |
  | X, Y | `0x6f` | current loop, FAL a | 1.3 | 1.2 | `9a99993f` |
  | X, Y | `0x74` | observer b0k | 1 | 10 | `00002041` |
  | X, Y | `0xad` | protection on | 255 | 1 | `0100` |
  | X, Y | `0xbb` | position error that counts as a fault, rad | 0.1 | 0.3 | `9a99993e` |
  | Y | `0x29` | resistance R | 0.6 | 0.78 | `14ae473f` |
  | Y | `0x2a` | inductance L | 0.001 | 0.0014 | `3480b73a` |
  | Y | `0x2b` | Ke | 0.101859 | 0.098676 | `a516ca3d` |

- Fault reply seen in a Hi log: `f7 81 0b 02 0c 00 01 00 ...`. Decoded with the K2 notes: bit 8, position tracking error.
- **K2:** live current and temperature reads use function 08.
- **K2:** parameter 0x5e (speed loop FAL) can knock the motors off the bus until a power cycle.

## CFS box (Creality's 4-spool box)
From one Hi's stock log with a box, firmware 1.2.2 (`hi_data/log_excerpts/cfs_change.txt`), and `hi_data/config/box.cfg`. The frames are in `docs/CFS_WORK_PACKAGE.md` section 5.
- On the motors' RS-485 line, `/dev/ttyS5`, at address `01`. Same frame and checksum as the motors. A reply to an unload can take 10.7 s, and nothing else may talk meanwhile.
- The box forgets its address when its power goes off. Finding it again (`0b`, `a0` to `a3`) is not in our log: it follows gitstonelabs/creality-cfs-klipper, which read the Hi's own `auto_addr_wrapper.py`.
- The head's filament sensor is `!nozzle_mcu:PB15`, the cutter's switch `!nozzle_mcu:PB1`.
- Cutter: approach X 240 Y 130, push to `cut_pos_x` (stock measured and saved 279.60 on one Hi, at most 280) at 15000 mm/min. Chute X -18.5 Y 130, wiper X 0 to -5, way round over Y 261.
- Unload: 15 mm back at 6 mm/s before the box pulls. Flush at 6 mm/s at 250 C, `(flush volume + 183) / 2.4` mm: 144.17 mm to another colour, 101.25 mm for a first load.
- **K2:** the extruder moves after the head's sensor sees filament (5 mm at 1 mm/s, then 9 mm at 3 mm/s). The Hi log only shows the gaps, 4.2 and 4.5 s.
- Not known yet: how far past the switch the cutter must go, the buffer codes `01` and `02`, what the box reports when a spool runs empty, other box firmware.

## X/Y home switches
X and Y home with switches, not by motor stall.
- X: switch on nozzle_mcu PB0. The nozzle board passes it on through PA15 (`io_remap`) to the main board's !PC7. Homes to -19 at 30 mm/s, no retract.
- Y: switch on ^PB13. Homes to -7 at 100 mm/s, 10 mm retract, then 20 mm/s.
- The probe uses PA15 and PC7 too, so on stock, homing X and probing must take turns. Our config reads the X switch directly on nozzle_mcu PB0 instead, so only the probe uses PA15 and PC7. Works on a real Hi.
- With the X switch on one board and the X motor on another, Klipper stops homing if either board is 25 ms late. The Hi's computer missed that in 1 of the first 4 X homings. `hi_motor` raises it to 100 ms.

## Z and probe
- Z and Z1: PB4/PA5 and PB6/PB5, tmc2208. Top switches: PB15 and PB14.
- Nozzle sensor on nozzle_mcu PB13/PB14. Swap pins !PC7 and nozzle_mcu:PA15.
- Sensor on a real Hi: 10 touches within 0.0075 mm, cold. Start it only when the nozzle hangs still. Started while the nozzle still rests on the bed, it takes lifting off for the next touch. With the nozzle at 140 C it sometimes feels a touch in the air just as the nozzle starts down again (2 of 13 touches, both after a 2 mm lift). Stock guards against that too: its `ZHOME` feels twice and goes on down if the two don't agree, and it slows the nozzle fan to 65% (`prth_min_fans`, read as such, not proven).
- Plastic on the tip (measured on a Hi): after only the wiper at the chute, touches on one spot went down from 0.0 to -0.41 mm while they pressed the drop flat, over about 30 touches. After stock's cleaning on the pad: within 0.03 mm, and 0.005 mm once the nozzle is warmed through. The bed was then 304.76 mm under the top switches, close to stock's own 304.68.
- The cleaning pad behind the plate (Hi file, `[nozzle_clear]`, felt on the same printer): hard from X 98 to 133 at Y 266, 1.5 mm lower than the plate. The brush at X 148 to 162 stands about as high as the plate.
- The touch itself presses 0.023 mm at 5 mm/s (touches at 2.5, 5 and 10 mm/s).
- The nozzle gets longer while it heats: 0.20 mm from 26 to 300 C (Hi file, `prth_tmp_comp`). `START_PRINT` corrects Z for the difference between the touch and the print (`HI_Z_NOZZLE_TEMP`).
- Top switches: 304.18 mm above the bed on one Hi, felt with the nozzle sensor. Differs per printer and per bed plate. How far the gantry can go above the switches is not known.
- Stock's own height (`zmax` in `real_zmax.json`, `z_max` in its log) starts 10 mm **below** the switches (`z_align.py`, `cmd_ZDOWN`): 294.68 on that same Hi.
- The two top switches are not equally high. Stock's levelling saves how much higher each side must go after them in `stepper_adjustment.json`, and stock does that move after every Z homing (`z_tilt.py`, `ADJUST_STEPPERS`): 0.32 to 0.55 mm on the printers measured. `stepper_z` is the left side.
- Travel: X -19..285, Y -7..273, Z max 310. Filament cutter near X 280.

## Known traps
- The new Klipper refuses the Hi's `[temperature_sensor mcu_temp]` (not supported on gd32f303xe). Leave it out.
- Klipper's own FIRMWARE_RESTART resets the boards, and then they wait for Creality's `mcu_util`: the Hi is locked up until a power cycle. Ours restarts the boards with `mcu_util` instead (`hi_restart.py`).
- The Hi's Moonraker follows links, so a link in its config folder is not enough: the settings must really be there, or Fluidd shows a warning.
- **K2:** Klipper runs on the second CPU core with `[gcode_arcs] resolution: 1.0`. Finer arcs caused "Timer too close".
