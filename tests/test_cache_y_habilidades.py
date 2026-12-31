import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

import cache_analisis
import habilidades_hud
import ia_clientes
import radar_camara
import render_graficos


def _crear_frame_barra(q_lista=False, w_roja=False):
    """Genera un frame BGR 42x180 simulando la barra Q..R."""
    h, w = habilidades_hud.REGION[3], habilidades_hud.REGION[2]
    frame = np.full((h, w, 3), 25, dtype=np.uint8)
    sx, sy, sw, sh = habilidades_hud.SLOTS["Q"]
    if q_lista:
        # Q lista: interior brillante
        frame[sy + 4:sy + sh - 4, sx + 4:sx + sw - 4] = (40, 180, 220)
    else:
        # Q en cooldown: interior azul oscuro
        frame[sy + 4:sy + sh - 4, sx + 4:sx + sw - 4] = (140, 70, 20)
    # W con tinte rojo (muerte/silencio)
    if w_roja:
        wx, wy, ww, wh = habilidades_hud.SLOTS["W"]
        frame[wy + 4:wy + wh - 4, wx + 4:wx + ww - 4] = (20, 20, 220)
    return frame


def test_cache_analisis_roundtrip_invalidacion_y_corrupto(tmp_path, monkeypatch):
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"abc123")

    k1 = cache_analisis.clave_analisis("vision_v3", video, 10.0, 30.0, extra={"champ": "Jax"})
    assert cache_analisis.cargar_cache_analisis(k1) is None

    saved = cache_analisis.guardar_cache_analisis(k1, {"ok": True, "vals": [1, 2, 3]})
    assert saved is not None and saved.is_file()
    assert cache_analisis.cargar_cache_analisis(k1) == {"ok": True, "vals": [1, 2, 3]}

    # Invalidación por cambio de inicio, fin, extra y tamaño de archivo
    assert cache_analisis.clave_analisis("vision_v3", video, 10.5, 30.0, extra={"champ": "Jax"}) != k1
    assert cache_analisis.clave_analisis("vision_v3", video, 10.0, 31.0, extra={"champ": "Jax"}) != k1
    assert cache_analisis.clave_analisis("vision_v3", video, 10.0, 30.0, extra={"champ": "Rumble"}) != k1
    video.write_bytes(b"abc123456789")
    assert cache_analisis.clave_analisis("vision_v3", video, 10.0, 30.0, extra={"champ": "Jax"}) != k1

    # JSON corrupto devuelve None
    saved.write_text("{json roto", encoding="utf-8")
    assert cache_analisis.cargar_cache_analisis(k1) is None

    # Bypass por variable de entorno
    monkeypatch.setenv("CLIPSLOL_SIN_CACHE_ANALISIS", "1")
    assert cache_analisis.guardar_cache_analisis(k1, {"ok": False}) is None
    assert cache_analisis.cargar_cache_analisis(k1) is None


def test_vision_v3_usa_cache_y_evita_segunda_llamada_ia(tmp_path, monkeypatch):
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"video-bytes")
    grilla_fake = tmp_path / "grilla.jpg"

    contadores = {"grilla": 0, "llm": 0}

    def fake_grilla(vp, wi, wf, out_path, paso_s=2.0, ancho_celda=360):
        contadores["grilla"] += 1
        grilla_fake.write_bytes(b"\xff\xd8\xff\xe0fakejpg")
        return grilla_fake, [wi + i * 2.0 for i in range(6)]

    def fake_llm(*a, **k):
        contadores["llm"] += 1
        payload = {
            "frame_inicio": 1,
            "frame_fin": 4,
            "score_visual": 8.4,
            "gancho_real": "ulteo a tres en top",
            "cta_cierre": "Adivinas el elo",
            "titulo_corto": "Outplay Jax",
            "descripcion": "Pelea ganada en toplane.",
        }
        return json.dumps(payload), "stop", 500

    monkeypatch.setattr(ia_clientes, "extraer_grilla_vision_pelea", fake_grilla)
    monkeypatch.setattr(ia_clientes, "_llm_http_chat", fake_llm)
    monkeypatch.setattr(ia_clientes, "_parte_imagen", lambda p: {"type": "image_url", "url": "data:x"})
    monkeypatch.setattr(ia_clientes, "_llm_bloqueado", lambda *a, **k: False)
    ia_clientes._ENFRIAMIENTO_429 = getattr(ia_clientes, "_ENFRIAMIENTO_429")

    cfg = {"proveedores": {"gemini": "fake-key-test"}}
    corte1 = {"inicio": 20.0, "fin": 36.0, "momentos": [30.0], "champion": "Jax", "tipo_evento": "Solokill"}
    res1 = ia_clientes.analizar_jugada_vision_unificada(video, dict(corte1), 120.0, config=cfg)

    assert contadores["grilla"] == 1
    assert contadores["llm"] == 1

    # 2ª llamada incluso sin API keys debe reutilizar el caché
    res2 = ia_clientes.analizar_jugada_vision_unificada(video, dict(corte1), 120.0, config={})
    assert contadores["grilla"] == 1
    assert contadores["llm"] == 1
    assert res2["inicio"] == res1["inicio"]
    assert res2["fin"] == res1["fin"]
    assert res2.get("score") == res1.get("score")
    assert res2.get("gancho_overlay") == res1.get("gancho_overlay")


