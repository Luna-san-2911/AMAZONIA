"""Decode real synthetic images and PDF pages without sending source bytes to a provider."""
import hashlib

import pytest

from amazonia.artifact_inspection import inspect_file
from amazonia.managed_code import worker_tools
from amazonia.storage import Blocked


def test_local_visual_inspection_of_synthetic_image_and_pdf(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    pytest.importorskip("pypdfium2")
    image = Image.new("RGB", (120, 80), "white")
    image.paste("black", (15, 15, 75, 50))
    png = tmp_path / "plot.png"
    pdf = tmp_path / "report.pdf"
    image.save(png)
    image.save(pdf, format="PDF", save_all=True, append_images=[image])
    tools = {tool.__name__: tool for tool in worker_tools(tmp_path, False)}
    inspected = tools["inspect_artifact"]("plot.png", preview=True)
    assert inspected["format"] == "PNG" and inspected["raster_width"] == 120
    assert inspected["sampled_channel_extrema"] == [[0, 255]] * 3
    assert len(set(inspected["luminance_preview"])) > 1
    assert inspected["sha256"] == hashlib.sha256(png.read_bytes()).hexdigest()
    assert "luminance_preview" not in inspect_file(png)
    report = inspect_file(pdf, page=2, include_text=True)
    assert report["format"] == "PDF" and report["pages"] == 2 and report["page"] == 2
    assert report["text_characters"] == 0
    with pytest.raises(Blocked, match="does not exist"):
        inspect_file(pdf, page=3)
    with pytest.raises(Blocked, match="outside"):
        tools["inspect_artifact"]("../private.pdf")
