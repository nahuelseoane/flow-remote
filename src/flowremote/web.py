"""A remote control page for your phone, served on the home network.

There is no login: anyone on the same Wi-Fi can use it, like a real remote.
Don't expose the port to the internet.
"""

import asyncio
import ipaddress
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from androidtvremote2 import AndroidTVRemote, CannotConnect, ConnectionClosed, InvalidAuth
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pylgnetcast import LG_COMMAND

from flowremote import cli, lg
from flowremote.errors import FlowError

STATIC = Path(__file__).parent / "static"

# The only keys the page can press. POWER isn't here: it's a toggle, so it goes
# through set_power, which checks the state first.
BOX_KEYS = {
    "up": "DPAD_UP",
    "down": "DPAD_DOWN",
    "left": "DPAD_LEFT",
    "right": "DPAD_RIGHT",
    "ok": "DPAD_CENTER",
    "back": "BACK",
    "home": "HOME",
    "play-pause": "MEDIA_PLAY_PAUSE",
    "previous": "MEDIA_PREVIOUS",
    "next": "MEDIA_NEXT",
}
LG_KEYS = {
    "volume-up": LG_COMMAND.VOLUME_UP,
    "volume-down": LG_COMMAND.VOLUME_DOWN,
    "mute": LG_COMMAND.MUTE_TOGGLE,
}


class Controller:
    """Keeps one connection to the box, so each button press is quick."""

    def __init__(self):
        self.remote: AndroidTVRemote | None = None
        self.available = False
        self.connecting = asyncio.Lock()
        # One action at a time: two taps on a power button must not toggle twice.
        self.acting = asyncio.Lock()

    async def connect(self) -> AndroidTVRemote:
        async with self.connecting:
            if self.remote and self.available:
                return self.remote
            self.close()
            remote = cli.make_remote(cli.load_host())
            try:
                await asyncio.wait_for(remote.async_connect(), cli.CONNECT_TIMEOUT)
            except BaseException:
                remote.disconnect()
                raise
            remote.add_is_available_updated_callback(self._on_available)
            self.remote, self.available = remote, True
            return remote

    def _on_available(self, available: bool) -> None:
        self.available = available

    def close(self) -> None:
        if self.remote:
            self.remote.disconnect()
        self.remote, self.available = None, False

    async def do(self, command: str) -> str:
        async with self.acting:
            if command in LG_KEYS:
                if not lg_config().exists():
                    raise FlowError("The LG isn't paired. Run: flow pair-lg TV_IP")
                await asyncio.to_thread(lg.press, lg_config(), LG_KEYS[command])
                return ""
            remote = await self.connect()
            if command == "on":
                return await cli.set_power(remote, True)
            if command == "off":
                message = await cli.set_power(remote, False)
                if lg_config().exists():
                    message += " " + await asyncio.to_thread(lg.turn_off, lg_config())
                return message
            if command in cli.APPS:
                return await cli.open_app(remote, cli.APPS[command])
            if not remote.is_on:
                raise FlowError("The box is off.")
            remote.send_key_command(BOX_KEYS[command])
            return ""


COMMANDS = {"on", "off", *cli.APPS, *BOX_KEYS, *LG_KEYS}


def lg_config() -> Path:
    return cli.CONFIG_DIR / "lg.json"


def only_from_our_page(request: Request) -> None:
    """Stop other websites open in a browser at home from pressing buttons."""
    # Browsers don't let another site add this header without our permission.
    if request.headers.get("x-flow-remote") != "1":
        raise HTTPException(403, "Missing X-Flow-Remote header")
    # A site can point its own domain at this computer, so don't accept domains.
    host = urlsplit(f"//{request.headers.get('host', '')}").hostname or ""
    if host != "localhost":
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise HTTPException(403, "Open the remote by its IP address")


def create_app() -> FastAPI:
    controller = Controller()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        controller.close()

    app = FastAPI(title="flow-remote", lifespan=lifespan, docs_url=None, redoc_url=None)

    def failed(message: str) -> JSONResponse:
        return JSONResponse({"message": message}, status_code=502)

    @app.exception_handler(FlowError)
    async def flow_error(request: Request, error: FlowError):
        return failed(str(error))

    @app.exception_handler(InvalidAuth)
    async def not_paired(request: Request, error: InvalidAuth):
        return failed("The box rejected the pairing. Run flow pair again.")

    async def unreachable(request: Request, error: Exception):
        return failed("Couldn't reach the box. Is it plugged in?")

    for error in (CannotConnect, ConnectionClosed, TimeoutError):
        app.add_exception_handler(error, unreachable)

    @app.get("/api/state", dependencies=[Depends(only_from_our_page)])
    async def state():
        remote = await controller.connect()
        return {"on": remote.is_on, "lg": lg_config().exists()}

    @app.post("/api/{command}", dependencies=[Depends(only_from_our_page)])
    async def press(command: str):
        if command not in COMMANDS:
            raise HTTPException(404, "Unknown command")
        return {"message": await controller.do(command)}

    app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app


def own_ip(box: str) -> str:
    """This computer's address on the network it uses to reach the box."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((box, 9))  # UDP: picks a route, sends nothing
        return s.getsockname()[0]


def serve(port: int) -> None:
    box = cli.load_host()  # fail now, not on the first tap
    # Only the home network, not every network this computer is on (a VPN, say).
    host = own_ip(box)
    print(f"Open http://{host}:{port} on your phone. Press Ctrl+C to stop.")
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")