def test_radar_camara_trayectoria_usa_cache(tmp_path, monkeypatch):
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"vod")
    llamadas = {"n": 0}

    def fake_analizar(*a, **k):
        llamadas["n"] += 1
        return {
            "trayectoria": [
                {"t": 0.0, "x": 100.0},
                {"t": 1.0, "x": 320.0},
                {"t": 2.0, "x": 450.0},
            ]
        }

    monkeypatch.setattr(radar_camara, "analizar", fake_analizar)
    pts1 = radar_camara.obtener_trayectoria_clip(video, 10.0, 20.0, fps=15, seguir_dano=True)
    assert llamadas["n"] == 1
    assert len(pts1) >= 2

    pts2 = radar_camara.obtener_trayectoria_clip(video, 10.0, 20.0, fps=15, seguir_dano=True)
    assert llamadas["n"] == 1
    assert pts2 == pts1

    # Cambiar seguir_dano o rango invalida la clave
    radar_camara.obtener_trayectoria_clip(video, 10.0, 20.0, fps=15, seguir_dano=False)
    assert llamadas["n"] == 2
    radar_camara.obtener_trayectoria_clip(video, 11.0, 20.0, fps=15, seguir_dano=False)
    assert llamadas["n"] == 3


def test_habilidades_detectar_casts_sintetico_y_cache(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"vod")

    # 35 frames (~2.3s a 15 fps):
    # - 0..4: Q lista -> 5..12: Q en CD (cast #1 en i=5)
    # - 13..15: Q lista -> 16..23: Q en CD dentro del debounce (0.73s < 1.0s, descartado)
    # - En W (i=10..20): tinte rojo -> descartado
    frames = []
    for i in range(35):
        q_lista = (0 <= i <= 4) or (13 <= i <= 15)
        w_roja = 10 <= i <= 20
        frames.append(_crear_frame_barra(q_lista=q_lista, w_roja=w_roja))
    arr = np.stack(frames, axis=0)

    llamadas = {"leer": 0}

    def fake_leer(*a, **k):
        llamadas["leer"] += 1
        return arr

    monkeypatch.setattr(habilidades_hud, "_leer_frames", fake_leer)
    casts1 = habilidades_hud.detectar_casts(video, 0.0, 2.5)
    assert llamadas["leer"] == 1
    assert [c["tecla"] for c in casts1] == ["Q"]
    assert casts1[0]["icono"].shape[2] == 3

    # 2ª llamada reutiliza caché con ícono BGR intacto
    casts2 = habilidades_hud.detectar_casts(video, 0.0, 2.5)
    assert llamadas["leer"] == 1
    assert len(casts2) == 1
    assert casts2[0]["tecla"] == "Q"
    assert casts2[0]["t"] == casts1[0]["t"]
    assert casts2[0]["icono"].shape == casts1[0]["icono"].shape


def test_habilidades_calcular_y_pos_por_layout(monkeypatch):
    def fake_layout(cfg):
        return {"gameplay_y": cfg["fake_gp_y"]}

    monkeypatch.setattr(render_graficos, "obtener_layout_activo", fake_layout)

    assert habilidades_hud.calcular_y_pos({"fake_gp_y": 640}) == 1331
    assert habilidades_hud.calcular_y_pos({"fake_gp_y": 128}) == 1096
    assert habilidades_hud.calcular_y_pos({"fake_gp_y": 0}) == 1037
    assert habilidades_hud.calcular_y_pos({"fake_gp_y": 640, "overlay_habilidades_y": 1200}) == 1200
    assert habilidades_hud.calcular_y_pos({"fake_gp_y": 640}, y_pos=999) == 999


def test_habilidades_sidecar_y_remapear_casts(tmp_path):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    icono = np.full((36, 40, 3), (40, 160, 220), dtype=np.uint8)
    casts = [
        {"t": 2.0, "tecla": "Q", "icono": icono},
        {"t": 6.0, "tecla": "R", "icono": icono},
        {"t": 14.0, "tecla": "W", "icono": icono},
    ]
    sidecar = habilidades_hud.guardar_casts_clip(tmp_path, casts)
    assert sidecar is not None and sidecar.name == habilidades_hud.SIDECAR_CASTS

    cargados = habilidades_hud.cargar_casts_clip(tmp_path)
    assert [(c["t"], c["tecla"]) for c in cargados] == [(2.0, "Q"), (6.0, "R"), (14.0, "W")]
    assert cargados[0]["icono"].shape == (36, 40, 3)

    tramos = render_graficos._construir_tramos_velocidad(
        15.0, [6.0], acelerar_setup=True, slowmo_impacto=True
    )
    mapear = render_graficos.construir_mapeo_tiempo(15.0, tramos)
    dur_eff = float(mapear(15.0))
    rem = habilidades_hud.remapear_casts(cargados, mapear, duracion_max=dur_eff)
    assert [c["tecla"] for c in rem] == ["Q", "R", "W"]
    assert rem[0]["t"] < 2.0  # acelerado en el setup
    assert rem[1]["t"] == round(float(mapear(6.0)), 2)


