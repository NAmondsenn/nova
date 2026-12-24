"""
Has voice_assistant/orb_drawing.py draw the orb, and writes down where it puts each part and
in which colours, for OrbMathTest.kt to hold the phone's orb to. It needs numpy, which the
Python of a Nova satellite has. From the top of the repository:

    venv/bin/python -I android/make_orb_expected.py > android/app/src/test/resources/orb_expected.txt
"""

import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from voice_assistant import orb_drawing

# Each of the phone's faces which moves: whose speeds it has, and how big it is. The sizes are
# from the phone's accepted picture, where a waiting orb turns at listening's speeds.
FACES = {"IDLE": ("listening", 0.74), "LISTENING": ("listening", 1.0),
         "THINKING": ("thinking", 0.82), "SPEAKING": ("speaking", 1.0)}

# How far out each gradient's colour is taken, as entries of its table.
SAMPLES = (0, 170, 341, 512, 682, 853, 1023)


class Recorder(orb_drawing.OrbPainter):
    """Draws nothing, and keeps what each part would have been drawn with."""

    def __init__(self):
        """As big as the clock's own orb, so that a unit is the whole orb's scale."""
        super().__init__(300)
        self.parts = []

    def _layer(self, unit, gradient, centre, angle, stretch, opacity):
        """
        Keeps the arguments of one part.

        Args:
            unit: How big the whole orb is.
            gradient: The part's colours.
            centre: Where its middle is from the orb's.
            angle: How far it is turned, in radians.
            stretch: How much wider and taller it is than its box.
            opacity: How much of it shows.

        Returns:
            A layer with nothing on it.
        """
        self.parts.append((gradient, (unit, *centre, math.degrees(angle), *stretch, opacity)))
        return np.zeros((4, self.side, self.side), dtype=np.float32)


def line(*values):
    """
    Puts values in a line, with spaces between them.

    Args:
        *values: Names, and numbers which are rounded.

    Returns:
        The line.
    """
    # Adding nothing makes a rounded -0.0 a plain 0.0.
    return " ".join(str(round(float(value), 6) + 0.0 if isinstance(value, float) else value) for value in values)


def expected():
    """
    Draws each part once for its colours, and then each face at a few moments for its places.

    Returns:
        The lines of the file, without their ends.
    """
    lines = ["# Written by android/make_orb_expected.py, which says how. The parts are in the order they are drawn.",
             "# gradient <part> <how far out it reaches, across and down>",
             "# colour <part> <how far out, of that> <red, green, blue, each times the alpha, and the alpha>",
             "# face <face> <seconds since the last> <the whole orb's scale>",
             "# pose <part> <x> <y> <turn in degrees> <stretch across and down> <opacity>"]
    painter = Recorder()
    painter.frame("listening", 0, 1, 1)
    for number, (gradient, _) in enumerate(painter.parts):
        lines.append(line("gradient", number, gradient.reach_x, gradient.reach_y))
        for sample in SAMPLES:
            blue, green, red, alpha = (float(value) for value in gradient.table[:, sample])
            lines.append(line("colour", number, (sample + 0.5) / 1024, red, green, blue, alpha))
    for face, (state, scale) in FACES.items():
        painter = Recorder()
        # A quarter of the first lobe's orbit at a time takes the slow movements far enough to show
        # their speeds. While Nova speaks it is also a whole turn of six of the quick ones, which
        # would look right if they stood still, so the last step is a whole turn of nothing.
        quarter = float(orb_drawing._PERIODS[state][0]) / 4
        for seconds in (0.0, quarter, quarter, 0.25):
            painter.parts = []
            painter.frame(state, seconds, 1, scale)
            lines.append(line("face", face, seconds, painter.parts[0][1][0]))
            for number, (_, (_, *pose)) in enumerate(painter.parts):
                lines.append(line("pose", number, *(float(value) for value in pose)))
    return lines


if __name__ == "__main__":
    print("\n".join(expected()))
