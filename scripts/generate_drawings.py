"""Deterministically generate the two DXF drawings used by QNX2Studio.

    python scripts/generate_drawings.py

workcell.dxf          - the Conv1 lab drawing (one conveyor, two labelled signal zones)
robotic_workcell.dxf  - the five-device cell kept for the isolated CONTROL regression (V13)
"""
from collections import OrderedDict
from io import StringIO
from pathlib import Path

import ezdxf
from ezdxf.document import Drawing
from ezdxf.layouts import Modelspace

OUT = Path(__file__).resolve().parents[1] / "assets" / "drawings"
WALLS = {"layer": "WALLS"}
EQUIPMENT = {"layer": "EQUIPMENT"}
SIGNALS = {"layer": "SIGNALS"}
LABEL = {"layer": "LABELS", "height": 10}


def rectangle(space: Modelspace, left: float, bottom: float, right: float, top: float, attrs: dict) -> None:
    space.add_lwpolyline([(left, bottom), (right, bottom), (right, top), (left, top)], close=True, dxfattribs=attrs)


def new_drawing(title: str) -> tuple[Drawing, Modelspace]:
    doc = ezdxf.new("R2010")
    for name, color in [("WALLS", 7), ("EQUIPMENT", 4), ("SIGNALS", 3), ("LABELS", 7), ("TITLE", 8)]:
        doc.layers.new(name, dxfattribs={"color": color})
    space = doc.modelspace()
    rectangle(space, 0, 0, 800, 460, WALLS)
    space.add_text(title, dxfattribs={"layer": "TITLE", "height": 16, "insert": (24, 424)})
    return doc, space


def conv1_lab() -> Drawing:
    doc, space = new_drawing("QNX2STUDIO LAB / CONV1")
    # Conveyor frame, rollers and belt direction arrow.
    rectangle(space, 170, 180, 630, 260, EQUIPMENT)
    rectangle(space, 180, 190, 620, 250, EQUIPMENT)
    for x in range(200, 620, 28):
        space.add_circle((x, 220), 9, dxfattribs=EQUIPMENT)
    space.add_lwpolyline([(420, 280), (470, 280), (470, 292), (500, 272), (470, 252), (470, 264), (420, 264)],
                         close=True, dxfattribs=EQUIPMENT)
    space.add_text("Conv1", dxfattribs={**LABEL, "height": 18, "insert": (370, 316)})
    # Input zone: items waiting in front of the conveyor (QueueDepth).
    rectangle(space, 30, 150, 150, 290, SIGNALS)
    for index in range(4):
        rectangle(space, 46 + (index % 2) * 50, 168 + (index // 2) * 56, 82 + (index % 2) * 50, 204 + (index // 2) * 56, EQUIPMENT)
    space.add_text("QueueDepth", dxfattribs={**LABEL, "insert": (36, 126)})
    space.add_text("items 0..20", dxfattribs={**LABEL, "height": 7, "insert": (36, 112)})
    # Output zone: drive that receives the requested speed (TargetSpeedPct).
    rectangle(space, 650, 150, 770, 290, SIGNALS)
    space.add_circle((710, 220), 34, dxfattribs=EQUIPMENT)
    space.add_circle((710, 220), 10, dxfattribs=EQUIPMENT)
    space.add_arc((710, 220), 48, 20, 160, dxfattribs=EQUIPMENT)
    space.add_text("TargetSpeedPct", dxfattribs={**LABEL, "insert": (650, 126)})
    space.add_text("percent 0..100", dxfattribs={**LABEL, "height": 7, "insert": (650, 112)})
    return doc


def estop(doc: Drawing, space: Modelspace, tag: str, point: tuple[int, int]) -> None:
    block = doc.blocks.new(tag)
    block.add_circle((0, 0), 12, dxfattribs=EQUIPMENT)
    block.add_circle((0, 0), 7, dxfattribs=EQUIPMENT)
    insert = space.add_blockref(tag, point, dxfattribs=EQUIPMENT)
    insert.add_attrib("TAG", tag, insert=(point[0] + 18, point[1]), dxfattribs=LABEL)


def robotic_workcell() -> Drawing:
    doc, space = new_drawing("ROBOTIC WELDING WORKCELL")
    space.add_lwpolyline([(24, 96), (24, 436), (776, 436), (776, 24), (96, 24)], dxfattribs=WALLS)
    space.add_line((24, 24), (24, 96), dxfattribs=WALLS)
    space.add_arc((24, 24), 72, 0, 90, dxfattribs=WALLS)
    space.add_lwpolyline([(208, 90), (208, 330), (232, 330), (232, 374), (724, 374), (724, 86), (208, 86)], dxfattribs=WALLS)
    rectangle(space, 80, 90, 150, 146, EQUIPMENT)
    space.add_text("CB1", dxfattribs={**LABEL, "insert": (110, 110)})
    rectangle(space, 502, 130, 690, 195, EQUIPMENT)
    for x in range(515, 691, 18):
        space.add_line((x, 132), (x, 193), dxfattribs=EQUIPMENT)
    space.add_text("Conv1", dxfattribs={**LABEL, "insert": (565, 207)})
    space.add_circle((365, 207), 24, dxfattribs=EQUIPMENT)
    space.add_circle((365, 207), 9, dxfattribs=EQUIPMENT)
    space.add_lwpolyline([(365, 207), (413, 224), (455, 188)], dxfattribs=EQUIPMENT)
    space.add_arc((365, 207), 95, 330, 105, dxfattribs=EQUIPMENT)
    space.add_mtext("6-Axis Welding Robot", dxfattribs={"layer": "LABELS", "char_height": 10, "insert": (316, 273)})
    for y in (330, 374):
        space.add_circle((232, y), 4, dxfattribs=EQUIPMENT)
    space.add_line((232, 330), (232, 374), dxfattribs=EQUIPMENT)
    space.add_text("Zone A Optical Guard", dxfattribs={**LABEL, "insert": (244, 347)})
    estop(doc, space, "EStop1", (110, 354))
    return doc


def write(doc: Drawing, name: str) -> None:
    doc.classes.add_required_classes(doc.dxfversion)
    doc.classes.classes = OrderedDict(sorted(doc.classes.classes.items()))
    stream = StringIO()
    doc.write(stream)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_bytes(stream.getvalue().encode(doc.output_encoding))


def main() -> None:
    ezdxf.options.write_fixed_meta_data_for_testing = True  # same bytes on every run
    write(conv1_lab(), "workcell.dxf")
    write(robotic_workcell(), "robotic_workcell.dxf")


if __name__ == "__main__":
    main()
