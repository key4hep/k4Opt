"""Files of events read with the real podio (needs the Key4hep stack): what is copied is what the
files hold, and a damaged file is refused, which ROOT reads as if it held other events."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from k4opt.event_files import EventFilesError, copy_events, find

pytestmark = pytest.mark.integration
edm4hep = pytest.importorskip("edm4hep")
podio = pytest.importorskip("podio")

EVENTS = 200


def write(path: Path, first: int) -> Path:
    """:data:`EVENTS` events of 200 hits each, whose cells and energies tell which event it is."""
    from podio.root_io import Writer

    drawn = random.Random(first)
    writer = Writer(str(path))
    for event in range(first, first + EVENTS):
        frame, hits = podio.Frame(), edm4hep.SimCalorimeterHitCollection()
        for _ in range(200):
            hit = hits.create()
            hit.setCellID(event)
            hit.setEnergy(drawn.random())
        frame.put(hits, "hits")
        writer.write_frame(frame, "events")
    writer._writer.finish()
    return path


def read(path: Path) -> list[list[tuple[int, float]]]:
    from podio.reading import get_reader

    events = get_reader(str(path)).get("events")
    return [[(hit.getCellID(), hit.getEnergy()) for hit in event.get("hits")] for event in events]


def test_events_are_copied_as_they_are_and_a_damaged_file_is_refused(tmp_path: Path) -> None:
    files = [write(tmp_path / "a.root", 0), write(tmp_path / "b.root", EVENTS)]
    assert [file.events for file in find(files, 2 * EVENTS)] == [EVENTS, EVENTS]
    parts = [(files[0], 190, 200), (files[1], 0, 200)]
    memory = copy_events(parts, tmp_path / "copy.root")
    assert memory is not None and memory > 100 << 20  # what podio and ROOT take at least
    copied = read(tmp_path / "copy.root")
    assert [event[0][0] for event in copied] == list(range(190, 400))
    assert copied == read(files[0])[190:] + read(files[1])

    content = bytearray(files[1].read_bytes())
    middle = len(content) // 2
    content[middle : middle + 20_000] = bytes(20_000)  # as a transfer that broke may leave it
    files[1].write_bytes(content)
    find(files, 2 * EVENTS)  # which reads the first event of each: they are fine
    with pytest.raises(EventFilesError, match=r"b\.root cannot be read: .*Error in.*replace it"):
        copy_events(parts, tmp_path / "again.root")
