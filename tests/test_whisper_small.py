import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import main
import transcripcion


def test_carga_whisper_small_int8_vad_prompt(tmp_path, monkeypatch):
    seg = MagicMock()
    seg.start = 0.0
    seg.end = 1.0
    seg.text = "ulti flash"
    info = MagicMock()
    info.duration = 1.0

    model = MagicMock()
    model.transcribe.return_value = ([seg], info)

    monkeypatch.setattr(transcripcion, "_FW_MODEL_CACHE", {})
    monkeypatch.setattr(transcripcion, "_vad_disponible", lambda: True)
    expected_threads = max(2, min(6, (os.cpu_count() or 4) // 2 or 2))

    t0 = time.monotonic()
    with patch("faster_whisper.WhisperModel", return_value=model) as MockModel:
        video = tmp_path / "video.mp4"
        video.write_bytes(b"")
        srt = tmp_path / "out.srt"
        main._transcribir_fasterwhisper(video, srt)
    elapsed = time.monotonic() - t0

    assert elapsed < 1.0
    MockModel.assert_called_once_with("small", device="cpu", compute_type="int8", cpu_threads=expected_threads)
    assert model.transcribe.called
    kwargs = model.transcribe.call_args.kwargs
    assert kwargs.get("language") == "es"
    assert kwargs.get("vad_filter") is True
    assert kwargs.get("initial_prompt") == main.WHISPER_INITIAL_PROMPT
    assert "Zaahen" in kwargs["initial_prompt"]
    assert srt.exists()
