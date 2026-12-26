# Brief: Agent 7, Board command-list reader (new)

You are agent 7 on klipper-hi (mainline Klipper for the Creality Hi). SPEC section 5 calls the boards' command lists the go/no-go, and nobody owned the script that reads them. You build it. The owner runs it on a printer; you never do.

- **Branch:** `agent-7-board-reader`
- **You own only:** `tools/read_boards/` and `tests/test_read_boards*.py`
- **Do not touch:** `klipper/`, `fake_hi/`, `config/`, `install/`, any `hi_*` module.

## Build
1. `tools/read_boards/read_boards.py`: for each board (`/dev/ttyS2` mcu, `/dev/ttyS3` nozzle_mcu, `/dev/ttyS4` bed_mcu, all 230400, and `/tmp/klipper_host_mcu` rpi; Hi file), open the port and ask only `identify` until the whole data dictionary is read, plus `get_config` and `get_clock`. Save each dictionary as `<board>.json` (the JSON exactly as the board sent it, decompressed) into a folder the owner names, default `private/hi_dicts/`.
2. **Read only.** Send nothing but `identify`, `get_config`, `get_clock` (and `get_uptime` if useful). Never `allocate_oids`, `finalize_config`, any `config_*`, `reset`, `config_reset`, `emergency_stop`, `clear_shutdown` or a flash command. Build the allowed list into the code and refuse anything else, with a test that proves it.
3. A plain step list for the owner: stop stock Klipper on an idle printer (how depends on its start script, see agent 5's brief), run the script with the Hi's own Python 3.9.12, start nothing, power cycle afterwards. The script must not need anything installed on the printer: use Klipper's `msgproto.py` from this repo (or a copy beside the script) and pyserial only if the Hi has it, otherwise raw `os.open` + `termios`.
4. `tools/read_boards/compare.py`: given the folder of real dictionaries, list for each board which commands and responses the new Klipper and the `hi_*` modules use that the board lacks, and which formats differ. This is SPEC section 7 check 1.

## Test it without a printer
Agent 1's fake boards answer `identify` from a dictionary, so your tests can run the script against `fake_hi` (`fakehi.board.FakeBoard` on a pseudo-terminal) and check the saved JSON is byte-identical to `fake_hi/dicts/<board>.json`. Also test that a refused command is never written to the port.

## What to expect
The Hi's boards report 117 (mcu), 113 (nozzle_mcu), 94 (bed_mcu) and 104 (rpi) commands, and old firmware (Hi log, 2022 to 2025 builds). Expect Creality's own commands, at least `config_z_align`, `query_z_align`, `z_align_status`, `query_ioRemap` and prtouch ones, and maybe `query_gpio_status`.

## Done when
On the fake: all four dictionaries are read and saved byte-identical, nothing but the allowed commands is ever sent (shown in the fake's traffic record), and `compare.py` lists differences between two dictionaries. On the printer (owner): the four files exist in `private/hi_dicts/`, and `python3 fake_hi/run.py --dicts private/hi_dicts ...` uses them.

## Before you start
Same rules as every brief: read `AGENTS.md`, `SPEC.md`, `HARDWARE.md`, `INTERFACES.md`; never touch a printer; no reset or flash; public repo (real dictionaries stay in `private/` until the owner decides they're safe to commit); Python 3.9.12; every Hi value says where it came from; open a pull request to `main` and don't merge it.
