"""A fake box stands in for the real one: nothing here touches the network."""

import asyncio
import json

import pytest
from androidtvremote2 import CannotConnect, InvalidAuth

from flowremote import cli


class FakeBox:
    def __init__(self, is_on=True, ignored_presses=0, connect_error=None, pair_error=None,
                 current_app="home", late_app=None, opens_apps=True):
        self.is_on, self.ignored_presses = is_on, ignored_presses
        self.connect_error, self.pair_error = connect_error, pair_error
        self.keys, self.codes, self.callbacks = [], [], []
        self.current_app, self.opens_apps = current_app, opens_apps
        self.late_app = late_app  # reported just after connecting
        self.launched, self.app_callbacks = [], []
        self.disconnected = False

    async def async_connect(self):
        if self.connect_error:
            raise self.connect_error
        if self.late_app:
            self.current_app = ""
            asyncio.get_running_loop().call_later(0.01, self.show_app, self.late_app)

    async def async_generate_cert_if_missing(self): ...
    async def async_start_pairing(self): ...

    async def async_finish_pairing(self, code):
        if self.pair_error:
            raise self.pair_error
        self.codes.append(code)

    def add_is_on_updated_callback(self, callback):
        self.callbacks.append(callback)

    def remove_is_on_updated_callback(self, callback):
        self.callbacks.remove(callback)

    def send_key_command(self, key):
        self.keys.append(key)
        if len(self.keys) > self.ignored_presses:
            self.is_on = not self.is_on
            for callback in self.callbacks:
                callback(self.is_on)

    def add_current_app_updated_callback(self, callback):
        self.app_callbacks.append(callback)

    def remove_current_app_updated_callback(self, callback):
        self.app_callbacks.remove(callback)

    def send_launch_app_command(self, app):
        self.launched.append(app)
        if self.opens_apps:
            self.show_app(next(a.package for a in cli.APPS.values() if a.link == app))

    def show_app(self, app):
        self.current_app = app
        for callback in self.app_callbacks:
            callback(app)

    def disconnect(self):
        self.disconnected = True


@pytest.fixture
def use(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path / "cfg")

    def install(box, paired=True):
        if paired:
            cli.CONFIG_DIR.mkdir()
            (cli.CONFIG_DIR / "config.json").write_text('{"host": "1.2.3.4"}')
        monkeypatch.setattr(cli, "make_remote", lambda host: box)
        return box

    return install


@pytest.mark.parametrize("command, was_on", [("off", True), ("on", False)])
def test_presses_power_once_and_confirms(use, capsys, command, was_on):
    box = use(FakeBox(is_on=was_on))
    cli.main([command])
    assert box.keys == ["POWER"]
    assert capsys.readouterr().out == f"The box is {command}.\n"
    assert box.disconnected


@pytest.mark.parametrize("command, was_on", [("on", True), ("off", False)])
def test_does_not_toggle_when_already_there(use, command, was_on):
    box = use(FakeBox(is_on=was_on))
    cli.main([command])
    assert box.keys == []


def test_retries_when_box_ignores_a_press(use, monkeypatch, capsys):
    box = use(FakeBox(is_on=False, ignored_presses=1))
    monkeypatch.setattr(cli, "CONFIRM_TIMEOUT", 0.01)
    cli.main(["on"])
    assert box.keys == ["POWER", "POWER"]
    assert capsys.readouterr().out == "The box is on.\n"


def test_gives_up_when_box_never_confirms(use, monkeypatch):
    box = use(FakeBox(ignored_presses=99))
    monkeypatch.setattr(cli, "CONFIRM_TIMEOUT", 0.01)
    with pytest.raises(SystemExit, match="didn't confirm"):
        cli.main(["off"])
    assert len(box.keys) == cli.POWER_ATTEMPTS


@pytest.mark.parametrize("command, title", [("youtube", "YouTube"), ("netflix", "Netflix")])
def test_opens_an_app_and_confirms(use, capsys, command, title):
    box = use(FakeBox())
    cli.main([command])
    assert box.launched == [cli.APPS[command].link]
    assert box.current_app == cli.APPS[command].package
    assert capsys.readouterr().out == f"{title} is open.\n"
    assert box.disconnected


@pytest.mark.parametrize("state", [{"current_app": cli.APPS["youtube"].package}, {"late_app": cli.APPS["youtube"].package}])
def test_youtube_already_open_sends_nothing(use, capsys, state):
    box = use(FakeBox(**state))
    cli.main(["youtube"])
    assert box.launched == []
    assert capsys.readouterr().out == "YouTube is open.\n"


def test_youtube_when_box_is_off(use):
    box = use(FakeBox(is_on=False))
    with pytest.raises(SystemExit, match="flow on"):
        cli.main(["youtube"])
    assert box.launched == []


def test_youtube_not_confirmed(use, monkeypatch):
    use(FakeBox(opens_apps=False))
    monkeypatch.setattr(cli, "APP_TIMEOUT", 0.01)
    with pytest.raises(SystemExit, match="didn't confirm that YouTube opened"):
        cli.main(["youtube"])


def test_ok_presses_the_center_key(use, monkeypatch, capsys):
    box = use(FakeBox())
    monkeypatch.setattr(cli, "KEY_DELAY", 0)
    cli.main(["ok"])
    assert box.keys == ["DPAD_CENTER"]
    assert capsys.readouterr().out == "OK sent.\n"


def test_ok_when_box_is_off(use):
    box = use(FakeBox(is_on=False))
    with pytest.raises(SystemExit, match="flow on"):
        cli.main(["ok"])
    assert box.keys == []


def test_not_paired(use):
    use(FakeBox(), paired=False)
    with pytest.raises(SystemExit, match="Not paired"):
        cli.main(["on"])


def test_unreachable_box(use):
    use(FakeBox(connect_error=CannotConnect()))
    with pytest.raises(SystemExit, match="Couldn't reach"):
        cli.main(["on"])


def test_pair_saves_host(use, monkeypatch):
    box = use(FakeBox(), paired=False)
    monkeypatch.setattr("builtins.input", lambda prompt: " A1B2C3 ")
    cli.main(["pair", "1.2.3.4"])
    assert box.codes == ["A1B2C3"]
    assert json.loads((cli.CONFIG_DIR / "config.json").read_text()) == {"host": "1.2.3.4"}


def test_wrong_code_saves_nothing(use, monkeypatch):
    use(FakeBox(pair_error=InvalidAuth()), paired=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "bad")
    with pytest.raises(SystemExit, match="rejected"):
        cli.main(["pair", "1.2.3.4"])
    assert not (cli.CONFIG_DIR / "config.json").exists()
