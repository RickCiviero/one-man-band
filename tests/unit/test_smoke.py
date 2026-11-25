import socket

import onemanband
import pytest
from onemanband import cli


def test_version_and_help(capsys):
    assert onemanband.__version__ == "1.0.0"
    assert cli.main(["--version"]) == 0
    assert "1.0.0" in capsys.readouterr().out


def test_no_network_guard_active():
    with pytest.raises(AssertionError, match="network used"):
        socket.create_connection(("example.com", 80))
