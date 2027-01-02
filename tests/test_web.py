"""The web remote, with a fake box and a fake LG."""

import json
import re

import pytest
from androidtvremote2 import CannotConnect, ConnectionClosed
from fastapi.testclient import TestClient
from pylgnetcast import LG_COMMAND

from flowremote import cli, lg, web
from test_cli import FakeBox, use  # noqa: F401
from test_lg import FakeLG

OURS = {"X-Flow-Remote": "1"}


class WebBox(FakeBox):
    """Connects more than once, and only POWER changes its state."""

    connections = 0

    async def async_connect(self):
        await super().async_connect()
        self.connections += 1

    def add_is_available_updated_callback(self, callback):
        self.set_available = callback

    def send_key_command(self, key):
        if key == "POWER":
            super().send_key_command(key)
        else:
            self.keys.append(key)


@pytest.fixture
def start(use, monkeypatch):  # noqa: F811
    clients = []

    def install(box, tv=None):
        use(box)
        if tv:
            (cli.CONFIG_DIR / "lg.json").write_text(json.dumps({"host": "1.2.3.5", "key": "123456"}))
            monkeypatch.setattr(lg, "LgNetCastClient", tv.client)
            monkeypatch.setattr(lg, "is_reachable", lambda host: tv.is_on)
            monkeypatch.setattr(lg, "OFF_TIMEOUT", 0.02)
            monkeypatch.setattr(lg, "POLL_DELAY", 0.01)
        client = TestClient(web.create_app(), base_url="http://192.168.1.10:8765", headers=OURS)
        clients.append(client)
        return client.__enter__()

    yield install
    for client in clients:
        client.__exit__(None, None, None)


def test_page_and_icon_are_served(start):
    client = start(WebBox())
    assert "Flow remote" in client.get("/").text
    assert client.get("/icon.png").headers["content-type"] == "image/png"


def test_every_button_on_the_page_has_a_command(start):
    html = start(WebBox()).get("/").text
    assert set(re.findall(r'data-c="([\w-]+)"', html)) == web.COMMANDS


def test_state(start):
    assert start(WebBox(is_on=False)).get("/api/state").json() == {"on": False, "lg": False}


def test_keys_share_one_connection(start):
    box = WebBox()
    client = start(box)
    for key in ("up", "ok", "play-pause"):
        assert client.post(f"/api/{key}").status_code == 200
    assert box.keys == ["DPAD_UP", "DPAD_CENTER", "MEDIA_PLAY_PAUSE"]
    assert box.connections == 1


def test_reconnects_after_losing_the_box(start):
    box = WebBox()
    client = start(box)
    client.post("/api/up")
    box.set_available(False)
    client.post("/api/up")
    assert box.connections == 2


def test_off_turns_off_both(start):
    box, tv = WebBox(), FakeLG()
    response = start(box, tv).post("/api/off")
    assert response.json() == {"message": "The box is off. The LG is off."}
    assert box.keys == ["POWER"]
    assert tv.commands == [LG_COMMAND.POWER]


def test_on_twice_toggles_once(start):
    box = WebBox(is_on=False)
    client = start(box)
    client.post("/api/on")
    assert client.post("/api/on").json() == {"message": "The box is already on."}
    assert box.keys == ["POWER"]


def test_key_when_the_box_is_off(start):
    box = WebBox(is_on=False)
    response = start(box).post("/api/up")
    assert response.status_code == 502
    assert response.json() == {"message": "The box is off."}
    assert box.keys == []


def test_opens_netflix(start):
    box = WebBox()
    assert start(box).post("/api/netflix").json() == {"message": "Netflix is open."}
    assert box.launched == [cli.APPS["netflix"].link]


def test_volume_goes_to_the_lg(start):
    box, tv = WebBox(), FakeLG(obeys=False)
    assert start(box, tv).post("/api/volume-up").status_code == 200
    assert tv.commands == [LG_COMMAND.VOLUME_UP]
    assert box.keys == []


def test_volume_without_a_paired_lg(start):
    response = start(WebBox()).post("/api/volume-up")
    assert "pair-lg" in response.json()["message"]


@pytest.mark.parametrize("error", [CannotConnect(), ConnectionClosed(), TimeoutError()])
def test_unreachable_box(start, error):
    response = start(WebBox(connect_error=error)).post("/api/on")
    assert response.status_code == 502
    assert "Couldn't reach the box" in response.json()["message"]


def test_unknown_command(start):
    assert start(WebBox()).post("/api/power").status_code == 404


@pytest.mark.parametrize("headers", [{"X-Flow-Remote": ""}, {"Host": "evil.example:8765"}])
def test_other_websites_cannot_press_buttons(start, headers):
    box = WebBox()
    assert start(box).post("/api/off", headers=headers).status_code == 403
    assert box.keys == []


def test_web_command_needs_pairing(use):  # noqa: F811
    use(FakeBox(), paired=False)
    with pytest.raises(SystemExit, match="Not paired"):
        cli.main(["web"])


def test_web_listens_only_on_the_home_network(use, monkeypatch, capsys):  # noqa: F811
    use(FakeBox())
    started = {}
    monkeypatch.setattr(web, "own_ip", lambda box: "192.168.1.10")
    monkeypatch.setattr(web.uvicorn, "run", lambda app, **options: started.update(options))
    cli.main(["web"])
    assert (started["host"], started["port"]) == ("192.168.1.10", 8765)
    assert "http://192.168.1.10:8765" in capsys.readouterr().out
