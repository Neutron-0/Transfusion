# Credits and Inspirations

Transfusion is released under the [MIT License](LICENSE). Bundled third-party code, fonts, and upstream test inputs keep their own terms in [THIRD_PARTY.md](THIRD_PARTY.md).

## Project Ancestry & Code Attribution

- **Mnemo (`Neutron-0/mnemo`)**: The direct repository foundation (`d228b6f` through `5bc57cf`), including the seven-language translation pipeline, verification/shrinking engine, statistical benchmarking, `--agent` / MCP contract, and offline Pixelmatch demonstration.
- **`nazeeh111/blood-anything`**: Shares common ancestry with the Mnemo codebase (145 common paths inspected at `4092086`).
- **Transfusion Overhaul**: Native Windows execution (`process.py`, `command.py`, `core.py`, `port.mjs`, `bin/transfusion.cmd`), Windows CI matrix, Transfusion rebranding & legacy `.mnemo` migration (`transfusion migrate`), Rust iterator extensions (`skip`/`take`/`product`), and loopback HTTP differential comparison (`http_compare.py`).

## Design & Engineering Inspirations

The following projects were studied independently during the Transfusion overhaul and are credited for architectural and presentation inspiration (without copying proprietary media or unverified claims):

- **[Anomaly Blood](https://github.com/anomalyco/blood)** (MIT): Target language, compiler (`blood 0.0.25`), and visual/documentation clarity. The official Blood introduction video (`https://github.com/user-attachments/assets/57507bdd-90f0-4909-9957-9301376fa681`) embedded remotely in `README.md` is an upstream asset hosted by Anomaly Blood; Transfusion does not own, modify, or mirror it.
- **[cinderflaer/rust2blood](https://github.com/cinderflaer/rust2blood)** (MIT): Inspiration for visible TODO stubs, Rust iterator fusion adapters/terminals (`skip`, `take`, `product`), and small-integer boundary probe schedules.
- **[cmdr-chara/blood-anything](https://github.com/cmdr-chara/blood-anything/tree/determination)**: Inspiration for loopback HTTP differential comparison (`http_compare.py`) and concise demonstration storytelling.
