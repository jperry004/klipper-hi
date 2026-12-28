# klipper-hi

Mainline Klipper for the Creality Hi.

> **Not ready for other people's printers yet.** It is an early, experimental project. It printed its first two small parts on one real Hi on 2026-12-27, and that is all it has done so far. What is left: [docs/HANDOVER.md](docs/HANDOVER.md). A mistake here can drive the nozzle into the bed or lock up the printer. Use at your own risk.

- [SPEC.md](SPEC.md): what we are building, and how the work is split
- [HARDWARE.md](HARDWARE.md): boards, pins and motor details
- [INTERFACES.md](INTERFACES.md): how the parts talk to each other
- [AGENTS.md](AGENTS.md): rules for anyone, or any AI agent, working on this
- `klipper/`: Klipper `v0.14.0`, without its board firmware. Only change so far: board resets are blocked, because they lock up the Hi.

Not affiliated with Creality or the Klipper project. Creality's closed files are not included and will not be.

Built on [Klipper](https://github.com/Klipper3d/klipper), [K2-OpenKlipper](https://github.com/grant0013/K2-OpenKlipper) and [k2-vanilla](https://github.com/night-gnida/k2-vanilla-public). Licence: GPL-3.
