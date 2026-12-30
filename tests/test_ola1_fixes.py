"""Tests unitarios offline para las correcciones quirúrgicas de la Ola 1."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import numpy as np
import pytest

import banco_estilo
import crear_paquete_tester
import detector_fps_audio
import gameplay_largo
import generador_copy
import gui
import main as main_mod
import publicador
import render_graficos
import subtitulos_ass
import ui.config as ui_config
import updater


def test_render_graficos_tempfile_y_escapado_apostrofes(tmp_path):
    assert hasattr(render_graficos, "tempfile")
    ruta = tmp_path / "K'Sante Game 1" / "Kai'Sa.ass"
    esc = render_graficos._escapar_ruta_ffmpeg_sub(ruta)
    assert "\\:" in esc
    assert "'\\\\\\''" in esc
    assert "K'\\\\\\''Sante" in esc
    assert "Kai'\\\\\\''Sa" in esc


def test_detector_fps_audio_short_reads_sin_deriva(monkeypatch, tmp_path):
    fake_video = tmp_path / "fake.mp4"
    fake_video.write_bytes(b"mp4")
    sr = 8000
    ventana_s = 0.5
    total_s = 20
    muestras = np.full(sr * total_s, 100, dtype=np.int16)
    # Pico claro entre 10.0s y 13.0s
    muestras[sr * 10 : sr * 13] = 12000
    raw = muestras.tobytes()

    # Patrón irregular de lecturas parciales (< bytes_bloque = 8000) y chunks grandes
    tamanos = [1000, 3500, 5000, 1200, 11000, 7999, 2500]
    estado = {"pos": 0, "idx": 0}

    class _FakeStdout:
        def read(self, n):
            pos = estado["pos"]
            if pos >= len(raw):
                return b""
            tam = min(n, tamanos[estado["idx"] % len(tamanos)])
            estado["idx"] += 1
            chunk = raw[pos : pos + tam]
            estado["pos"] = pos + len(chunk)
            return chunk

        def close(self):
            pass

    class _FakeProc:
        def __init__(self, *args, **kwargs):
            self.stdout = _FakeStdout()

        def poll(self):
            return 0

        def kill(self):
            pass

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(detector_fps_audio.subprocess, "Popen", _FakeProc)

    ventanas = detector_fps_audio.detectar_ventanas_energia_audio(
        fake_video,
        duracion_total=float(total_s),
        ventana_s=ventana_s,
        pre_s=2.5,
        post_s=2.5,
        min_sep_s=5.0,
        max_ventanas=4,
    )
    assert len(ventanas) >= 1
    ini, fin = ventanas[0]
    assert ini <= 10.5 and fin >= 12.5


def test_crear_paquete_tester_excluye_config_crudo_y_logs_internos(tmp_path):
    app = tmp_path / "App"
    clipslol = app / "ClipsLoL"
    (clipslol / "logs").mkdir(parents=True)
    (clipslol / "ClipsLoL.exe").write_bytes(b"exe")
    (clipslol / "motor.exe").write_bytes(b"motor")
    (clipslol / "config.json").write_text(
        json.dumps({"proveedores": {"gemini": "SECRETO_CRUDO_INTERNO"}}),
        encoding="utf-8",
    )
    (clipslol / "logs" / "debug.log").write_text("traza interna", encoding="utf-8")
    (clipslol / "logs" / "historial_ganchos.json").write_text('["privado"]', encoding="utf-8")

    (app / "token_extra.json").write_text('{"token": "abc"}', encoding="utf-8")
    (app / ".env.local").write_text("GEMINI_API_KEY=SECRETO_ENV", encoding="utf-8")
    (app / "sesion.cortes.json").write_text("{}", encoding="utf-8")
    (app / "config.json").write_text(
        json.dumps(
            {
                "proveedores": {"gemini": "SECRETO_RAIZ"},
                "webhook_discord": "https://discord.com/api/webhooks/123/abc",
                "url_kick": "https://kick.com/mi_canal",
                "url_tiktok": "https://www.tiktok.com/@mi_user",
                "cookie_sesion": "VAL_PRIV",
            }
        ),
        encoding="utf-8",
    )

    salida = tmp_path / "kira_clips.zip"
    crear_paquete_tester.construir_paquete_tester(app, salida)

    with zipfile.ZipFile(salida) as zf:
        names = zf.namelist()
        assert names.count("ClipsLoL/config.json") == 1
        assert "token_extra.json" not in names
        assert ".env.local" not in names
        assert "sesion.cortes.json" not in names
        assert not any(n.startswith("ClipsLoL/logs/") for n in names)

        for n in names:
            if n.endswith("/"):
                continue
            blob = zf.read(n)
            assert b"SECRETO_CRUDO_INTERNO" not in blob
            assert b"SECRETO_RAIZ" not in blob
            assert b"SECRETO_ENV" not in blob

        cfg_out = json.loads(zf.read("ClipsLoL/config.json").decode("utf-8"))
        assert cfg_out["proveedores"]["gemini"] == ""
        assert cfg_out["webhook_discord"] == ""
        assert cfg_out["url_kick"] == ""
        assert cfg_out["url_tiktok"] == ""
        assert cfg_out["cookie_sesion"] == ""


def test_publicador_guardar_registro_atomico_y_propaga_error(monkeypatch, tmp_path):
    reg_path = tmp_path / "publicaciones.json"
    bak_path = tmp_path / "publicaciones.json.bak"
    original = {"clips": {"old": {"youtube": {"estado": "publicado"}}}}
    reg_path.write_text(json.dumps(original), encoding="utf-8")
    monkeypatch.setattr(publicador, "REGISTRO_PATH", reg_path)

    real_replace = os.replace
    estado_en_replace = {}

    def _spy_replace(src, dst):
        if Path(dst) == reg_path:
            estado_en_replace["vivo_existe"] = reg_path.exists()
            estado_en_replace["bak_existe"] = bak_path.exists()
            estado_en_replace["bak_contenido"] = json.loads(bak_path.read_text(encoding="utf-8"))
        return real_replace(src, dst)

    monkeypatch.setattr(publicador.os, "replace", _spy_replace)
    nuevo = {"clips": {"old": {"youtube": {"estado": "publicado"}}, "new": {"tiktok": {"estado": "pendiente"}}}}
    publicador._guardar_registro(nuevo)

    assert estado_en_replace["vivo_existe"] is True
    assert estado_en_replace["bak_existe"] is True
    assert estado_en_replace["bak_contenido"] == original
    assert json.loads(reg_path.read_text(encoding="utf-8")) == nuevo

    # Si os.replace falla persistentemente, debe propagar OSError y preservar el archivo vivo
    def _fail_replace(src, dst):
        raise PermissionError("locked")

    monkeypatch.setattr(publicador.os, "replace", _fail_replace)
    monkeypatch.setattr(publicador.time, "sleep", lambda *_: None)
    with pytest.raises(OSError):
        publicador._guardar_registro({"clips": {"corrupt": {}}})
    assert json.loads(reg_path.read_text(encoding="utf-8")) == nuevo


def test_auto_rellenar_cola_usa_bak_y_no_reencola_si_ambos_corruptos(monkeypatch, tmp_path):
    base = tmp_path
    listos = base / "Clips_Listos"
    cola = base / "Clips_Para_Publicar"
    listos.mkdir(parents=True)
    cola.mkdir(parents=True)

    for nombre, score in (("already", 10), ("fresh", 8)):
        c = listos / nombre
        c.mkdir()
        (c / "video.mp4").write_bytes(b"mp4")
        (c / "metadata.json").write_text(json.dumps({"score": score}), encoding="utf-8")

    # Caso A: publicaciones.json corrupto pero .bak válido marca "already" como publicado
    (base / "publicaciones.json").write_text("{corrupto", encoding="utf-8")
    (base / "publicaciones.json.bak").write_text(
        json.dumps({"clips": {"already": {"youtube": {"estado": "publicado"}}}}),
        encoding="utf-8",
    )

    import generador_copy as _gc

    monkeypatch.setattr(_gc, "extraer_contexto_clip", lambda clip: {})
    monkeypatch.setattr(
        _gc,
        "generar_opciones_copy",
        lambda *a, **k: [{"titulo_yt": "T", "descripcion_yt": "D", "caption_tiktok": "C"}],
    )
    monkeypatch.setattr(publicador, "generador_copy", _gc)
    monkeypatch.setattr(publicador, "BASE_DIR", base)
    monkeypatch.setattr(publicador, "REGISTRO_PATH", base / "publicaciones.json")

    res = publicador.auto_rellenar_cola_desde_listos(base, {"auto_rellenar_cola": True, "puntaje_minimo_auto": 0})
    assert res is not None
    assert (cola / "fresh").exists()
    assert not (cola / "already").exists()

    # Caso B: ambos corruptos -> no debe mover nada a la cola
    (cola / "fresh").rename(listos / "fresh")
    (base / "publicaciones.json.bak").write_text("{tambien_corrupto", encoding="utf-8")
    res2 = publicador.auto_rellenar_cola_desde_listos(base, {"auto_rellenar_cola": True, "puntaje_minimo_auto": 0})
    assert res2 is None
    assert not any(cola.iterdir())


def test_banco_estilo_preserva_rendimiento_propio_insights(tmp_path):
    ruta = tmp_path / "banco_estilo.json"
    data = banco_estilo.cargar_banco_estilo(ruta)
    data["rendimiento_propio"] = {
        "actualizado": "2026-12-30T00:00:00",
        "top_titulos": [{"titulo": "Outplay 1v2", "vistas": 12000, "likes": 900}],
        "insights": {"campeon_top": "Rumble", "duracion_prom_s": 21.5, "muestra": 10},
    }
    banco_estilo.guardar_banco_estilo(data, ruta)

    recargado = banco_estilo.cargar_banco_estilo(ruta)
    assert recargado["rendimiento_propio"]["insights"] == {
        "campeon_top": "Rumble",
        "duracion_prom_s": 21.5,
        "muestra": 10,
    }


def test_generador_copy_preserva_perfil_valorant_y_agentes(monkeypatch, tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "perfil_juego": "valorant",
                "estilo_copy": "mixto",
                "hashtags_base": ["#Valorant", "#Gaming"],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(generador_copy, "BASE_DIR", tmp_path)
    cfg = generador_copy.config_copy()
    assert cfg["perfil_juego"] == "valorant"

    opciones = generador_copy.generar_opciones_copy(
        {"campeon": "Jett", "jugada": "Ace 1v4"},
        config=cfg,
        base_dir=tmp_path,
        historial={"titulos": [], "ganchos": []},
    )
    assert len(opciones) == 3
    assert any("Jett" in op["titulo_yt"] or "jett" in op["caption_tiktok"].lower() for op in opciones)

    copy_unico = generador_copy.generar_copy_clip(
        {"campeon": "Reyna", "jugada": "Clutch 1v3"},
        config=cfg,
        base_dir=tmp_path,
        historial={"titulos": [], "ganchos": []},
    )
    assert "#reyna" in copy_unico["hashtags"].lower()


def test_bonus_ola1_invariantes(tmp_path):
    # gui.entorno_desde_config condiciona USAR_CLIENTE_LOL
    assert gui.entorno_desde_config({"perfil_juego": "lol"})["USAR_CLIENTE_LOL"] == "1"
    assert gui.entorno_desde_config({"perfil_juego": "valorant"})["USAR_CLIENTE_LOL"] == "0"
    assert gui.entorno_desde_config({"perfil_juego": "tft"})["USAR_CLIENTE_LOL"] == "0"
    assert gui.entorno_desde_config({"perfil_juego": "generico"})["USAR_CLIENTE_LOL"] == "0"

    # gameplay_largo.cargar_plan_cortes tolera JSON corrupto
    plan_corrupto = tmp_path / "plan.cortes.json"
    plan_corrupto.write_text("{roto", encoding="utf-8")
    assert gameplay_largo.cargar_plan_cortes(str(plan_corrupto)) == {}

    # subtitulos_ass.aplicar_glosario_lol usa caché por contenido
    assert subtitulos_ass.aplicar_glosario_lol("yaso", {"yaso": "Yasuo"}) == "Yasuo"
    assert subtitulos_ass.aplicar_glosario_lol("yaso", {"yaso": "Yone"}) == "Yone"

    # main._calcular_momentos_rel devuelve timestamps relativos dentro de [0, dur]
    assert main_mod._calcular_momentos_rel({"inicio": 100.0, "fin": 120.0, "momentos": [95.0, 108.5, 118.25, 125.0]}) == [
        8.5,
        18.25,
    ]

    # ui.config expone CYAN sin NameError
    assert hasattr(ui_config, "CYAN")
