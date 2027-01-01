# flow-remote

Turn a Flow TV box on and off, and open YouTube on it, from the terminal, over
the home network.

Flow boxes that run Android TV accept the same remote control protocol as the
Google TV phone app. This is a small command-line tool for it, built on
[androidtvremote2](https://github.com/tronikos/androidtvremote2).

```console
$ flow off
The box is off.
$ flow on
The box is on.
$ flow on
The box is already on.
$ flow youtube
YouTube is open.
$ flow ok
OK sent.
```

`flow ok` presses the remote's OK button. It's useful when YouTube asks which
account to use: it chooses the highlighted one.

## Setup

With [uv](https://docs.astral.sh/uv/) and Python 3.12:

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e ".[dev]"
```

Find the box's IP address in your router's list of devices. Then pair once,
with the box and the TV on, and type the code shown on the screen:

```bash
flow pair 192.168.1.50
```

The pairing key is saved in `~/.config/flow-remote`. It can control your box,
so don't share it. If the box's IP address changes, pair again.

### LG TV (optional)

`flow off` can also turn off an LG NetCast TV (2012-2013 models). Pair once,
with the TV on, and type the key it shows:

```bash
flow pair-lg 192.168.1.60
```

To turn the TV on with `flow on`, enable Simplink and its automatic power
option on the LG, and HDMI-CEC on the box.

## Design notes

- **The box only has a power toggle.** `flow` reads the current state first and
  presses the button only if needed, so running `flow off` twice never turns
  the box back on.
- **It waits for confirmation.** A command succeeds only when the box reports
  its new state, or that YouTube is the app on screen.
  `flow ok` is the exception: the box doesn't report what a key press did.
- **It retries safely.** On the real box, a power press is sometimes ignored
  right after turning off. `flow` presses again only if the box hasn't
  confirmed the change after 5 seconds.
- **Tests use a fake box**, so they run offline.

## Limitations

- It can turn off an LG NetCast TV, but not turn it on: that depends on
  HDMI-CEC. Newer LG TVs (webOS) use a different protocol.
- Tested with one Flow box. `flow on` has only been tested after short periods
  off.

## Running tests

```bash
pytest
```
