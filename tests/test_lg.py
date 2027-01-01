"""A fake LG stands in for the real one: nothing here touches the network."""

import json

import pytest
from pylgnetcast import LG_COMMAND, AccessTokenError, SessionIdError

from flowremote import cli, lg
from test_cli import FakeBox, use  # noqa: F401


class FakeLG:
    def __init__(self, is_on=True, obeys=True):
        self.is_on, self.obeys = is_on, obeys
        self.commands, self.key_shown = [], False

    def client(self, host, key):
        self.key = key
        return self

    def __enter__(self):
        if not self.key:
            self.key_shown = True
            raise AccessTokenError
        if self.key != "123456":
            raise SessionIdError
        return self

    def __exit__(self, *exc): ...

    def send_command(self, command):
        self.commands.append(command)
        if self.obeys:
            self.is_on = False
            raise ConnectionError  # dropped while turning off


@pytest.fixture
def use_lg(use, monkeypatch):  # noqa: F811
    def install(tv, key="123456", box=None):
        box = use(box or FakeBox())
        if key:
            (cli.CONFIG_DIR / "lg.json").write_text(json.dumps({"host": "1.2.3.5", "key": key}))
        monkeypatch.setattr(lg, "LgNetCastClient", tv.client)
        monkeypatch.setattr(lg, "is_reachable", lambda host: tv.is_on)
        monkeypatch.setattr(lg, "OFF_TIMEOUT", 0.02)
        monkeypatch.setattr(lg, "POLL_DELAY", 0.01)
        return box

    return install


def test_off_turns_off_both(use_lg, capsys):
    tv = FakeLG()
    box = use_lg(tv)
    cli.main(["off"])
    assert box.keys == ["POWER"]
    assert tv.commands == [LG_COMMAND.POWER]
    assert capsys.readouterr().out == "The box is off.\nThe LG is off.\n"


def test_off_when_box_is_already_off_still_turns_off_lg(use_lg):
    tv = FakeLG()
    use_lg(tv, box=FakeBox(is_on=False))
    cli.main(["off"])
    assert tv.commands == [LG_COMMAND.POWER]


def test_off_does_not_toggle_an_lg_that_is_off(use_lg):
    tv = FakeLG(is_on=False)
    use_lg(tv)
    cli.main(["off"])
    assert tv.commands == []


def test_off_without_a_paired_lg_leaves_it_alone(use_lg):
    tv = FakeLG()
    use_lg(tv, key=None)
    cli.main(["off"])
    assert tv.commands == []


def test_off_not_confirmed_by_lg(use_lg):
    tv = FakeLG(obeys=False)
    use_lg(tv)
    with pytest.raises(SystemExit, match="LG didn't confirm"):
        cli.main(["off"])
    assert tv.commands == [LG_COMMAND.POWER]


def test_off_with_a_rejected_key(use_lg):
    use_lg(FakeLG(), key="000000")
    with pytest.raises(SystemExit, match="flow pair-lg"):
        cli.main(["off"])


def test_pair_lg_saves_a_private_file(use_lg, monkeypatch):
    tv = FakeLG()
    use_lg(tv, key=None)
    monkeypatch.setattr("builtins.input", lambda prompt: " 123456 ")
    cli.main(["pair-lg", "1.2.3.5"])
    saved = cli.CONFIG_DIR / "lg.json"
    assert tv.key_shown
    assert json.loads(saved.read_text()) == {"host": "1.2.3.5", "key": "123456"}
    assert saved.stat().st_mode & 0o077 == 0


def test_pair_lg_wrong_key_saves_nothing(use_lg, monkeypatch):
    use_lg(FakeLG(), key=None)
    monkeypatch.setattr("builtins.input", lambda prompt: "bad")
    with pytest.raises(SystemExit, match="rejected the key"):
        cli.main(["pair-lg", "1.2.3.5"])
    assert not (cli.CONFIG_DIR / "lg.json").exists()
