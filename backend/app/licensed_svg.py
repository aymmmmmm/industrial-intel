"""Render an already licensed, self-contained SVG plot into a bounded PNG."""

import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from xml.etree import ElementTree


SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}href"
SHAPES = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}
ELEMENTS = SHAPES | {"svg", "defs", "clipPath", "g", "use", "title", "desc"}
GEOMETRY = set(
    "d points x y x1 x2 y1 y2 cx cy r rx ry width height viewBox version transform "
    "stroke-width stroke-linecap stroke-linejoin stroke-miterlimit stroke-dasharray "
    "fill-rule fill-opacity stroke-opacity opacity".split()
)
LOCAL_ID = r"[A-Za-z_][\w.-]*"


def _static_document(raw):
    if len(raw) > 2_000_000:
        return None
    try:
        text = raw.decode("utf-8-sig")
        if "\x00" in text or "<!" in text:
            return None
        root = ElementTree.fromstring(text)
    except (UnicodeError, ValueError, ElementTree.ParseError):
        return None
    if root.tag != SVG + "svg":
        return None
    targets = {}
    links = []
    for number, node in enumerate(root.iter()):
        if number >= 15000 or not node.tag.startswith(SVG) or node.tag[len(SVG) :] not in ELEMENTS:
            return None
        for k, value in node.attrib.items():
            if k in GEOMETRY:
                if not re.fullmatch(r"[A-Za-z0-9_+.,()\s%-]+", value):
                    return None
            elif k == "data-text":
                continue
            elif k == "id":
                if not re.fullmatch(LOCAL_ID, value) or value in targets:
                    return None
                targets[value] = node.tag
            elif k in {"fill", "stroke"}:
                if not re.fullmatch(r"none|transparent|[a-zA-Z]{1,20}|#[a-fA-F0-9]{3,8}", value):
                    return None
            elif k in {"href", XLINK}:
                if node.tag != SVG + "use" or not re.fullmatch("#" + LOCAL_ID, value):
                    return None
                links.append((value[1:], SHAPES))
            elif k == "clip-path":
                local = re.fullmatch(r"url\(#(" + LOCAL_ID + r")\)", value)
                if not local:
                    return None
                links.append((local[1], {"clipPath"}))
            else:
                return None
    if any(targets.get(identity) not in {SVG + tag for tag in allowed} for identity, allowed in links):
        return None
    # The thumbnailer's format detector requires a literal svg root.
    for node in root.iter():
        node.tag = node.tag[len(SVG) :]
        if XLINK in node.attrib:
            node.set("xlink:href", node.attrib.pop(XLINK))
    root.set("xmlns", SVG[1:-1])
    root.set("xmlns:xlink", "http://www.w3.org/1999/xlink")
    try:
        # Serializing the validated elements drops processing instructions and unused namespaces.
        return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    except RecursionError:
        return None


def rasterize(raw: bytes, deadline: float) -> bytes | None:
    """Return PNG bytes for a static source plot. Call only after checking figure reuse rights."""
    svg = _static_document(raw)
    renderer = shutil.which("gdk-pixbuf-thumbnailer")
    limiter = shutil.which("prlimit")
    remaining = min(deadline - time.monotonic(), 6)
    if svg is None or not renderer or not limiter or remaining <= 0:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "figure.svg"
        target = Path(tmp) / "figure.png"
        source.write_bytes(svg)
        try:
            subprocess.run(
                [
                    limiter,
                    "--as=536870912",
                    "--fsize=5000000",
                    "--cpu=4",
                    "--",
                    renderer,
                    "-s",
                    "1600",
                    str(source),
                    str(target),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=tmp,
                timeout=remaining,
                check=True,
            )
            png = target.read_bytes()
        except (OSError, subprocess.SubprocessError):
            return None
    return png if png.startswith(b"\x89PNG\r\n\x1a\n") else None
