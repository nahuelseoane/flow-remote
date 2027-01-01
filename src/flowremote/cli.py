"""Turn a Flow box (Android TV) on and off over the home network.

    flow pair 192.168.1.50   # once, with the box on
    flow off
    flow on
"""

import argparse
import asyncio
import json
from pathlib import Path

from androidtvremote2 import AndroidTVRemote, CannotConnect, ConnectionClosed, InvalidAuth

CONFIG_DIR = Path.home() / ".config" / "flow-remote"
CONNECT_TIMEOUT = 10  # seconds
POWER_ATTEMPTS = 6  # right after turning off, the box ignores presses for a while
CONFIRM_TIMEOUT = 5  # seconds to wait for the box to confirm each press


def make_remote(host: str) -> AndroidTVRemote:
    return AndroidTVRemote(
        "flow-remote", str(CONFIG_DIR / "cert.pem"), str(CONFIG_DIR / "key.pem"), host
    )


def load_host() -> str:
    config = CONFIG_DIR / "config.json"
    if not config.exists():
        raise SystemExit("Not paired yet. Run: flow pair BOX_IP")
    return json.loads(config.read_text())["host"]


async def pair(host: str) -> None:
    # The folder holds the key that controls the box, so keep it private.
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    remote = make_remote(host)
    await remote.async_generate_cert_if_missing()
    try:
        await remote.async_start_pairing()
        code = await asyncio.to_thread(input, "Code shown on the TV: ")
        await remote.async_finish_pairing(code.strip())
    finally:
        remote.disconnect()
    (CONFIG_DIR / "config.json").write_text(json.dumps({"host": host}))
    print("Paired.")


async def set_power(remote, turn_on: bool) -> None:
    word = "on" if turn_on else "off"
    if remote.is_on == turn_on:
        print(f"The box is already {word}.")
        return
    changed = asyncio.Event()
    remote.add_is_on_updated_callback(lambda is_on: is_on == turn_on and changed.set())
    # The box sometimes ignores a press, so try again. POWER is a toggle: only
    # press it again if the box hasn't confirmed the change.
    for _ in range(POWER_ATTEMPTS):
        remote.send_key_command("POWER")
        try:
            await asyncio.wait_for(changed.wait(), CONFIRM_TIMEOUT)
        except TimeoutError:
            continue
        print(f"The box is {word}.")
        return
    raise SystemExit(f"The box didn't confirm that it turned {word}.")


async def power(turn_on: bool) -> None:
    remote = make_remote(load_host())
    try:
        await asyncio.wait_for(remote.async_connect(), CONNECT_TIMEOUT)
        await set_power(remote, turn_on)
    finally:
        remote.disconnect()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="flow", description="Turn a Flow box on and off")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pair", help="Pair once, with the box on").add_argument("host")
    sub.add_parser("on", help="Turn the box on")
    sub.add_parser("off", help="Turn the box off")
    args = parser.parse_args(argv)
    try:
        asyncio.run(pair(args.host) if args.command == "pair" else power(args.command == "on"))
    except InvalidAuth:
        raise SystemExit("The box rejected the pairing. Run pair again and check the code.")
    except (CannotConnect, ConnectionClosed, TimeoutError):
        raise SystemExit("Couldn't reach the box. Check its IP and that it's plugged in.")


if __name__ == "__main__":
    main()
