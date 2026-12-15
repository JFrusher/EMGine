import pytest

from emgine.output import format_command


def test_format_command_scales_and_centres():
    assert format_command(0.0, 0.0) == "G0,R50,V0\n"
    assert format_command(1.0, 1.0) == "G100,R100,V0\n"
    assert format_command(0.604, -1.0) == "G60,R0,V0\n"


def test_format_command_rejects_out_of_range():
    with pytest.raises(ValueError):
        format_command(1.2, 0.0)
    with pytest.raises(ValueError):
        format_command(0.5, -1.5)


def test_format_command_carries_vibration_feedback():
    assert format_command(0.5, 0.0, 0.25) == "G50,R50,V25\n"
    with pytest.raises(ValueError):
        format_command(0.5, 0.0, 1.2)
