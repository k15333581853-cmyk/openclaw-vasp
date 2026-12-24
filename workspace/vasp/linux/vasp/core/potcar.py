"""POTCAR segmentation and assembly.

POTCAR is a concatenation of "PAW_PBE X <date>" segments separated by
"End of Dataset" markers. This module extracts segments by species so
that chgdiff component runs can use a correctly ordered POTCAR.
"""

import re
from pathlib import Path
from typing import Iterable


TITEL_RE = re.compile(r"^\s*TITEL\s*=\s*PAW_PBE\s+([A-Z][a-z]?)\s", re.MULTILINE)
END_OF_DATASET = "End of Dataset"


def segment_species(potcar_path: Path | str) -> list[str]:
    text = Path(potcar_path).read_text()
    species: list[str] = []
    for match in TITEL_RE.finditer(text):
        species.append(match.group(1))
    if not species:
        raise ValueError(f"{potcar_path} 中找不到任何 PAW_PBE 段")
    return species


def extract_segments(potcar_path: Path | str, species_list: Iterable[str]) -> str:
    """Return a new POTCAR containing only the requested species segments.

    Each segment runs from the previous segment's "End of Dataset" (or
    from offset 0 for the first requested species, which includes the
    leading header lines that VASP requires) to its own "End of Dataset"
    line inclusive.

    For example, asking for just ['Au'] yields the Au segment together
    with only the Au header. Asking for ['Au', 'C'] yields Au first
    (with the Au header) then C (with the C header). VASP tolerates any
    order when atoms are listed in POSCAR.
    """
    text = Path(potcar_path).read_text()
    available = segment_species(potcar_path)
    missing = [s for s in species_list if s not in available]
    if missing:
        raise ValueError(f"POTCAR {potcar_path} 缺少元素段: {missing}")

    title_positions = [(m.start(), m.group(1)) for m in TITEL_RE.finditer(text)]
    end_marker = "End of Dataset"

    segment_bounds: list[tuple[int, int]] = []
    for i, (tpos, species) in enumerate(title_positions):
        end_idx = text.find(end_marker, tpos)
        if end_idx < 0:
            raise ValueError(f"{potcar_path} 中 {species} 段缺少 End of Dataset")
        nl = text.find("\n", end_idx)
        if nl < 0:
            nl = len(text)
        else:
            nl += 1
        prev_end = segment_bounds[-1][1] if segment_bounds else 0
        segment_bounds.append((prev_end, nl))

    species_to_bounds = dict(zip(available, segment_bounds))

    chunks: list[str] = []
    for target in species_list:
        start, end = species_to_bounds[target]
        chunks.append(text[start:end])
    return "".join(chunks)


def write_potcar(path: Path | str, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not content.endswith("\n"):
        content += "\n"
    with path.open("w") as f:
        f.write(content)


def verify_species_order(potcar_path: Path | str, expected_species: list[str]) -> bool:
    actual = segment_species(potcar_path)
    return actual == expected_species
