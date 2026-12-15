"""Physical output: one text line per update to a servo board (see arduino/emgine_servo)."""
from __future__ import annotations


def format_command(grip: float, rotation: float, feedback: float = 0.0) -> str:
    """'G60,R75,V30\\n': grip 0..100 (100 = closed), rotation 0..100 (50 = neutral), vibration 0..100."""
    if not (0 <= grip <= 1 and -1 <= rotation <= 1 and 0 <= feedback <= 1):
        raise ValueError(f"out of range: grip={grip}, rotation={rotation}, feedback={feedback}")
    return f"G{round(grip * 100)},R{round((rotation + 1) * 50)},V{round(feedback * 100)}\n"


def list_ports() -> list[str]:
    from serial.tools import list_ports as lp

    return [p.device for p in lp.comports()]


class ServoOutput:
    def __init__(self, port: str, baud: int = 115200) -> None:
        import serial

        self._s = serial.Serial(port, baud, timeout=0, write_timeout=0.1)

    def send(self, grip: float, rotation: float, feedback: float = 0.0) -> None:
        self._s.write(format_command(grip, rotation, feedback).encode("ascii"))

    def close(self) -> None:
        self._s.close()
