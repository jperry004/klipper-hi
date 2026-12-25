# Rules for agents

Read this, then `SPEC.md`, `HARDWARE.md` and `INTERFACES.md`. You will be told which agent you are (1 to 5, or the joining agent). Section 6 of the spec says what you build, which files you own and when you are done.

## Never
- Touch a printer. The owner does that.
- Send a board reset, flash a board, or send motor function `07`, or any motor save or calibrate command.
- Edit another agent's files, or `klipper/` outside your own `hi_*` files. Ask for the change instead.
- Copy a K2 value because the Hi value is missing. Stop and ask.
- Commit private data. **This repo is public.** No Creality closed files (`.so`), raw logs, backups, serial numbers, IP addresses, passwords or customer gcode. Real files go in `private/`, which git ignores. Tests use small cleaned samples.

## Working
- Branch: `agent-1-fake-hi`, `agent-2-motors`, `agent-3-probe`, `agent-4-config`, `agent-5-switch`. Open a pull request to `main` when done. Don't merge it.
- Our Klipper modules go in `klipper/klippy/extras/hi_*.py`. Tests go in `tests/test_<your part>*.py`.
- The Hi runs Python 3.9.12. Don't use newer Python features.
- Every value about the Hi gets a comment saying where it came from: Hi file, Hi log, or K2 code.
- Keep the copyright and licence notice on code taken from another project.
- Keep it simple. Build only what the spec asks for.

## Tests
    pip install cffi greenlet jinja2 pyserial
    python3 -m unittest discover tests

"Done" means these pass and you show the output. Say what you could not test.
