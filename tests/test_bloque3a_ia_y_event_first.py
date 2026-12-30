"""Tests unitarios offline para el Bloque 3A: ia_clientes, Vision V3 y pre-filtro RMS."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

import detector_fps_audio
import detector_jugadas
import ia_clientes
import main as main_mod
import titulos_ia
import transcripcion


def _http_err(code: int, body: str, url: str = "https://example.invalid/v1") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        url,
        code,
        f"HTTP {code}",
        {},
        io.BytesIO(body.encode("utf-8")),
    )


def test_401_bloquea_por_hash_de_api_key_y_desbloquea_al_cambiar(monkeypatch):
    estado = {"key": "KEY_MALA", "llamadas": []}

    def _fake_build():
        return (
            [
                {
                    "name": "groq",
                    "key": estado["key"],
                    "base_url": "https://api.groq.com/openai/v1",
                    "models": ["llama-test"],
                    "limits": {},
                }
            ],
            [],
        )

    def _fake_http(prov, modelo, contenido, temperature, max_tokens, timeout, thinking_budget=None):
        estado["llamadas"].append(prov["key"])
        if prov["key"] == "KEY_MALA":
            raise _http_err(401, '{"error":"invalid_api_key"}')
        return "ok-con-key-nueva", "stop", 42

    monkeypatch.setattr(ia_clientes, "_construir_proveedores_llm", _fake_build)
    monkeypatch.setattr(ia_clientes, "_llm_http_chat", _fake_http)

    # 1) KEY_MALA recibe 401 -> se bloquea solo esa clave
    txt1, _ = ia_clientes._llm_chat("hola", etiqueta="t1")
    assert txt1 is None
    assert estado["llamadas"] == ["KEY_MALA"]

    # 2) Reintento con KEY_MALA -> saltea sin llamar HTTP
    txt2, _ = ia_clientes._llm_chat("hola", etiqueta="t2")
    assert txt2 is None
    assert estado["llamadas"] == ["KEY_MALA"]

    # 3) Cambiar a KEY_BUENA -> desbloqueado inmediatamente sin reiniciar
    estado["key"] = "KEY_BUENA"
    txt3, fuente3 = ia_clientes._llm_chat("hola", etiqueta="t3")
    assert txt3 == "ok-con-key-nueva"
    assert fuente3 == "groq/llama-test"
    assert estado["llamadas"] == ["KEY_MALA", "KEY_BUENA"]


def test_gemini_nativo_preserva_cuerpo_httperror_en_400(monkeypatch):
    cuerpo_orig = '{"error":{"code":400,"message":"bad payload format"}}'

    def _fake_urlopen(req, timeout=None):
        raise _http_err(400, cuerpo_orig, url=req.full_url)

    monkeypatch.setattr(ia_clientes.urllib.request, "urlopen", _fake_urlopen)
    prov = {"name": "gemini", "key": "K1", "headers": {}}

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        ia_clientes._llm_gemini_nativo(
            prov,
            "gemini-2.5-flash",
            "hola",
            temperature=0.2,
            max_tokens=256,
            timeout=5.0,
            thinking_budget=0,
        )

    assert exc_info.value.code == 400
    assert "bad payload format" in exc_info.value.read().decode("utf-8")


def test_ronda2_429_no_cancelada_por_error_no_429_de_secundario(monkeypatch):
    intentos_gem = {"n": 0}
    reloj = {"t": 1000.0}
    sleeps: list[float] = []

    def _fake_time():
        return reloj["t"]

    def _fake_sleep(s: float):
        sleeps.append(float(s))
        reloj["t"] += float(s) + 1.0

    def _fake_build():
        return (
            [
                {"name": "gemini", "key": "KG", "models": ["gemini-3.6-flash"], "limits": {}},
                {"name": "groq", "key": "KQ", "models": ["llama-test"], "limits": {}},
            ],
            [],
        )

    def _fake_http(prov, modelo, contenido, temperature, max_tokens, timeout, thinking_budget=None):
        if prov["name"] == "gemini":
            intentos_gem["n"] += 1
            if intentos_gem["n"] == 1:
                raise _http_err(429, '{"error":"rate_limit", "retryDelay": "3s"}')
            return "respuesta-ronda-2", "stop", 50
        raise _http_err(404, '{"error":"model not found"}')

    monkeypatch.setattr(ia_clientes, "_construir_proveedores_llm", _fake_build)
    monkeypatch.setattr(ia_clientes, "_llm_http_chat", _fake_http)
    monkeypatch.setattr(ia_clientes.time, "time", _fake_time)
    monkeypatch.setattr(ia_clientes.time, "sleep", _fake_sleep)
    monkeypatch.setattr(ia_clientes._ENFRIAMIENTO_429, "_clock", _fake_time)

    txt, fuente = ia_clientes._llm_chat("hola", etiqueta="r429")
    assert txt == "respuesta-ronda-2"
    assert fuente == "gemini/gemini-3.6-flash"
    assert intentos_gem["n"] == 2
    assert sleeps


def test_modo_rapido_respeta_max_out_y_reintenta_oserror(monkeypatch):
    vistos: list[int] = []
    intentos = {"n": 0}

    def _fake_build():
        return (
            [
                {
                    "name": "groq",
                    "key": "KQ",
                    "models": ["llama-cap"],
                    "limits": {"max_out": 1024},
                }
            ],
            [],
        )

    def _fake_http(prov, modelo, contenido, temperature, max_tokens, timeout, thinking_budget=None):
        vistos.append(int(max_tokens))
        intentos["n"] += 1
        if intentos["n"] == 1:
            raise TimeoutError("timeout transitorio")
        return "ok-tras-retry", "stop", 30

    monkeypatch.setattr(ia_clientes, "_construir_proveedores_llm", _fake_build)
    monkeypatch.setattr(ia_clientes, "_llm_http_chat", _fake_http)
    monkeypatch.setattr(ia_clientes.time, "sleep", lambda *_: None)

    txt, fuente = ia_clientes._llm_chat("hola", max_tokens=512, preferir_flash=True, etiqueta="cap")
    assert txt == "ok-tras-retry"
    assert fuente == "groq/llama-cap"
    assert intentos["n"] == 2
    assert vistos == [1024, 1024]


def test_uso_ia_atomico_y_grilla_vision_v3_limpia_en_error_y_respeta_cupo(monkeypatch, tmp_path):
    # 1) Escritura atómica de uso_ia.json sin residuos .tmp
    uso_file = tmp_path / "uso_ia.json"
    monkeypatch.setattr(ia_clientes, "_USO_PATH", uso_file)
    monkeypatch.setattr(ia_clientes, "_USO", None)
    ia_clientes._registrar_uso({"name": "gemini", "limits": {}}, "gemini-3.6-flash", 123)
    assert uso_file.is_file()
    assert not list(tmp_path.glob("uso_ia.json.*.tmp"))
    datos_uso = json.loads(uso_file.read_text(encoding="utf-8"))
    assert datos_uso["uso"]["gemini/gemini-3.6-flash"] == {"req": 1, "tok": 123}

    # 2) Limpieza de grilla.jpg dentro de try/finally ante excepción inesperada
    grilla_file = tmp_path / "grilla_v3.jpg"
    grilla_file.write_bytes(b"\xff\xd8\xff\xd9")

    monkeypatch.setattr(
        ia_clientes,
        "extraer_grilla_vision_pelea",
        lambda *a, **k: (grilla_file, [0.0, 2.0, 4.0]),
    )
    monkeypatch.setattr(ia_clientes, "_reservar_cupo", lambda *a, **k: True)

    def _boom_http(*a, **k):
        raise RuntimeError("fallo inesperado")

    monkeypatch.setattr(ia_clientes, "_llm_http_chat", _boom_http)

    corte = {"inicio": 10.0, "fin": 25.0, "champion": "Aatrox", "tipo_evento": "Solokill"}
    cfg = {"proveedores": {"gemini": "KG_TEST"}}
    ia_clientes.analizar_jugada_vision_unificada(tmp_path / "vod.mp4", corte, 100.0, config=cfg, usar_cache=False)
    assert not grilla_file.exists()

    # 3) Si _reservar_cupo devuelve False, Vision V3 saltea el modelo sin llamar HTTP
    grilla_file2 = tmp_path / "grilla_v3_2.jpg"
    grilla_file2.write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setattr(
        ia_clientes,
        "extraer_grilla_vision_pelea",
        lambda *a, **k: (grilla_file2, [0.0, 2.0, 4.0]),
    )
    monkeypatch.setattr(ia_clientes, "_reservar_cupo", lambda *a, **k: False)
    http_llamado = {"n": 0}
    monkeypatch.setattr(
        ia_clientes,
        "_llm_http_chat",
        lambda *a, **k: http_llamado.__setitem__("n", http_llamado["n"] + 1),
    )

    ia_clientes.analizar_jugada_vision_unificada(tmp_path / "vod.mp4", corte, 100.0, config=cfg, usar_cache=False)
    assert http_llamado["n"] == 0
    assert not grilla_file2.exists()


def test_detector_jugadas_tope_pre_vision_y_no_doble_pasada(monkeypatch, tmp_path):
    cortes_muchos = [
        {
            "inicio": float(i * 40),
            "fin": float(i * 40 + 20),
            "score": float(5.0 + (i % 5)),
            "champion": "Rumble",
            "tipo_evento": "Solokill",
            "titulo": f"jugada {i}",
            "game_id": "G1",
        }
        for i in range(45)
    ]
    llamadas_vis: list[dict] = []

    def _fake_vis(vod, corte, dur, config=None, dialogo=""):
        llamadas_vis.append(corte)
        return dict(corte)  # no refina -> antes disparaba 2da pasada en main.py

    ev_dir = tmp_path / "Eventos_LoL"
    ev_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(detector_jugadas, "EVENTOS_LOL_DIR", ev_dir)
    monkeypatch.setattr(detector_jugadas, "USAR_CLIENTE_LOL", True)
    monkeypatch.setattr(detector_jugadas, "_obtener_inicio_vod_epoch", lambda *a, **k: (0.0, "test"))
    monkeypatch.setattr(detector_jugadas, "_cargar_partidas_cliente", lambda *a, **k: [{"meta": {}, "eventos": []}])
    monkeypatch.setattr(
        detector_jugadas,
        "_extraer_eventos_cliente",
        lambda *a, **k: [
            {"game_id": "G1", "etiqueta": f"Solokill {i}", "vod_sec": float(i * 40), "champion": "Rumble"}
            for i in range(45)
        ],
    )
    monkeypatch.setattr(detector_jugadas, "_agrupar_eventos_riot", lambda *a, **k: [dict(c) for c in cortes_muchos])
    monkeypatch.setattr(
        detector_jugadas,
        "_cargar_config_seguro",
        lambda: {"max_clips_por_vod": 6, "vision": True},
    )
    monkeypatch.setattr(detector_jugadas, "VISION_ACTIVADA", True)
    monkeypatch.setattr(detector_jugadas, "TRANSCRIBIR_VENTANAS", False)
    monkeypatch.setattr(detector_jugadas, "analizar_jugada_vision_unificada", _fake_vis)
    monkeypatch.setattr(detector_jugadas, "enriquecer_jugadas_con_ia", lambda *a, **k: None)
    monkeypatch.setattr(detector_jugadas, "_helper_modular", lambda *a, **k: None)
    monkeypatch.setattr(detector_jugadas, "esperar_si_pausado", lambda *a, **k: None)

    res, _ = detector_jugadas.obtener_cortes_cliente(tmp_path / "vod.mp4", 3600.0)
    assert len(llamadas_vis) <= 16  # max(6 * 2, 16)
    assert res
    assert all(c.get("vision_intentada") is True for c in res)

    # main.procesar_vod no debe volver a llamar Vision V3 si corte tiene vision_intentada=True
    vod = tmp_path / "vod_test.mp4"
    vod.write_bytes(b"mp4")
    srt = tmp_path / "vod_test.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nhola\n", encoding="utf-8")
    corte_intentado = {
        "inicio": 10.0,
        "fin": 28.0,
        "titulo": "Solokill",
        "score": 8.0,
        "refinado_vision": False,
        "vision_intentada": True,
        "ya_tiene_margen": True,
    }
    segunda_llamada = {"n": 0}
    monkeypatch.setattr(main_mod, "obtener_duracion_video", lambda *a, **k: 60.0)
    monkeypatch.setattr(main_mod, "cargar_cortes_cache", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "guardar_cortes_cache", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "VISION_ACTIVADA", True)
    monkeypatch.setattr(main_mod, "_cargar_config_seguro", lambda: {"perfil_juego": "lol", "vision": True, "score_minimo": 6.0})
    monkeypatch.setattr(main_mod, "esperar_si_pausado", lambda *a, **k: None)
    monkeypatch.setattr(detector_jugadas, "obtener_cortes_cliente", lambda *a, **k: ([corte_intentado], srt))
    monkeypatch.setattr(
        ia_clientes,
        "analizar_jugada_vision_unificada",
        lambda *a, **k: segunda_llamada.__setitem__("n", segunda_llamada["n"] + 1),
    )
    monkeypatch.setattr(main_mod, "generar_clip_ffmpeg", lambda *a, **k: (tmp_path / "out.mp4"))
    (tmp_path / "out.mp4").write_bytes(b"mp4")
    monkeypatch.setattr(main_mod, "inyectar_overlays_clip", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "guardar_metadatos", lambda *a, **k: tmp_path / "metadata.json")

    main_mod.procesar_vod({"video": vod, "srt": srt})
    assert segunda_llamada["n"] == 0


def test_main_usa_prefiltro_rms_para_lol_sin_logger(monkeypatch, tmp_path):
    vod = tmp_path / "vod_lol.mp4"
    vod.write_bytes(b"mp4")
    srt_dir = tmp_path / "vent_out"
    srt_dir.mkdir()
    srt_vent = srt_dir / "vent.srt"
    srt_vent.write_text("1\n00:00:10,000 --> 00:00:12,000\nulti\n", encoding="utf-8")

    llamadas = {"rms": 0, "vent": 0, "full": 0}
    monkeypatch.setattr(main_mod, "buscar_srt", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "obtener_duracion_video", lambda *a, **k: 600.0)
    monkeypatch.setattr(main_mod, "cargar_cortes_cache", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "guardar_cortes_cache", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "_cargar_config_seguro", lambda: {"perfil_juego": "lol"})
    monkeypatch.setattr(detector_jugadas, "obtener_cortes_cliente", lambda *a, **k: ([], None))

    def _fake_rms(*a, **k):
        llamadas["rms"] += 1
        return [(10.0, 40.0)]

    def _fake_vent(*a, **k):
        llamadas["vent"] += 1
        return srt_vent

    def _fake_full(*a, **k):
        llamadas["full"] += 1
        raise AssertionError("No debería transcribir el VOD completo si RMS detectó ventanas")

    monkeypatch.setattr(detector_fps_audio, "detectar_ventanas_energia_audio", _fake_rms)
    monkeypatch.setattr(transcripcion, "transcribir_ventanas", _fake_vent)
    monkeypatch.setattr(main_mod, "generar_srt_nativo", _fake_full)
    monkeypatch.setattr(main_mod, "obtener_cortes_cohere", lambda *a, **k: [])

    main_mod.procesar_vod({"video": vod, "srt": None})
    assert llamadas["rms"] == 1
    assert llamadas["vent"] == 1
    assert llamadas["full"] == 0


def test_titulos_ia_failover_con_key_explicita_fallida(monkeypatch):
    def _fail_direct(*a, **k):
        raise RuntimeError("429 quota exceeded")

    monkeypatch.setattr(titulos_ia, "_llamar_gemini", _fail_direct)
    llamado_chat = {"n": 0}

    def _fake_chat(*a, **k):
        llamado_chat["n"] += 1
        return "Gancho uno limpio\nGancho dos brutal\nGancho tres épico", "groq/llama-test"

    monkeypatch.setattr(ia_clientes, "_llm_chat", _fake_chat)
    res = titulos_ia.generar_opciones_titulo(
        "outplay 1v2 en top",
        cantidad=3,
        api_key="KEY_EXPLICITA_FALLIDA",
    )
    assert llamado_chat["n"] == 1
    assert len(res) == 3
