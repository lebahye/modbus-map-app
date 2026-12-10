"""Packaged launches show a Quit message. Checks do not."""

from modbus_map.cli import QUIT_MESSAGE, should_show_quit_window


def test_quit_window_is_only_for_a_normal_packaged_launch():
    assert should_show_quit_window(frozen=True, no_browser=False) is True
    assert should_show_quit_window(frozen=True, no_browser=True) is False
    assert should_show_quit_window(frozen=False, no_browser=False) is False
    assert "browser" in QUIT_MESSAGE.lower()
    assert "quit" in QUIT_MESSAGE.lower()
