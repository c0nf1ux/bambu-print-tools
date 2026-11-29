# bambu-print-tools

A small CLI toolkit for Bambu Lab printer automation and OpenSCAD/STL
sanity checks. Built specifically to **not** be an MCP server. See
`DECISIONS.md` for the reasoning and the real bugs this caught along the
way.

## Why no MCP

Every command here is a short-lived process: connect, do one thing, exit.
There's no daemon sitting in RAM between calls, and no persistent token
overhead for a tool-use loop to carry around. If you're running Claude
Code (or anything else) on modest hardware, this gets you the same
capability an MCP integration like `bambu-mcp` would (an agent that can
check print status or start a print as part of a normal shell command)
without the standing cost. Point a CLI-executing agent at this package
the same way you'd point it at `git` or `curl`.

If you want a persistent dashboard/UI instead of CLI calls, look at
[Bambuddy](https://printer-hub.ru/en/posts/bambuddy-self-hosted-bambu-lab).
It's self-hosted, not MCP either, but it is a standing service, which is a
different tradeoff than everything in this repo.

## What's here

- **`ftp_client`**: upload a sliced file to the printer over implicit
  FTPS, the same mechanism the official slicer's "Send" button uses.
- **`mqtt_client`**: subscribe to live print status (temps, progress,
  fault codes) and start a print that's already on the printer's
  storage, over MQTTS.
- **`slicer`**: resolve an OrcaSlicer preset's full `inherits` chain by
  hand. The OrcaSlicer CLI does **not** reliably do this itself for
  `--load-settings`/`--load-filaments`. It silently falls back to bare
  program defaults for any key the top-level preset file doesn't state
  outright. This caused a real failed print: a 135mm PLA part sliced at
  35°C with no brim instead of the inherited 220°C/textured-PEI settings,
  peeled off the plate and spaghetti'd mid-print.
- **`mesh_check`**: bed-fit, watertightness, true-fusion (a CSG `union()`
  can produce two touching-but-disjoint watertight shells that both
  individually pass a watertight check), and point-containment checks
  (catches a tunnel cut straight through a wall, which a watertight check
  alone cannot see). Plus three printability heuristics: overhangs,
  bridges, and wall thickness (the same ray-cast technique as
  [print-scale-guard](https://github.com/c0nf1ux/print-scale-guard),
  shared rather than duplicated). These are static-geometry checks, not a
  physics simulator, and they exclude whatever's resting on the model's
  own lowest point by default since the build plate supports that
  regardless of angle. See `DECISIONS.md`.
- **`license_check`**: check the real redistribution license on a sourced
  model before printing or reusing it. "Free to download" and "licensed
  for redistribution" are different questions on every one of these
  platforms.

None of this replaces actually looking at a render. Pair it with:

```bash
openscad -o preview.png --imgsize=1000,700 --render model.scad
```

and read the PNG. Numeric checks alone have missed real bugs (overlapping
geometry, a cavity with no real depth) that were obvious on sight.

## Setup

```bash
pip install -e .
```

Printer config (per project, gitignored, never commit real credentials):

```json
{
  "ip": "192.168.0.54",
  "access_code": "XXXXXXXX",
  "ftp_port": 990,
  "mqtt_port": 8883,
  "serial": "XXXXXXXXXXXXXXX"
}
```

Get the IP and Access Code from the printer's **Settings → Network**
screen (**Developer Mode** must be on in **Settings → General** first.
This runs alongside cloud/Handy, it doesn't disable them). The serial is
on the same screen or the printer's physical label.

## Usage

```bash
python -m bambu_print_tools send config.json print-ready/model.gcode.3mf
python -m bambu_print_tools list config.json
python -m bambu_print_tools monitor config.json --seconds 60
python -m bambu_print_tools start-print config.json model.gcode.3mf
python -m bambu_print_tools check-license "https://www.myminifactory.com/object/..."
```

`monitor` waits up to 10 seconds for the printer to acknowledge the
connection and exits with an error if it doesn't. The printer's reports can
be partial, so a line may carry only some of the fields.

### What's verified about `start-print`

On 2026-11-29 a real A1 mini, in LAN mode with Developer Mode on, accepted
the `project_file` command built by
`mqtt_client.build_start_print_payload`: it replied `result: success`, went
from `PREPARE` to `RUNNING`, and began printing the file uploaded with
`send`.

The limits of that test:

- The command was sent with `mqtt_client.start_print` from a script that
  read the printer's reply. The `start-print` subcommand itself hasn't been
  run against hardware, and it doesn't read the reply, so confirm with
  `monitor` that the print started.
- It ran without the AMS. `--use-ams` is untested.
- No other printer model has been tried.

The payload is the minimal shape captured from OrcaSlicer's own debug log,
and that capture was truncated. If your printer rejects or ignores it,
re-capture the full command from a slicer's debug log while it starts a
real print and extend the function. Try a cheap or disposable file first.

### License checking: platform support changes over time

Each result reports three answers, not just a license name: **commercial
use**, **modify/resize**, and **share-alike**. A Non-Commercial (NC) or
No-Derivatives (ND) license is never reported as usable for a product, and
a license the tool does not recognise comes back "unknown", never "yes".

| Platform | How it is read | Token needed |
|---|---|---|
| Printables | public GraphQL API (the model pages are Cloudflare-blocked, the API is not) | no |
| Thingiverse | license URL in the page's schema.org JSON-LD; official API if `THINGIVERSE_TOKEN` is set | no |
| MyMiniFactory | creativecommons.org link in the page HTML | no |
| MakerWorld | blocked by Cloudflare as of 2026-10-28 | n/a |
| Cults3D | blocked by Cloudflare | n/a |

Printables and Thingiverse support was added **2026-11-20**, verified
against live models. Opt-in live tests: `RUN_NETWORK_TESTS=1 pytest`.

History: confirmed by direct testing on **2026-09-07**: MakerWorld and
MyMiniFactory served real license data to a plain browser-UA request, no
Cloudflare challenge. Re-tested on **2026-10-28** while building this
package: **MakerWorld now returns the same Cloudflare "Just a moment" JS
challenge as Printables/Cults3D**, confirmed with both `curl` and this
package's own `requests`-based client. This is a real site-side change,
not a bug in this code. MyMiniFactory still returned a normal 200 as of
the same date. Treat the per-platform support list in `license_check.py`'s
docstring as a point-in-time claim, not a guarantee. If a platform that
used to work starts returning "blocked," that's most likely them, not you.

### Low-RAM mode for sculpted models

Measured 2026-11-20 on an 8 GB machine: everything routine here (an OpenSCAD
module, slicing, FTP, license lookups) peaks under ~110 MB, with OrcaSlicer
the biggest at ~320 MB. The only thing that blows the budget is loading a
sculpted miniature: `trimesh.load` costs about 12x the file size (a 97 MB,
2.0M-face STL peaked at 1.17 GB).

`check_module` now streams any binary STL over 100k triangles instead of
loading it whole (`stl_stream.py`):

| Model | Faces | Full load | Now | Volume error |
|---|---|---|---|---|
| Flesh Golem | 718k | 479 MB | 170 MB | -0.3% |
| Jersey Devil | 1.18M | 726 MB | 203 MB | -0.7% |
| Wendigo (CC0) | 2.0M | 1169 MB | 253 MB | n/a |

Bed fit, volume, area and the new `min_height_mm` wrong-units check use exact
bounds streamed from disk. Overhang, bridge and wall-thickness checks run on a
reduced proxy mesh (resolution reported as `proxy_cell_mm`, about 0.3 mm). The
proxy cannot answer watertight or true-fusion questions, so `watertight` is
`None` in that mode; pass `max_faces=None` to force a full load.

## Development

```bash
pip install -e ".[dev]"
pytest tests/
```

Tests use self-authored fixtures: synthetic OrcaSlicer preset JSON with a
real `inherits` chain, generated trimesh primitives. No mocked network
calls and no third-party model files. There's no fake printer worth
testing against, so most FTP/MQTT device I/O is verified by hand against a
real one. `monitor` has two tests: one runs everywhere against a local TLS
server that never acknowledges the connection, and one reads status from a
real printer when you set `BAMBU_PRINTER_CONFIG` to your config file.

## License

MIT.
