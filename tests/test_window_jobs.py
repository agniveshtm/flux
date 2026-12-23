"""The bridge's job -> progress contract: every output grouped under its input.

`getProgress` is the only place conversion outputs reach the frontend, and since
#51 one input can write several files (a multi-page PDF is one image per page).
The payload therefore carries `outputs: [{input, outputs: [...]}]` - a flat
(input, output) pair list would lose the grouping the row UI needs to show all
of a row's files.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from flux.window import FluxAPI
from pdf_fixture import write_pdf


def test_progress_groups_every_output_under_its_input(tmp_path: Path) -> None:
    source = write_pdf(
        tmp_path / "report.pdf",
        pages=[[("One", 20, 72, 760)], [("Two", 20, 72, 760)]],
    )
    out = tmp_path / "out"
    out.mkdir()
    api = FluxAPI()

    job = api.convert(
        files=[
            {
                "name": "report.pdf",
                "size": source.stat().st_size,
                "type": "application/pdf",
                "path": str(source),
            }
        ],
        targetFormat="png",
        options={"outputDir": str(out)},
    )
    assert "jobId" in job, job

    deadline = time.monotonic() + 60
    progress: dict = {}
    while time.monotonic() < deadline:
        progress = api.getProgress(job["jobId"])
        if progress.get("status") in {"complete", "error"}:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the job never reached a terminal status")

    assert progress["status"] == "complete", progress
    assert "error" not in progress
    expected = [str(out / "report-page-1.png"), str(out / "report-page-2.png")]
    assert progress["outputs"] == [
        {"input": str(source), "outputs": expected},
    ]
    assert progress["outputPaths"] == expected

    # A terminal status consumes the job, exactly as the polling loop expects.
    assert api.getProgress(job["jobId"]).get("code") == "NOT_FOUND"
