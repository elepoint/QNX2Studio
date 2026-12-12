from __future__ import annotations

from hashlib import sha256
from io import StringIO
from pathlib import Path
import struct

import ezdxf
from ezdxf.document import Drawing
from ezdxf.filemanagement import dxf_stream_info
from ezdxf.lldxf.tagger import binary_tags_loader
from ezdxf.math import BoundingBox, Vec3
from ezdxf.path import make_path, precise_bbox


GEOMETRY = {"LINE", "LWPOLYLINE", "CIRCLE", "ARC"}
LABELS = {"TEXT", "MTEXT", "INSERT"}
EQUIPMENT_ATTRIBUTE_TAGS = ("DEVICE_ID", "TAG", "LABEL", "ID")
DWG_ERROR = "Export .dwg to .dxf first"


def _read_drawing(data: bytes) -> Drawing:
    if data.startswith(b"AutoCAD Binary DXF\r\n\x1a\x00"):
        return Drawing.load(binary_tags_loader(data, errors="replace"))

    # The DXF header is ASCII even when equipment labels use a legacy code page.
    bom = b"\xef\xbb\xbf"
    header = StringIO(data.removeprefix(bom).decode("latin-1"), newline=None)
    if not ezdxf.is_dxf_stream(header):
        raise ValueError("Invalid DXF drawing")
    header.seek(0)
    encoding = dxf_stream_info(header).encoding
    if encoding == "utf-8" or data.startswith(bom):
        encoding = "utf-8-sig"
    return ezdxf.read(StringIO(data.decode(encoding, errors="replace"), newline=None))


def _label(entity, kind: str) -> tuple[str, Vec3, str]:
    layer = entity.dxf.layer
    if kind == "MTEXT":
        return entity.plain_text(), entity.dxf.insert, layer
    if kind == "TEXT":
        _, anchor, _ = entity.get_placement()
        return entity.plain_text(), entity.ocs().to_wcs(anchor), layer

    attributes = {
        attr.dxf.tag.upper(): (attr.plain_text().strip(), attr.dxf.layer)
        for attr in entity.attribs
        if attr.dxf.layer.upper() != "TITLE"
    }
    anchor = entity.ocs().to_wcs(entity.dxf.insert)
    for tag in EQUIPMENT_ATTRIBUTE_TAGS:
        text, attr_layer = attributes.get(tag, ("", "0"))
        if text:
            return text, anchor, layer if attr_layer == "0" else attr_layer
    name = entity.dxf.name
    return ("" if name.startswith("*") else name), anchor, layer


def _geometry(entities, active_blocks: tuple[str, ...] = (), parent_layer: str = "0"):
    for entity in entities:
        kind = entity.dxftype()
        layer = entity.dxf.layer if entity.dxf.layer != "0" else parent_layer
        if kind in GEOMETRY:
            yield entity, layer
        elif kind == "INSERT":
            block = entity.dxf.name.casefold()
            if block not in active_blocks:
                inserts = entity.multi_insert() if entity.mcount > 1 else (entity,)
                for insert in inserts:
                    yield from _geometry(insert.virtual_entities(), (*active_blocks, block), layer)


def parse_dxf(source: str | Path | bytes, *, filename: str | None = None) -> dict:
    """Extract CAD XY paths and label anchors from a file or uploaded bytes.

    Each entity keeps its DXF kind. Points are in WCS CAD units; curved paths
    are sampled for rendering. Paths and label anchors carry their CAD layer.
    """
    path = None if isinstance(source, bytes) else Path(source)
    if (path is not None and path.suffix.lower() == ".dwg") or (
        filename and Path(filename).suffix.lower() == ".dwg"
    ):
        raise ValueError(DWG_ERROR)

    data = source if path is None else path.read_bytes()
    if data.startswith(b"AC10"):
        raise ValueError(DWG_ERROR)
    try:
        modelspace = _read_drawing(data).modelspace()
    except (ezdxf.DXFError, IndexError, LookupError, struct.error) as exc:
        raise ValueError("Invalid DXF drawing") from exc

    bounds = BoundingBox()
    entities = []
    for entity, layer in _geometry(modelspace):
        drawing_path = make_path(entity)
        vertices = list(drawing_path.flattening(distance=0.25))
        if not vertices:
            continue
        entities.append({
            "kind": entity.dxftype(),
            "layer": layer,
            "points": [[vertex.x, vertex.y] for vertex in vertices],
            "closed": drawing_path.is_closed,
        })
        bounds.extend(precise_bbox(drawing_path))

    labels = []
    label_anchors = []
    for entity in modelspace:
        kind = entity.dxftype()
        if kind in LABELS and entity.dxf.layer.upper() != "TITLE":
            text, anchor, layer = _label(entity, kind)
            if text := " ".join(text.split()):
                labels.append({"cad_label": text, "x": anchor.x, "y": anchor.y, "layer": layer})
                label_anchors.append(anchor)
    bounds.extend(label_anchors)

    lo, hi = (bounds.extmin, bounds.extmax) if bounds.has_data else (Vec3(), Vec3())
    return {
        "filename": filename or (path.name if path is not None else "upload.dxf"),
        "sha256": sha256(data).hexdigest(),
        "bounds": {"min_x": lo.x, "min_y": lo.y, "max_x": hi.x, "max_y": hi.y},
        "entities": entities,
        "labels": labels,
    }
