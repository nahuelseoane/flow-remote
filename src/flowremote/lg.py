"""Turn off an LG NetCast TV (2012-2013 models), or press its keys, over the home network.

Turning it on isn't here: these TVs leave the network when they're off. The Flow box
wakes the TV through HDMI-CEC (Simplink) instead.
"""

import contextlib
import json
import socket
import time
from pathlib import Path

from pylgnetcast import LG_COMMAND, AccessTokenError, LgNetCastClient, SessionIdError

from flowremote.errors import FlowError

PORT = 8080
CONNECT_TIMEOUT = 2  # seconds
OFF_TIMEOUT = 20  # seconds to wait for the TV to leave the network
POLL_DELAY = 1  # seconds between checks


def is_reachable(host: str) -> bool:
    try:
        with socket.create_connection((host, PORT), CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def pair(host: str, config: Path) -> None:
    try:
        # Connecting without a key makes the TV show it on the screen.
        with contextlib.suppress(AccessTokenError), LgNetCastClient(host, None):
            pass
        key = input("Key shown on the LG: ").strip()
        with LgNetCastClient(host, key):
            pass
    except SessionIdError:
        raise FlowError("The LG rejected the key. Run pair-lg again and check it.")
    except OSError:
        raise FlowError("Couldn't reach the LG. Check its IP and that it's on.")
    # The key controls the TV, so keep the file private from the start.
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    config.touch(mode=0o600)
    config.write_text(json.dumps({"host": host, "key": key}))
    print("LG paired.")


def press(config: Path, command: int) -> None:
    """Press one key, such as LG_COMMAND.VOLUME_UP."""
    saved = json.loads(config.read_text())
    try:
        with LgNetCastClient(saved["host"], saved["key"]) as tv:
            tv.send_command(command)
    except SessionIdError:
        raise FlowError("The LG rejected the saved key. Run: flow pair-lg TV_IP")
    except OSError:
        raise FlowError("Couldn't reach the LG. Is it on?")


def turn_off(config: Path) -> str:
    saved = json.loads(config.read_text())
    host = saved["host"]
    # POWER is a toggle, so never press it unless the TV is there.
    if not is_reachable(host):
        return "The LG is already off, or not on the network."
    try:
        with LgNetCastClient(host, saved["key"]) as tv:
            # The TV may drop the connection while it turns off.
            with contextlib.suppress(OSError):
                tv.send_command(LG_COMMAND.POWER)
    except SessionIdError:
        raise FlowError("The LG rejected the saved key. Run: flow pair-lg TV_IP")
    except OSError:
        raise FlowError("The LG stopped answering before it could be turned off.")
    deadline = time.monotonic() + OFF_TIMEOUT
    while time.monotonic() < deadline:
        if not is_reachable(host):
            return "The LG is off."
        time.sleep(POLL_DELAY)
    raise FlowError("The LG didn't confirm that it turned off.")
