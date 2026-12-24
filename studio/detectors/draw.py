#!/usr/bin/env python3
"""Draw a detector for the Study view: its DD4hep geometry, cut across the beam.

In a Key4hep environment, from studio/:

    python detectors/draw.py $K4GEO/FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml

writes src/map/detectors/CLD_o2_v09.png, which Studio shows for every study of that compact file.
"""

import sys
from pathlib import Path

import dd4hep
import numpy as np
import ROOT
from PIL import Image

POINTS = 4800  # sampled along each side
SIZE = 640  # pixels of the picture
Z = 6.0  # cm: beside the gap that some detectors have at the center

# Subdetectors by how their names start, and their colors: dense material, light material, air.
COLORS = {
    "ECal": ("#c9720f", "#ffc24d", "#ffd98a"),
    "HCal": ("#1d7a54", "#6fd3a0", "#a9e6c6"),
    "Solenoid": ("#8d99ab", "#8d99ab", "#e3e8ef"),
    "Yoke": ("#4a6591", "#a9bfe0", "#d5e0f2"),
    "Muon": ("#4a6591", "#6c87b4", "#d5e0f2"),
    "OuterTracker": ("#1f5fd0", "#1f5fd0", "#e4eefc"),
    "InnerTracker": ("#1f5fd0", "#1f5fd0", "#d3e3fb"),
    "Silicon wrapper": ("#1f5fd0", "#1f5fd0", "#d3e3fb"),
    "DCH": ("#5b93e6", "#5b93e6", "#d3e3fb"),
    "Vertex": ("#d5304f", "#d5304f", "#fbe3e8"),
    "BeBeampipe": ("#5d6673", "#5d6673", "#ffffff"),
    "BeamPipe": ("#5d6673", "#5d6673", "#ffffff"),
}
STAVES = ("ECal", "HCal", "Yoke")  # told apart a little
THIN = {"OuterTracker": 2, "InnerTracker": 2, "Silicon wrapper": 2, "Vertex": 1}  # drawn wider

# For every point: the subdetector, the density there, and the number of the node below it.
SAMPLE = """
void sample(double half, double z, int n, float* out) {
  auto nav = gGeoManager->GetCurrentNavigator();
  auto world = gGeoManager->GetTopVolume();
  double step = 2 * half / n;
  for (int j = 0; j < n; j++) for (int i = 0; i < n; i++) {
    float* p = out + 3 * ((size_t)j * n + i);
    p[0] = p[2] = -1;
    nav->SetCurrentPoint((i + .5) * step - half, half - (j + .5) * step, z);
    nav->FindNode();
    int level = nav->GetLevel();
    if (nav->IsOutside() || level < 1) continue;
    auto volume = nav->GetCurrentVolume();
    p[0] = world->GetIndex(nav->GetMother(level - 1));
    p[1] = volume->IsAssembly() ? 0 : volume->GetMaterial()->GetDensity();
    if (level > 1) p[2] = nav->GetMother(level - 2)->GetNumber();
  }
}
"""


def rgb(color: str) -> np.ndarray:
    return np.array([int(color[k : k + 2], 16) for k in (1, 3, 5)], np.float32) / 255


def widened(mask: np.ndarray, by: int) -> np.ndarray:
    for _ in range(by):
        wide = mask.copy()
        wide[1:] |= mask[:-1]
        wide[:-1] |= mask[1:]
        wide[:, 1:] |= mask[:, :-1]
        wide[:, :-1] |= mask[:, 1:]
        mask = wide
    return mask


def draw(compact: Path, target: Path) -> None:
    detector = dd4hep.Detector.getInstance()
    detector.fromCompact(f"file:{compact}")
    kinds = {}  # by the index of the subdetector in the world
    half = 0.0
    world = ROOT.gGeoManager.GetTopVolume()
    for name, element in detector.world().children():
        kind = next((k for k in COLORS if str(name).startswith(k)), None)
        if kind is None or not element.placement().isValid():
            continue
        kinds[world.GetIndex(element.placement().ptr())] = kind
        box = element.volume().boundingBox()
        half = max(half, box.x(), box.y())
    half *= 1.05  # the corners of a polygon lie outside its box

    ROOT.gInterpreter.Declare(SAMPLE)
    points = np.zeros((POINTS, POINTS, 3), np.float32)
    ROOT.sample(half, Z, POINTS, points)
    found, density, number = points[..., 0], points[..., 1], points[..., 2]

    color = np.zeros((POINTS, POINTS, 3), np.float32)
    alpha = np.zeros((POINTS, POINTS, 1), np.float32)
    for index, kind in kinds.items():
        here = found == index
        dense, light, air = map(rgb, COLORS[kind])
        color[here] = air
        if kind in THIN:
            color[here & widened(here & (density > 0.3), THIN[kind])] = dense
        else:
            if kind == "DCH":  # its layers of cells
                color[here & (number % 2 == 0)] = 0.86 * air + 0.14 * dense
            color[here & (density > 0.3)] = light
            color[here & (density > (4 if kind == "ECal" else 2.5))] = dense
        if kind in STAVES:
            color[here & (number % 2 == 1)] *= 0.93
        alpha[here] = 1

    def coarse(values: np.ndarray) -> np.ndarray:
        n = POINTS // 4
        return values.reshape(n, 4, n, 4, -1).mean((1, 3))

    cover = coarse(alpha)
    pixels = np.concatenate([coarse(color * alpha) / np.maximum(cover, 1e-6), cover], -1)
    image = Image.fromarray((pixels.clip(0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")
    image = image.crop(image.getbbox()).resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    image.quantize(256, Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(
        target, optimize=True
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    compact = Path(sys.argv[1])
    target = Path(__file__).parents[1] / "src/map/detectors" / f"{compact.stem}.png"
    draw(compact, target)
    print(target)