def test_aplicar_overlay_habilidades_respalda_video_orig(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    clip_dir = tmp_path / "Clip_01"
    clip_dir.mkdir()
    clip = clip_dir / "video.mp4"
    clip.write_bytes(b"original-video" * 100)
    vod = tmp_path / "vod.mp4"
    vod.write_bytes(b"vod")

    icono = np.full((36, 40, 3), (10, 180, 210), dtype=np.uint8)
    monkeypatch.setattr(
        habilidades_hud,
        "detectar_casts",
        lambda *a, **k: [{"t": 1.2, "tecla": "Q", "icono": icono}],
    )

    def fake_run(cmd, *a, **k):
        Path(cmd[-1]).write_bytes(b"rendered-with-hab" * 120)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(habilidades_hud.subprocess, "run", fake_run)
    res = habilidades_hud.aplicar_overlay_habilidades(clip, vod, 0.0, 5.0)
    assert res["aplicado"] is True
    assert res["casts"] == 1
    assert (clip_dir / "video.orig.mp4").read_bytes() == b"original-video" * 100
    assert clip.read_bytes() == b"rendered-with-hab" * 120
    assert (clip_dir / habilidades_hud.SIDECAR_CASTS).is_file()


def test_vN_remapea_y_aplica_habilidades_desde_sidecar(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    clip_dir = tmp_path / "Clip_01"
    clip_dir.mkdir()
    (clip_dir / "video.orig.mp4").write_bytes(b"orig" * 200)
    (clip_dir / "video.mp4").write_bytes(b"vid" * 200)
    (clip_dir / "metadata.json").write_text(
        json.dumps({"momentos_rel": [6.0], "overlays_quemados": False}),
        encoding="utf-8",
    )
    icono = np.full((36, 40, 3), (30, 180, 220), dtype=np.uint8)
    habilidades_hud.guardar_casts_clip(clip_dir, [{"t": 2.0, "tecla": "Q", "icono": icono}, {"t": 6.0, "tecla": "R", "icono": icono}])

    monkeypatch.setattr(render_graficos, "obtener_duracion_video", lambda p: 12.0)
    monkeypatch.setattr(render_graficos, "_tiene_audio_video", lambda p: False)
    monkeypatch.setattr(render_graficos, "_detectar_encoder_video", lambda *a, **k: "libx264")
    monkeypatch.setattr(render_graficos, "_resolver_inyectar_overlays_clip", lambda: None)

    def fake_encode(ffmpeg_bin, cmd_antes, cmd_despues, **kw):
        Path(cmd_despues[-1]).write_bytes(b"v2" * 200)
        return subprocess.CompletedProcess([], 0, stdout="", stderr="")

    monkeypatch.setattr(render_graficos, "_ejecutar_ffmpeg_encode_auto", fake_encode)

    llamadas_hab = []

    def fake_render_hab(clip, casts, **kw):
        llamadas_hab.append((Path(clip), [(c["t"], c["tecla"]) for c in casts]))
        return {"aplicado": True, "casts": len(casts)}

    monkeypatch.setattr(habilidades_hud, "renderizar_casts_en_clip", fake_render_hab)

    v2 = render_graficos.generar_version_editada_clip(
        clip_dir,
        puntos_zoom=[6.0],
        acelerar_setup=True,
        aplicar_overlays=True,
        config={},
    )
    assert len(llamadas_hab) == 1
    assert llamadas_hab[0][0] == v2 / "video.mp4"
    # Con acelerar_setup=True sobre [0, 4.0] a 1.3x, t=2.0s se adelanta
    assert llamadas_hab[0][1][0][0] < 2.0
    assert (v2 / habilidades_hud.SIDECAR_CASTS).is_file()

    # Si no hay base limpia sincronizada (video.orig.mp4 ausente y overlays_quemados=True), no re-aplica
    llamadas_hab.clear()
    (clip_dir / "video.orig.mp4").unlink()
    (clip_dir / "metadata.json").write_text(
        json.dumps({"momentos_rel": [6.0], "overlays_quemados": True}),
        encoding="utf-8",
    )
    render_graficos.generar_version_editada_clip(
        clip_dir,
        puntos_zoom=[6.0],
        acelerar_setup=True,
        aplicar_overlays=True,
        config={},
    )
    assert llamadas_hab == []


def test_resolver_vod_origen_clip_metadatos_vods_y_procesados(tmp_path):
    base = tmp_path / "App"
    vods = base / "VODs"
    proc = base / "Procesados"
    clips = base / "Clips_Listos"
    vods.mkdir(parents=True)
    proc.mkdir(parents=True)
    clips.mkdir(parents=True)

    # 1) meta["vod_origen"] directo
    vod_meta = tmp_path / "custom_vod.mp4"
    vod_meta.write_bytes(b"v")
    c1 = clips / "2026-12-20 19-48-48" / "Clip_01"
    c1.mkdir(parents=True)
    assert habilidades_hud.resolver_vod_origen_clip(c1, {"vod_origen": str(vod_meta)}, base) == vod_meta

    # 2) VODs/<stem>.mp4 legacy
    vod_directo = vods / "2026-12-20 19-48-48.mp4"
    vod_directo.write_bytes(b"v")
    assert habilidades_hud.resolver_vod_origen_clip(c1, {}, base) == vod_directo
    vod_directo.unlink()

    # 3) VODs/VOD_20-12_19hs/<stem>.mp4
    ses_dir = vods / "VOD_20-12_19hs"
    ses_dir.mkdir()
    vod_ses = ses_dir / "2026-12-20 19-48-48.mp4"
    vod_ses.write_bytes(b"v")
    assert habilidades_hud.resolver_vod_origen_clip(c1, {}, base) == vod_ses
    vod_ses.unlink()

    # 4) Procesados/<stem>.mp4
    vod_proc = proc / "2026-12-20 19-48-48.mp4"
    vod_proc.write_bytes(b"v")
    assert habilidades_hud.resolver_vod_origen_clip(c1, {}, base) == vod_proc
    vod_proc.unlink()

    # 5) No existe
    assert habilidades_hud.resolver_vod_origen_clip(c1, {}, base) is None


def test_habilidades_backup_pre_hab_idempotente_y_quitar(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    clip_dir = tmp_path / "Clip_01"
    clip_dir.mkdir()
    clip = clip_dir / "video.mp4"
    bytes_orig = b"video-limpio-con-gancho" * 100
    clip.write_bytes(bytes_orig)
    (clip_dir / "metadata.json").write_text(json.dumps({"titulo": "Test"}), encoding="utf-8")

    icono = np.full((36, 40, 3), (20, 180, 220), dtype=np.uint8)
    casts = [{"t": 1.0, "tecla": "Q", "icono": icono}]
    entradas_ffmpeg = []

    def fake_run(cmd, *a, **k):
        idx_i = cmd.index("-i")
        entradas_ffmpeg.append(Path(cmd[idx_i + 1]))
        Path(cmd[-1]).write_bytes(b"video-con-hab" * 120)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(habilidades_hud.subprocess, "run", fake_run)

    r1 = habilidades_hud.renderizar_casts_en_clip(clip, casts, guardar_backup_pre_hab=True)
    assert r1["aplicado"] is True
    pre_hab = clip_dir / "video.pre_hab.mp4"
    assert pre_hab.is_file() and pre_hab.read_bytes() == bytes_orig
    assert entradas_ffmpeg[0] == clip

    # Segunda pasada usa video.pre_hab.mp4 como entrada (idempotente)
    r2 = habilidades_hud.renderizar_casts_en_clip(clip, casts, guardar_backup_pre_hab=True)
    assert r2["aplicado"] is True
    assert entradas_ffmpeg[1] == pre_hab

    # Quitar restaura el original y marca habilidades_aplicadas=False
    rq = habilidades_hud.quitar_overlay_habilidades(clip)
    assert rq["quitado"] is True
    assert clip.read_bytes() == bytes_orig
    assert not pre_hab.exists()
    meta = json.loads((clip_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["habilidades_aplicadas"] is False


def _recolectar_textos_flet(ctrl) -> list[str]:
    textos: list[str] = []
    if ctrl is None:
        return textos
    val = getattr(ctrl, "value", None)
    if isinstance(val, str) and val:
        textos.append(val)
    for attr in ("title", "subtitle", "content"):
        sub = getattr(ctrl, attr, None)
        if sub is not None:
            textos.extend(_recolectar_textos_flet(sub))
    for item in getattr(ctrl, "controls", None) or []:
        textos.extend(_recolectar_textos_flet(item))
    return textos


def test_galeria_corte_reemplaza_metadata_por_habilidades(tmp_path):
    from unittest.mock import MagicMock
    from ui import galeria

    clip_dir = tmp_path / "Clips_Listos" / "VOD_1" / "Clip_01"
    clip_dir.mkdir(parents=True)
    (clip_dir / "video.mp4").write_bytes(b"mp4")

    page = MagicMock()
    page.update = lambda *a, **k: None
    page.overlay = []
    ctx = {
        "page": page,
        "config": {},
        "log_fn": lambda *a, **k: None,
        "dispatch_ui_fn": lambda fn: fn(),
        "TIENE_VIDEO": False,
        "SIN_VENTANA": 0,
        "escanear_clips": lambda: [],
        "clips_dir_fn": lambda: tmp_path / "Clips_Listos",
        "cola_dir_fn": lambda: tmp_path / "Clips_Para_Publicar",
        "registro_path_fn": lambda: tmp_path / "publicaciones.json",
        "abrir_en_explorador": lambda *a, **k: None,
        "ubicar_binario_edicion": lambda n: n,
        "obtener_duracion_video_edicion": lambda *a, **k: 20.0,
        "recortar_video_clip": lambda *a, **k: None,
        "enviar_clip_a_cola_fn": lambda *a, **k: None,
        "mtime_fn": lambda *a, **k: 0.0,
        "leer_json_dict": lambda p, *a, **k: json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).is_file() else {},
        "leer_titulo_metadata_txt": lambda *a, **k: "",
        "extraer_campeon_clip_galeria": lambda *a, **k: "Jax",
        "formatear_clip_legible": lambda *a, **k: (1, "#01", "Clip"),
    }
    vista = galeria.construir_vista_galeria(ctx)
    textos = _recolectar_textos_flet(vista["vista"])
    assert "Metadata para TikTok" not in textos
    assert "Íconos de habilidades Q/W/E/R (opcional)" in textos

    hab = vista["habilidades_corte"]
    # Estado pendiente sin VOD
    (clip_dir / "metadata.json").write_text(json.dumps({"inicio": 10.0, "fin": 25.0}), encoding="utf-8")
    hab["actualizar_estado"](clip_dir)
    assert "no encontrado" in hab["lbl_estado"].value.lower()
    assert hab["btn_quitar"].visible is False

    # Estado aplicado con backup pre_hab
    (clip_dir / "video.pre_hab.mp4").write_bytes(b"orig")
    (clip_dir / "metadata.json").write_text(
        json.dumps({"inicio": 10.0, "fin": 25.0, "habilidades_aplicadas": True, "habilidades_casts": 3}),
        encoding="utf-8",
    )
    hab["actualizar_estado"](clip_dir)
    assert "3 casts" in hab["lbl_estado"].value
    assert hab["btn_quitar"].visible is True


def test_habilidades_layout_combo_junto_sin_huecos_y_sin_solape():
    # Dos casts no adyacentes (Q y R) deben quedar pegados en el centro sin hueco de W/E
    plan2 = habilidades_hud.planificar_layout_combo(
        [{"t": 1.0, "tecla": "Q"}, {"t": 1.6, "tecla": "R"}],
        ancho_canvas=1080,
        ancho_badge=116,
        sep=14,
    )
    assert [p["tecla"] for p in plan2] == ["Q", "R"]
    assert plan2[1]["x"] - plan2[0]["x"] == 116 + 14
    total_w = 2 * 116 + 14
    assert plan2[0]["x"] == (1080 - total_w) // 2
    assert abs(plan2[0]["t0"] - (1.0 - habilidades_hud.PRE_LEAD_S)) < 1e-2
    assert plan2[0]["t1"] - plan2[0]["t0"] >= habilidades_hud.BADGE_S

    # Un combo de 4 casts seguido de un 5º cast inicia un segundo combo sin solaparse
    casts5 = [
        {"t": 1.0, "tecla": "Q"},
        {"t": 1.4, "tecla": "R"},
        {"t": 1.9, "tecla": "E"},
        {"t": 2.4, "tecla": "W"},
        {"t": 3.4, "tecla": "Q"},
    ]
    plan5 = habilidades_hud.planificar_layout_combo(casts5)
    assert len(plan5) == 5
    assert plan5[0]["grupo_len"] == 4
    assert plan5[4]["grupo_len"] == 1
    assert plan5[4]["slot_idx"] == 0
    assert max(p["t1"] for p in plan5[:4]) < plan5[4]["t0"]


def test_habilidades_secuencia_rapida_sin_delay():
    assert 0.02 <= habilidades_hud.PRE_LEAD_S <= 0.12
    assert habilidades_hud.BADGE_S <= 1.0
    casts = [
        {"t": 1.0, "tecla": "Q"},
        {"t": 1.25, "tecla": "W"},
        {"t": 1.50, "tecla": "E"},
        {"t": 1.75, "tecla": "R"},
    ]
    plan = habilidades_hud.planificar_layout_combo(casts)
    assert [p["tecla"] for p in plan] == ["Q", "W", "E", "R"]
    assert all((p["t1"] - p["t0"]) <= habilidades_hud.COMBO_HOLD_MAX_S + 0.01 for p in plan)
    # Entran y salen en orden secuencial
    t0s = [p["t0"] for p in plan]
    t1s = [p["t1"] for p in plan]
    assert t0s == sorted(t0s) and t0s[0] < t0s[-1]
    assert t1s == sorted(t1s) and t1s[0] < t1s[-1]
    # Aparecen antes del frame de cooldown del HUD para sentirse al instante
    assert plan[0]["t0"] == round(1.0 - habilidades_hud.PRE_LEAD_S, 2)


def test_habilidades_autodetecta_escala_hud_universal_y_daltonico():
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    cv2 = habilidades_hud.cv2
    ref_path = Path(__file__).resolve().parent.parent / "docs" / "assets" / "compare_before.jpg"
    if not ref_path.is_file():
        pytest.skip("Frame de referencia compare_before.jpg no encontrado")
    base = cv2.resize(cv2.imread(str(ref_path)), (1920, 1080))
    bg = cv2.GaussianBlur(base, (31, 31), 0)
    hud = base[975:1080, 680:1240]
    base_score, base_k = habilidades_hud.detectar_escala_hud_en_frame(base)
    assert base_score >= 120.0 and abs(base_k - 1.0) <= 0.03 + 1e-9

    for target_k in (1.00, 1.17, 1.34, 1.56):
        canvas = bg.copy()
        nw = int(round(hud.shape[1] * target_k))
        nh = int(round(hud.shape[0] * target_k))
        hud_r = cv2.resize(hud, (nw, nh))
        x0 = 960 - int(round((960 - 680) * target_k))
        y0 = 1080 - nh
        canvas[y0:1080, x0:x0 + nw] = hud_r
        score, det_k = habilidades_hud.detectar_escala_hud_en_frame(canvas)
        assert score >= 120.0
        esperado_k = target_k * base_k
        assert abs(det_k - esperado_k) <= 0.03 + 1e-9, f"esperaba ~{esperado_k:.3f}, detectó {det_k}"
        reg, slots = habilidades_hud.construir_region_y_slots_por_escala(det_k)
        assert set(slots.keys()) == {"Q", "W", "E", "R"}
        assert reg[2] > 100 and reg[3] > 30

    # Modo daltónico: barra de vida verde -> amarilla
    canvas_cb = base.copy()
    hsv_cb = cv2.cvtColor(canvas_cb[1035:1060, 760:950], cv2.COLOR_BGR2HSV)
    mask_g = (hsv_cb[..., 0] >= 35) & (hsv_cb[..., 0] <= 88) & (hsv_cb[..., 1] >= 65)
    hsv_cb[mask_g, 0] = 28
    canvas_cb[1035:1060, 760:950] = cv2.cvtColor(hsv_cb, cv2.COLOR_HSV2BGR)
    score_cb, k_cb = habilidades_hud.detectar_escala_hud_en_frame(canvas_cb)
    assert score_cb >= 120.0 and abs(k_cb - base_k) <= 0.03 + 1e-9


def test_habilidades_icono_azul_sylas_y_recast_sin_falsos_cd(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    cv2 = habilidades_hud.cv2
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"v")

    h, w = habilidades_hud.REGION[3], habilidades_hud.REGION[2]
    ex, ey, ew, eh = habilidades_hud.SLOTS["E"]

    # Construir dos dibujos distintos y brillantes (ambos en gama azul/celeste como E1 y E2 de Sylas)
    e1_ready = np.full((h, w, 3), 20, dtype=np.uint8)
    e1_ready[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (210, 175, 50)
    cv2.rectangle(e1_ready, (ex + 5, ey + 5), (ex + 17, ey + eh - 5), (250, 220, 140), -1)

    e2_ready = np.full((h, w, 3), 20, dtype=np.uint8)
    e2_ready[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (200, 155, 40)
    cv2.circle(e2_ready, (ex + ew // 2 + 6, ey + eh // 2), 9, (255, 215, 110), -1)
    cv2.line(e2_ready, (ex + 5, ey + 5), (ex + ew - 6, ey + eh - 6), (255, 240, 180), 3)

    e_cd = np.full((h, w, 3), 20, dtype=np.uint8)
    e_cd[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (100, 55, 20)

    e_cd_num = e_cd.copy()
    cv2.putText(e_cd_num, "8", (ex + 10, ey + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

    # Secuencia a 20 fps (60 frames = 3.0s):
    # - 0..9: E1 lista
    # - 10..17: E2 lista (recast en i=10 -> t=0.50s)
    # - 18..40: E en cooldown (cast en i=18 -> t=0.90s, 0.40s después del recast)
    # - 25..34: aparece dígito blanco de CD encima (NO debe disparar otro cast)
    # - 41..59: E1 vuelve a estar lista
    frames = []
    for i in range(60):
        if i < 10:
            frames.append(e1_ready.copy())
        elif i < 18:
            frames.append(e2_ready.copy())
        elif 25 <= i <= 34:
            frames.append(e_cd_num.copy())
        elif i <= 40:
            frames.append(e_cd.copy())
        else:
            frames.append(e1_ready.copy())

    arr = np.stack(frames, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr)
    casts = habilidades_hud.detectar_casts(
        video, 0.0, 3.0, usar_cache=False, region=habilidades_hud.REGION
    )
    assert [c["tecla"] for c in casts] == ["E", "E"]
    assert [c.get("tipo") for c in casts] == ["recast", "cast"]
    assert abs(casts[0]["t"] - 0.50) <= 0.10
    assert abs(casts[1]["t"] - 0.90) <= 0.10

    # Expiración: E1 -> E2 -> vuelve a E1 sin entrar en CD -> solo debe registrar 1 recast (ignora retorno a E1)
    frames_exp = [
        e1_ready.copy() if (i < 10 or i >= 22) else e2_ready.copy()
        for i in range(36)
    ]
    arr_exp = np.stack(frames_exp, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr_exp)
    casts_exp = habilidades_hud.detectar_casts(
        video, 0.0, 1.8, usar_cache=False, region=habilidades_hud.REGION
    )
    assert len(casts_exp) == 1
    assert casts_exp[0]["tecla"] == "E" and casts_exp[0].get("tipo") == "recast"


def test_main_no_quema_habilidades_automaticamente():
    main_src = (Path(__file__).resolve().parent.parent / "src" / "main.py").read_text(encoding="utf-8")
    assert "aplicar_overlay_habilidades" not in main_src


def test_habilidades_reglas_reales_oom_rojo_borde_dorado_y_no_solape(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"v")
    h, w = habilidades_hud.REGION[3], habilidades_hud.REGION[2]

    # 1) Q: gota celeste sin mana (H~90, V~185) NO debe disparar recast ni cast
    qx, qy, qw, qh = habilidades_hud.SLOTS["Q"]
    q_ready = np.full((h, w, 3), 20, dtype=np.uint8)
    q_ready[qy + 4:qy + qh - 4, qx + 4:qx + qw - 4] = (40, 120, 210)
    q_oom = np.full((h, w, 3), 20, dtype=np.uint8)
    q_oom[qy + 4:qy + qh - 4, qx + 4:qx + qw - 4] = (190, 185, 45)  # celeste HSV H~91, S~194, V~190

    # 2) R: icono rojo natural (tipo Samira R) -> CD azul debe detectarse
    rx, ry, rw, rh = habilidades_hud.SLOTS["R"]
    r_red = np.full((h, w, 3), 20, dtype=np.uint8)
    r_red[ry + 4:ry + rh - 4, rx + 4:rx + rw - 4] = (30, 50, 205)
    r_cd = np.full((h, w, 3), 20, dtype=np.uint8)
    r_cd[ry + 4:ry + rh - 4, rx + 4:rx + rw - 4] = (135, 70, 20)

    # 3) E: borde dorado brillante de recast -> CD azul (E1 -> E2)
    ex, ey, ew, eh = habilidades_hud.SLOTS["E"]
    e1 = np.full((h, w, 3), 25, dtype=np.uint8)
    e1[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (140, 120, 110)
    e2_gold = np.full((h, w, 3), (40, 210, 250), dtype=np.uint8)
    e2_gold[:, :ex] = 25
    e2_gold[:, ex + ew:] = 25
    e2_gold[:ey, :] = 25
    e2_gold[ey + eh:, :] = 25
    e2_gold[ey + 5:ey + eh - 5, ex + 5:ex + ew - 5] = (120, 180, 230)
    e_cd = np.full((h, w, 3), 20, dtype=np.uint8)
    e_cd[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (135, 70, 20)

    frames = []
    for i in range(45):
        fr = np.full((h, w, 3), 20, dtype=np.uint8)
        # Q pasa a celeste sin mana en i=12
        src_q = q_ready if i < 12 else q_oom
        fr[qy:qy + qh, qx:qx + qw] = src_q[qy:qy + qh, qx:qx + qw]
        # R roja natural pasa a CD en i=10
        src_r = r_red if i < 10 else r_cd
        fr[ry:ry + rh, rx:rx + rw] = src_r[ry:ry + rh, rx:rx + rw]
        # E1 -> E2 (borde dorado) en i=14 -> E CD en i=24
        if i < 14:
            src_e = e1
        elif i < 24:
            src_e = e2_gold
        else:
            src_e = e_cd
        fr[ey:ey + eh, ex:ex + ew] = src_e[ey:ey + eh, ex:ex + ew]
        frames.append(fr)

    arr = np.stack(frames, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr)
    casts = habilidades_hud.detectar_casts(
        video, 0.0, 2.25, usar_cache=False, region=habilidades_hud.REGION
    )
    assert [(c["tecla"], c.get("tipo")) for c in casts] == [
        ("R", "cast"),
        ("E", "recast"),
        ("E", "cast"),
    ]
    assert all(c["tecla"] != "Q" for c in casts)

    # 4) Cero solapamiento entre grupos consecutivos incluso con 5 casts muy apretados
    casts_apretados = [
        {"t": 1.0, "tecla": "Q"},
        {"t": 1.15, "tecla": "W"},
        {"t": 1.30, "tecla": "E"},
        {"t": 1.45, "tecla": "R"},
        {"t": 1.60, "tecla": "Q"},
    ]
    plan = habilidades_hud.planificar_layout_combo(casts_apretados)
    for a in plan:
        for b in plan:
            if a["t0"] < b["t0"] and a["x"] == b["x"]:
                assert a["t1"] < b["t0"], f"Solape en x={a['x']}: {a} vs {b}"


def test_habilidades_recast_con_vuelo_proyectil_akali_e1(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"v")
    h, w = habilidades_hud.REGION[3], habilidades_hud.REGION[2]
    ex, ey, ew, eh = habilidades_hud.SLOTS["E"]

    # E1 lista (brillante, sin borde dorado)
    e1 = np.full((h, w, 3), 25, dtype=np.uint8)
    e1[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (80, 120, 95)

    # 1 frame de flash azul al lanzar (i=10)
    e_flash = np.full((h, w, 3), 25, dtype=np.uint8)
    e_flash[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (140, 75, 25)

    # 4 frames oscuros/bloqueados mientras vuela el proyectil (i=11..14, V~45, b_cd=0)
    e_flight = np.full((h, w, 3), 25, dtype=np.uint8)
    e_flight[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (45, 42, 40)

    # Impacta en i=15 -> borde dorado brillante encendido (recast E2 disponible)
    e2_gold = np.full((h, w, 3), (40, 200, 245), dtype=np.uint8)
    e2_gold[:, :ex] = 25
    e2_gold[:, ex + ew:] = 25
    e2_gold[:ey, :] = 25
    e2_gold[ey + eh:, :] = 25
    e2_gold[ey + 5:ey + eh - 5, ex + 5:ex + ew - 5] = (90, 115, 70)

    # E2 lanzada -> entra en cooldown azul sólido en i=28
    e_cd = np.full((h, w, 3), 20, dtype=np.uint8)
    e_cd[ey + 4:ey + eh - 4, ex + 4:ex + ew - 4] = (140, 70, 20)

    frames = []
    for i in range(40):
        if i < 10:
            src = e1
        elif i == 10:
            src = e_flash
        elif i < 15:
            src = e_flight
        elif i < 28:
            src = e2_gold
        else:
            src = e_cd
        frames.append(src.copy())

    arr = np.stack(frames, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr)
    casts = habilidades_hud.detectar_casts(
        video, 0.0, 2.0, usar_cache=False, region=habilidades_hud.REGION
    )
    assert [(c["tecla"], c.get("tipo")) for c in casts] == [
        ("E", "recast"),
        ("E", "cast"),
    ]
    # Debe retroceder al instante del lanzamiento (i=10 -> 0.50s), NO al impacto (0.75s)
    assert abs(casts[0]["t"] - 0.50) <= 0.05
    assert abs(casts[1]["t"] - 1.40) <= 0.05


def test_habilidades_bloqueo_oscuro_cd_reset_y_cc_global(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"v")
    h, w = habilidades_hud.REGION[3], habilidades_hud.REGION[2]

    def _pintar_slot(fr, tecla, bgr, top_gold=False):
        sx, sy, sw, sh = habilidades_hud.SLOTS[tecla]
        fr[sy:sy + sh, sx:sx + sw] = (30, 30, 30)
        fr[sy + 2:sy + sh - 2, sx + 2:sx + sw - 2] = bgr
        if top_gold:
            y0 = max(0, sy - 4)
            fr[y0:sy, sx + 2:sx + sw - 2] = (30, 200, 240)

    e_lista = (200, 145, 70)   # brillante, no CD azul sólido (S/V altos)
    e_flash = (230, 200, 30)   # salto de saturación
    e_oscuro = (70, 50, 30)    # apagado sin CD azul (V<=75, ring bajo)
    e_cd = (145, 80, 20)       # CD azul sólido
    other_lista = (100, 165, 130)
    other_cc = (25, 25, 195)   # rojo (X roja de CC/muerte)

    # 1) Bloqueo oscuro -> CD azul (1 solo cast) -> reset a lista -> bloqueo oscuro -> reset sin CD (2º cast) -> 3er cast
    frames = []
    for i in range(95):
        fr = np.full((h, w, 3), 20, dtype=np.uint8)
        for tk in ("Q", "W", "R"):
            _pintar_slot(fr, tk, other_lista)
        if i < 10:
            _pintar_slot(fr, "E", e_lista)
        elif i == 10:
            _pintar_slot(fr, "E", e_flash)
        elif i < 20:
            _pintar_slot(fr, "E", e_oscuro)
        elif i < 32:
            _pintar_slot(fr, "E", e_cd)        # NO debe duplicar cast
        elif i < 42:
            _pintar_slot(fr, "E", e_lista)     # reset por kill #1
        elif i == 42:
            _pintar_slot(fr, "E", e_flash)
        elif i < 55:
            _pintar_slot(fr, "E", e_oscuro)    # cast #2 (sin CD azul)
        elif i < 65:
            _pintar_slot(fr, "E", e_lista)     # reset por kill #2
        elif i < 80:
            _pintar_slot(fr, "E", e_oscuro)    # cast #3
        else:
            _pintar_slot(fr, "E", e_cd)        # NO debe duplicar cast
        frames.append(fr)

    arr = np.stack(frames, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr)
    casts = habilidades_hud.detectar_casts(
        video, 0.0, len(frames) / 20.0, usar_cache=False, region=habilidades_hud.REGION
    )
    assert [c["tecla"] for c in casts] == ["E", "E", "E"]
    assert abs(casts[0]["t"] - 0.50) <= 0.10
    assert abs(casts[1]["t"] - 2.10) <= 0.10
    assert abs(casts[2]["t"] - 3.25) <= 0.10

    # 2) Bloqueo global con X roja en 3+ slots simultáneos (CC/intargeteable): 0 casts
    frames_cc = []
    for i in range(35):
        fr = np.full((h, w, 3), 20, dtype=np.uint8)
        color = other_cc if (10 <= i <= 20) else other_lista
        for tk in ("Q", "W", "E", "R"):
            _pintar_slot(fr, tk, color)
        frames_cc.append(fr)
    arr_cc = np.stack(frames_cc, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr_cc)
    casts_cc = habilidades_hud.detectar_casts(
        video, 0.0, len(frames_cc) / 20.0, usar_cache=False, region=habilidades_hud.REGION
    )
    assert casts_cc == []


def test_habilidades_multicast_top_gold_buffereado_y_expiracion_dorada(tmp_path, monkeypatch):
    if habilidades_hud.cv2 is None:
        pytest.skip("OpenCV no disponible")
    video = tmp_path / "vod.mp4"
    video.write_bytes(b"v")
    h, w = habilidades_hud.REGION[3], habilidades_hud.REGION[2]

    def _pintar_slot(fr, tecla, bgr, top_gold=False, borde_dorado=False):
        sx, sy, sw, sh = habilidades_hud.SLOTS[tecla]
        fr[sy:sy + sh, sx:sx + sw] = (40, 210, 250) if borde_dorado else (30, 30, 30)
        m = 4 if borde_dorado else 2
        fr[sy + m:sy + sh - m, sx + m:sx + sw - m] = bgr
        if top_gold:
            y0 = max(0, sy - 4)
            fr[y0:sy, sx + 2:sx + sw - 2] = (30, 200, 240)

    q_ready = (210, 150, 70)
    q_cd = (145, 78, 22)
    q_mid_low = (60, 55, 50)  # micro-CD terminando oscuro (baja saturación, b_cd=0, sin frame lista)
    w_ready = (170, 165, 110)
    w_cd = (145, 78, 22)

    # Q: 3 cargas rápidas (i=6 -> 0.30s, i=17 -> 0.85s (0.55s < 0.70s), i=28 -> 1.40s buffereada)
    # W: arranca en fase dorada activa (W2), expira en i=10..15 sin borde y entra en CD en i=16 (NO debe contar)
    frames = []
    for i in range(45):
        fr = np.full((h, w, 3), 20, dtype=np.uint8)
        if i < 6:
            _pintar_slot(fr, "Q", q_ready, top_gold=False)
        elif i < 13:
            _pintar_slot(fr, "Q", q_cd, top_gold=True)
        elif i < 17:
            _pintar_slot(fr, "Q", q_ready, top_gold=True)
        elif i < 25:
            _pintar_slot(fr, "Q", q_cd, top_gold=True)
        elif i < 28:
            _pintar_slot(fr, "Q", q_mid_low, top_gold=True)
        else:
            _pintar_slot(fr, "Q", q_cd, top_gold=False)

        if i < 10:
            _pintar_slot(fr, "W", w_ready, borde_dorado=True)
        elif i < 16:
            _pintar_slot(fr, "W", w_ready, borde_dorado=False)
        else:
            _pintar_slot(fr, "W", w_cd, borde_dorado=False)
        frames.append(fr)

    arr = np.stack(frames, axis=0)
    monkeypatch.setattr(habilidades_hud, "_leer_frames", lambda *a, **k: arr)
    casts = habilidades_hud.detectar_casts(
        video, 0.0, len(frames) / 20.0, usar_cache=False, region=habilidades_hud.REGION
    )
    assert [c["tecla"] for c in casts] == ["Q", "Q", "Q"]
    assert all(c["tecla"] != "W" for c in casts)
    assert abs(casts[0]["t"] - 0.30) <= 0.10
    assert abs(casts[1]["t"] - 0.85) <= 0.10
    assert abs(casts[2]["t"] - 1.40) <= 0.10
    # Los íconos de recorte limpio no deben incluir el marco exterior completo (inset 2 px)
    assert casts[0]["icono"].shape[0] <= habilidades_hud.SLOTS["Q"][3] - 4






