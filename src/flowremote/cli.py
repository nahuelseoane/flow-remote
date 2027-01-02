"""Control a Flow box (Android TV), and turn off its LG TV, over the home network.

    flow pair 192.168.1.50   # once, with the box on
    flow pair-lg 192.168.1.60   # optional, once, with the LG on
    flow off
    flow on
    flow youtube
    flow netflix
    flow ok
    flow web   # a remote control page for your phone
"""

import argparse
import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from androidtvremote2 import AndroidTVRemote, CannotConnect, ConnectionClosed, InvalidAuth

from flowremote import lg
from flowremote.errors import FlowError

CONFIG_DIR = Path.home() / ".config" / "flow-remote"
CONNECT_TIMEOUT = 10  # seconds
POWER_ATTEMPTS = 6  # right after turning off, the box ignores presses for a while
CONFIRM_TIMEOUT = 5  # seconds to wait for the box to confirm each press


@dataclass(frozen=True)
class App:
    title: str
    package: str  # the name the box reports
    link: str  # the box refuses to open apps by name


APPS = {
    "youtube": App("YouTube", "com.google.android.youtube.tv", "https://www.youtube.com"),
    "netflix": App("Netflix", "com.netflix.ninja", "https://www.netflix.com/title"),
}
APP_REPORT_TIMEOUT = 2  # seconds to wait for the box to say which app is open
APP_TIMEOUT = 15  # seconds to wait for an app to open
KEY_DELAY = 0.5  # seconds to let a key press go out before disconnecting


def make_remote(host: str) -> AndroidTVRemote:
    return AndroidTVRemote(
        "flow-remote", str(CONFIG_DIR / "cert.pem"), str(CONFIG_DIR / "key.pem"), host
    )


def load_host() -> str:
    config = CONFIG_DIR / "config.json"
    if not config.exists():
        raise FlowError("Not paired yet. Run: flow pair BOX_IP")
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


async def set_power(remote, turn_on: bool) -> str:
    word = "on" if turn_on else "off"
    if remote.is_on == turn_on:
        return f"The box is already {word}."
    changed = asyncio.Event()

    def on_power(is_on: bool) -> None:
        if is_on == turn_on:
            changed.set()

    remote.add_is_on_updated_callback(on_power)
    # The box sometimes ignores a press, so try again. POWER is a toggle: only
    # press it again if the box hasn't confirmed the change.
    try:
        for _ in range(POWER_ATTEMPTS):
            remote.send_key_command("POWER")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(changed.wait(), CONFIRM_TIMEOUT)
                return f"The box is {word}."
    finally:
        remote.remove_is_on_updated_callback(on_power)
    raise FlowError(f"The box didn't confirm that it turned {word}.")


async def open_app(remote, app: App) -> str:
    if not remote.is_on:
        raise FlowError("The box is off. Run: flow on")
    reported, opened = asyncio.Event(), asyncio.Event()

    def on_app(package: str) -> None:
        reported.set()
        if package == app.package:
            opened.set()

    remote.add_current_app_updated_callback(on_app)
    try:
        # The box reports its current app just after connecting. Wait for it, so
        # we don't reopen an app while something is playing.
        if not remote.current_app:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(reported.wait(), APP_REPORT_TIMEOUT)
        if remote.current_app != app.package:
            remote.send_launch_app_command(app.link)
            try:
                await asyncio.wait_for(opened.wait(), APP_TIMEOUT)
            except TimeoutError:
                raise FlowError(f"The box didn't confirm that {app.title} opened.")
    finally:
        remote.remove_current_app_updated_callback(on_app)
    return f"{app.title} is open."


async def press_ok(remote) -> str:
    if not remote.is_on:
        raise FlowError("The box is off. Run: flow on")
    remote.send_key_command("DPAD_CENTER")
    await asyncio.sleep(KEY_DELAY)
    # The box doesn't report what a key press did, so don't claim more than this.
    return "OK sent."


async def run(action: Callable[[AndroidTVRemote], Awaitable[str]]) -> None:
    """Connect to the paired box, run one action, print its result and disconnect."""
    remote = make_remote(load_host())
    try:
        await asyncio.wait_for(remote.async_connect(), CONNECT_TIMEOUT)
        print(await action(remote))
    finally:
        remote.disconnect()


async def turn_off() -> None:
    """Turn off the box and then the LG, if it's paired."""
    await run(lambda remote: set_power(remote, False))
    config = CONFIG_DIR / "lg.json"
    if config.exists():
        print(await asyncio.to_thread(lg.turn_off, config))


def serve(port: int) -> None:
    # Imported here so the other commands don't wait for the web libraries.
    from flowremote import web

    web.serve(port)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="flow", description="Control a Flow box")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pair", help="Pair once, with the box on").add_argument("host")
    sub.add_parser("pair-lg", help="Pair an LG TV once, with the TV on").add_argument("host")
    sub.add_parser("on", help="Turn the box on")
    sub.add_parser("off", help="Turn the box off, and the LG if it's paired")
    for name, app in APPS.items():
        sub.add_parser(name, help=f"Open {app.title} on the box")
    sub.add_parser("ok", help="Press OK, e.g. to choose the highlighted YouTube account")
    web = sub.add_parser("web", help="Serve a remote control page for your phone")
    web.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    actions = {
        "pair": lambda: pair(args.host),
        "pair-lg": lambda: asyncio.to_thread(lg.pair, args.host, CONFIG_DIR / "lg.json"),
        "on": lambda: run(lambda remote: set_power(remote, True)),
        "off": turn_off,
        "ok": lambda: run(press_ok),
    }
    if args.command in APPS:
        actions[args.command] = lambda: run(lambda remote: open_app(remote, APPS[args.command]))
    try:
        if args.command == "web":
            serve(args.port)
        else:
            asyncio.run(actions[args.command]())
    except FlowError as error:
        raise SystemExit(str(error))
    except InvalidAuth:
        raise SystemExit("The box rejected the pairing. Run pair again and check the code.")
    except (CannotConnect, ConnectionClosed, TimeoutError):
        raise SystemExit("Couldn't reach the box. Check its IP and that it's plugged in.")


if __name__ == "__main__":
    main()
