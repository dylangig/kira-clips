import sys
from pathlib import Path
from unittest.mock import MagicMock

import flet as ft

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gui


def test_main_instancia_widgets_sin_errores_de_parametros():
    """Simula main(page) con un mock de ft.Page para detectar TypeError
    por argumentos no soportados en widgets (ej. RangeSlider.thumb_color)
    antes de compilar."""
    import threading

    page = MagicMock()
    page.window = MagicMock()
    page.run_task = lambda *a, **k: None
    page.update = lambda *a, **k: None

    # No debe lanzar TypeError ni otro error al construir las vistas.
    gui.main(page)

    # Se agregó el árbol principal a la página.
    assert page.add.called
    # Hermeticidad: no debe arrancar hilos reales de MonitorActualizaciones ni _iniciar_timer_cupo.
    hilos = threading.enumerate()
    assert not any(t.name == "MonitorActualizaciones" for t in hilos)
    assert not any("_iniciar_timer_cupo" in str(getattr(getattr(t, "_target", None), "__qualname__", "")) for t in hilos)


def test_arranque_interfaz_cuatro_pestanas():
    """Arranque completo de la GUI (4 pestañas) sin NameError/AttributeError."""
    page = MagicMock()
    page.window = MagicMock()
    page.overlay = []
    page.controls = []
    page.run_task = lambda *a, **k: None
    page.update = lambda *a, **k: None
    page.open = lambda *a, **k: None
    page.snack_bar = None

    # No debe lanzar NameError, UnboundLocalError ni AttributeError.
    gui.main(page)

    assert page.add.called


def test_actualizar_preview_portada_ruta_real(tmp_path):
    import os
    portada = tmp_path / "portada.jpg"
    portada.write_bytes(b"datos-de-portada")

    container = ft.Container()
    gui.actualizar_preview_portada(container, portada_path=portada)
    assert isinstance(container.content, ft.Image)
    assert container.content.src
    assert os.path.isfile(container.content.src)

    container2 = ft.Container()
    gui.actualizar_preview_portada(container2, portada_path=tmp_path / "no_existe.jpg")
    assert not isinstance(container2.content, ft.Image)


def test_consola_filtrado_y_limpieza():
    page = MagicMock()
    page.window = MagicMock()
    page.run_task = lambda *a, **k: None
    page.update = lambda *a, **k: None
    page.open = lambda *a, **k: None
    page.overlay = []
    page.controls = []
    page.snack_bar = None
    page.set_clipboard = MagicMock()

    gui.main(page)

    consola = getattr(gui, "_CONSOLA_ACTUAL", None)
    assert consola is not None
    hist = consola["historial"]
    hist.clear()
    hist.extend([
        {"nivel": "info", "texto": "linea info", "repeticiones": 1},
        {"nivel": "aviso", "texto": "⚠️ linea aviso", "repeticiones": 1},
        {"nivel": "error", "texto": "❌ linea error", "repeticiones": 1},
    ])

    # Clasificación
    assert gui.clasificar_log("❌ boom") == "error"
    assert gui.clasificar_log("Error: x") == "error"
    assert gui.clasificar_log("HTTP 503 x") == "error"
    assert gui.clasificar_log("HTTP 429 x") == "error"
    assert gui.clasificar_log("Exception: x") == "error"
    assert gui.clasificar_log("Traceback (most recent call last)") == "error"
    assert gui.clasificar_log("⚠️ cuidado") == "aviso"
    assert gui.clasificar_log("Aviso: x") == "aviso"
    assert gui.clasificar_log("hola") == "info"

    # Filtrado (helper)
    assert len(gui.filtrar_entradas_consola(hist, "todo")) == 3
    assert len(gui.filtrar_entradas_consola(hist, "aviso")) == 1
    assert len(gui.filtrar_entradas_consola(hist, "error")) == 1

    # Botones de filtro actualizan modo y re-renderizan
    consola["set_filtro"]("todo")
    assert consola["filtro"]["modo"] == "todo"
    assert len(consola["log_view"].controls) == 3

    consola["set_filtro"]("aviso")
    assert consola["filtro"]["modo"] == "aviso"
    assert len(consola["log_view"].controls) == 1

    consola["set_filtro"]("error")
    assert consola["filtro"]["modo"] == "error"
    assert len(consola["log_view"].controls) == 1

    # Limpiar
    consola["limpiar"]()
    assert hist == []
    assert len(consola["log_view"].controls) >= 1


def test_diagnosticar_requisitos_proceso_detecta_faltantes(tmp_path):
    from ui.procesar import diagnosticar_requisitos_proceso

    # Sin key, sin whisper.cpp, sin faster_whisper y sin VOD -> 3 bloqueantes
    falt = diagnosticar_requisitos_proceso(
        {"proveedores": {"gemini": ""}},
        tmp_path,
        fuente_vod="",
        env={},
        tiene_faster_whisper=False,
    )
    ids = [f["id"] for f in falt]
    assert ids == ["api_key", "whisper", "vod"]
    assert all(f["bloqueante"] for f in falt)

    # Con key + modelo ggml > 1MB + VOD -> sin faltantes
    wdir = tmp_path / "whisper.cpp"
    wdir.mkdir()
    (wdir / "ggml-small.bin").write_bytes(b"0" * 1_100_000)
    ok = diagnosticar_requisitos_proceso(
        {"proveedores": {"gemini": "test-key"}},
        tmp_path,
        fuente_vod="VODs/demo.mp4",
        env={},
        tiene_faster_whisper=False,
    )
    assert ok == []


def test_modo_margen_manual_apagado_por_defecto():
    import config_utils

    assert config_utils.modo_margen_manual_activo({}) is False
    assert config_utils.modo_margen_manual_activo({"modo_margen_manual": True}) is True


def test_galeria_muestra_puntaje_clip_en_lista(tmp_path):
    import json
    from pathlib import Path
    from unittest.mock import MagicMock
    from ui import galeria

    clip_dir = tmp_path / "Clips_Listos" / "VOD_1" / "Clip_01"
    clip_dir.mkdir(parents=True)
    (clip_dir / "video.mp4").write_bytes(b"mp4")
    (clip_dir / "metadata.json").write_text(
        json.dumps({"titulo": "Pentakill", "score": 8.1, "score_vision": 9.2}),
        encoding="utf-8",
    )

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
        "escanear_clips": lambda: [("VOD_1", [("Clip_01", clip_dir)])],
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
    vista["cargar_galeria"]()

    def _textos(ctrl):
        out = []
        if ctrl is None:
            return out
        val = getattr(ctrl, "value", None)
        if isinstance(val, str) and val:
            out.append(val)
        c = getattr(ctrl, "content", None)
        if c is not None:
            out.extend(_textos(c))
        for it in getattr(ctrl, "controls", None) or []:
            out.extend(_textos(it))
        return out

    assert "★ 9.2" in _textos(vista["vista"])


def test_selector_color_completo_helpers_hsv():
    from ui import tema

    assert tema._normalizar_hex_color("ab12ef") == "#AB12EF"
    assert tema._normalizar_hex_color("#00ff00") == "#00FF00"
    assert tema._normalizar_hex_color("auto", fallback="#FFD400") == "#FFD400"
    h, s, v = tema._hex_a_hsv("#FF0000")
    assert (h, s, v) == (0.0, 100.0, 100.0)
    assert tema._hsv_a_hex(0, 100, 100) == "#FF0000"


def test_validar_api_key_proveedor_casos_http(monkeypatch):
    import io
    import urllib.error
    import ia_clientes

    # Vacía y con espacios
    ok, msg = ia_clientes.validar_api_key_proveedor("gemini", "   ")
    assert ok is False and "vacía" in msg.lower()
    ok, msg = ia_clientes.validar_api_key_proveedor("gemini", "AIza con espacios")
    assert ok is False and "espacios" in msg.lower()

    class _FakeResp:
        def __init__(self, body: bytes, status: int = 200):
            self._body = body
            self.status = status

        def read(self):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    # 200 OK en Gemini y Groq
    monkeypatch.setattr(ia_clientes.urllib.request, "urlopen", lambda req, timeout=10: _FakeResp(b'{"models":[]}'))
    ok, msg = ia_clientes.validar_api_key_proveedor("gemini", "AIzaFakeKey123")
    assert ok is True
    ok, msg = ia_clientes.validar_api_key_proveedor("groq", "gsk_fake123")
    assert ok is True

    # 400 API key not valid en Gemini
    def _raise_400(req, timeout=10):
        raise urllib.error.HTTPError(
            req.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"error":{"message":"API key not valid. Please pass a valid API key."}}'),
        )

    monkeypatch.setattr(ia_clientes.urllib.request, "urlopen", _raise_400)
    ok, msg = ia_clientes.validar_api_key_proveedor("gemini", "clave-mala")
    assert ok is False
    assert "inválida" in msg.lower()

    # 429 cuenta como clave válida (rate-limit)
    def _raise_429(req, timeout=10):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr(ia_clientes.urllib.request, "urlopen", _raise_429)
    ok, _ = ia_clientes.validar_api_key_proveedor("groq", "gsk_limit")
    assert ok is True

    # Cloudflare success=False
    monkeypatch.setattr(
        ia_clientes.urllib.request,
        "urlopen",
        lambda req, timeout=10: _FakeResp(b'{"success":false,"errors":[{"message":"Invalid token"}]}'),
    )
    ok, msg = ia_clientes.validar_api_key_proveedor("cloudflare_token", "cf_bad")
    assert ok is False
    assert "invalid token" in msg.lower()


def test_calcular_estado_guia_rapida_progreso_automatico(tmp_path):
    from ui.procesar import calcular_estado_guia_rapida

    cfg = {"proveedores": {}, "perfil_juego": "lol"}
    pasos0 = calcular_estado_guia_rapida(cfg, tmp_path, logger_activo=False, env={})
    assert len(pasos0) == 5
    assert all(not p["completado"] for p in pasos0)

    # 1) API key + 2) Logger activo + 3) Encuadre guardado + 4) Primer clip + 5) YouTube token
    cfg["proveedores"]["gemini"] = "AIzaTest"
    cfg["guia_paso_encuadre_ok"] = True
    clip_dir = tmp_path / "Clips_Listos" / "VOD_1" / "Clip_01"
    clip_dir.mkdir(parents=True)
    (clip_dir / "video.mp4").write_bytes(b"mp4")
    (tmp_path / "token_youtube.json").write_text("{}", encoding="utf-8")

    pasos1 = calcular_estado_guia_rapida(cfg, tmp_path, logger_activo=True, env={})
    assert all(p["completado"] for p in pasos1)


def test_imagen_ref_encuadre_default_usa_asset_hd_y_640():
    import base64
    import io
    from PIL import Image

    ruta = gui._resolver_ref_encuadre_default_path()
    assert ruta is not None and ruta.is_file()

    b64_640 = gui._generar_imagen_ref_lol_base64()
    b64_hd = gui._generar_imagen_ref_lol_base64(hd=True)
    assert b64_640 and b64_hd

    im_640 = Image.open(io.BytesIO(base64.b64decode(b64_640)))
    im_hd = Image.open(io.BytesIO(base64.b64decode(b64_hd)))
    assert im_640.size == (640, 360)
    assert im_hd.size == (1920, 1080)


def test_config_sincroniza_proveedores_sin_pisar_key_de_onboarding(tmp_path):
    from ui.config import construir_vista_config

    page = MagicMock()
    page.update = lambda *a, **k: None
    page.overlay = []
    cfg = {
        "proveedores": {"gemini": "", "groq": ""},
        "perfil_juego": "lol",
    }
    guardados = []
    ctx = {
        "page": page,
        "config": cfg,
        "cargar_config": lambda: dict(cfg),
        "guardar_config": lambda d: guardados.append(dict(d.get("proveedores") or {})),
        "aplicar_perfil_retencion": lambda d: d,
        "limpiar_respaldos_recorte": lambda: 0.0,
        "abrir_en_explorador": lambda p: None,
        "base_dir_fn": lambda: tmp_path,
        "clips_dir_fn": lambda: tmp_path / "Clips_Listos",
        "eventos_dir_fn": lambda: tmp_path / "Eventos_LoL",
        "log_fn": lambda *a, **k: None,
        "dispatch_ui_fn": lambda fn, *a, **k: fn(*a, **k),
        "ir_a_fn": lambda idx: None,
        "idx_config": 6,
        "ControladorDiagramaEncuadre": gui.ControladorDiagramaEncuadre,
        "generar_imagen_ref_lol_base64": gui._generar_imagen_ref_lol_base64,
        "renderizar_preview_encuadre_base64": gui._renderizar_preview_encuadre_base64,
        "seleccionar_imagen_nativa_windows": lambda: None,
    }
    cfg_ui = construir_vista_config(ctx)

    # Simula que Onboarding guardó la key en cfg["proveedores"]["gemini"]
    cfg["proveedores"]["gemini"] = "AIzaOnboardingKey"
    cfg_ui["sincronizar_proveedores_desde_config"]()

    # Invocar realmente el botón "Guardar configuración" y verificar que NO pisa la key con vacío
    def _buscar_btn(ctrl, texto):
        if ctrl is None:
            return None
        if isinstance(ctrl, ft.Button) and getattr(ctrl, "content", None) == texto:
            return ctrl
        c = getattr(ctrl, "content", None)
        if c is not None:
            res = _buscar_btn(c, texto)
            if res is not None:
                return res
        for it in getattr(ctrl, "controls", None) or []:
            res = _buscar_btn(it, texto)
            if res is not None:
                return res
        return None

    btn_guardar = _buscar_btn(cfg_ui["vista"], "Guardar configuración")
    assert btn_guardar is not None
    btn_guardar.on_click(None)
    assert guardados and guardados[-1]["gemini"] == "AIzaOnboardingKey"


def test_onboarding_instancia_pasos_sin_errores():
    from ui.onboarding import abrir_asistente_bienvenida

    page = MagicMock()
    page.update = lambda *a, **k: None
    page.overlay = []
    cfg = {"proveedores": {}, "perfil_juego": "lol"}
    dlg = abrir_asistente_bienvenida(
        page,
        cfg,
        lambda d: None,
        on_completado_fn=lambda: None,
        dispatch_ui_fn=lambda fn: fn(),
    )
    assert isinstance(dlg, ft.AlertDialog)


def test_publicador_formatear_titulo_cola_limpio():
    from ui.publicador import formatear_titulo_cola_ui

    assert formatear_titulo_cola_ui("Clip_02_Akali_vs_Gwen_Solokill_Top") == "#02 · Akali vs Gwen Solokill Top"
    assert formatear_titulo_cola_ui("Clip_03_Algo", {"titulo_corto": "Pentakill en Baron"}) == "#03 · Pentakill en Baron"
    assert formatear_titulo_cola_ui("Clip_01_Test", {"titulo": "Clip 1 - Solo kill limpio"}) == "#01 · Solo kill limpio"


def test_config_persiste_whisper_y_filtra_presets_y_mojibake(tmp_path, monkeypatch):
    from ui.config import construir_vista_config

    monkeypatch.delenv("WHISPER_CPP_MODEL", raising=False)
    page = MagicMock()
    page.update = lambda *a, **k: None
    page.overlay = []
    cfg = {
        "proveedores": {"gemini": "k"},
        "perfil_juego": "lol",
        "whisper_modelo": "ggml-large-v3-turbo.bin",
        "layout_presets": {
            "Clásico LoL v2 (Gameplay 69%)": {"mostrar_camara": True, "mostrar_kda": True},
            "ClÃ¡sico LoL v2 (Gameplay 69%)": {"mostrar_camara": True, "mostrar_kda": True},
            "SoloBoom (CÃ¡mara + KDA + Gameplay)": {"mostrar_camara": True, "mostrar_kda": True},
            "Valorant (Killfeed + Cámara)": {"mostrar_camara": True, "mostrar_kda": True},
            "TFT (Tablero + Cámara)": {"mostrar_camara": True, "mostrar_kda": False},
        },
        "layout_preset": "ClÃ¡sico LoL v2 (Gameplay 69%)",
    }
    ctx = {
        "page": page,
        "config": cfg,
        "cargar_config": lambda: dict(cfg),
        "guardar_config": lambda d: None,
        "aplicar_perfil_retencion": lambda d: d,
        "limpiar_respaldos_recorte": lambda: 0.0,
        "abrir_en_explorador": lambda p: None,
        "base_dir_fn": lambda: tmp_path,
        "clips_dir_fn": lambda: tmp_path / "Clips_Listos",
        "eventos_dir_fn": lambda: tmp_path / "Eventos_LoL",
        "log_fn": lambda *a, **k: None,
        "dispatch_ui_fn": lambda fn, *a, **k: fn(*a, **k),
        "ir_a_fn": lambda idx: None,
        "idx_config": 6,
        "ControladorDiagramaEncuadre": gui.ControladorDiagramaEncuadre,
        "generar_imagen_ref_lol_base64": gui._generar_imagen_ref_lol_base64,
        "renderizar_preview_encuadre_base64": gui._renderizar_preview_encuadre_base64,
        "seleccionar_imagen_nativa_windows": lambda: None,
    }
    cfg_ui = construir_vista_config(ctx)

    # 1) Mojibake y SoloBoom eliminados, layout_preset normalizado
    assert "ClÃ¡sico LoL v2 (Gameplay 69%)" not in cfg["layout_presets"]
    assert "SoloBoom (CÃ¡mara + KDA + Gameplay)" not in cfg["layout_presets"]
    assert not any("soloboom" in k.lower() for k in cfg["layout_presets"])
    assert cfg["layout_preset"] == "Clásico LoL v2 (Gameplay 69%)"

    # 2) Whisper respeta config['whisper_modelo'] al abrir y pasa a entorno_desde_config
    env_cfg = gui.entorno_desde_config(cfg)
    assert env_cfg.get("WHISPER_CPP_MODEL") == "ggml-large-v3-turbo.bin"

    # 3) Verificar que ningún ft.Dropdown con expand=True vive dentro de ft.Row(wrap=True)
    def _recorrer(ctrl, en_wrap=False):
        if ctrl is None:
            return
        es_wrap = isinstance(ctrl, ft.Row) and bool(getattr(ctrl, "wrap", False))
        if en_wrap and isinstance(ctrl, ft.Dropdown):
            assert not getattr(ctrl, "expand", False), f"Dropdown expand=True dentro de Row(wrap=True): {ctrl.label}"
        c = getattr(ctrl, "content", None)
        if c is not None:
            _recorrer(c, en_wrap=es_wrap or en_wrap)
        for it in getattr(ctrl, "controls", None) or []:
            _recorrer(it, en_wrap=es_wrap or (en_wrap and not isinstance(ctrl, ft.Column)))

    _recorrer(cfg_ui["vista"])


def test_galeria_contadores_overlay_34(tmp_path):
    import json
    from unittest.mock import MagicMock
    from ui import galeria, tema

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
    ed = vista["overlay_editor"]
    assert ed["gancho_contador"].value == "0/34"
    assert ed["cta_contador"].value == "0/34"

    ed["gancho_input"].value = "a" * 28
    ed["cta_input"].value = "b" * 28
    ed["actualizar_preview"]()
    assert ed["gancho_contador"].value == "28/34"
    assert ed["gancho_contador"].color == tema.MUTED
    assert ed["cta_contador"].value == "28/34"
    assert ed["cta_contador"].color == tema.MUTED

    ed["gancho_input"].value = "a" * 38
    ed["cta_input"].value = "b" * 38
    ed["actualizar_preview"]()
    assert ed["gancho_contador"].value == "38/34"
    assert ed["gancho_contador"].color == tema.RED
    assert ed["cta_contador"].value == "38/34"
    assert ed["cta_contador"].color == tema.RED


def _buscar_controles(raiz, predicado):
    encontrados = []
    vistos = set()

    def _rec(obj):
        if obj is None or id(obj) in vistos:
            return
        vistos.add(id(obj))
        try:
            if predicado(obj):
                encontrados.append(obj)
        except Exception:
            pass
        for attr in ("content", "controls", "actions", "title", "subtitle"):
            val = getattr(obj, attr, None)
            if isinstance(val, (list, tuple)):
                for item in val:
                    _rec(item)
            elif val is not None:
                _rec(val)

    _rec(raiz)
    return encontrados


def test_galeria_montaje_contador_desactivado_por_defecto(tmp_path):
    import json
    from unittest.mock import MagicMock
    import flet as ft
    from ui import galeria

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
    # Buscar switch tanto en la vista como en el diálogo que se abra al tocar 'Armar montaje'
    switches = _buscar_controles(
        vista["vista"],
        lambda c: isinstance(c, ft.Switch) and getattr(c, "label", "") == "Mostrar contador 1/N",
    )
    if not switches:
        # En galeria.py el switch vive dentro del modal de montaje; validar que la definición sea value=False
        src = (Path(__file__).resolve().parent.parent / "src" / "ui" / "galeria.py").read_text(encoding="utf-8")
        assert 'label="Mostrar contador 1/N", value=False' in src
    else:
        assert switches[0].value is False


def test_estadisticas_plan_ia_firma_y_aplicar_cadencia(tmp_path):
    from unittest.mock import MagicMock
    from ui import estadisticas

    page = MagicMock()
    page.update = lambda *a, **k: None
    page.overlay = []
    dialogos = []
    page.show_dialog = lambda d: dialogos.append(d)

    # 1) Compatibilidad con firma clásica (5 args)
    vista_clasica = estadisticas.construir_vista_estadisticas(
        page,
        None,
        lambda **_k: {},
        lambda fn: fn(),
        lambda _u: None,
    )
    botones_clasico = _buscar_controles(
        vista_clasica,
        lambda c: getattr(c, "content", None) == "Plan con IA"
        or (isinstance(getattr(c, "content", None), object) and getattr(getattr(c, "content", None), "value", None) == "Plan con IA"),
    )
    assert botones_clasico or _buscar_controles(
        vista_clasica,
        lambda c: str(getattr(c, "value", "")) == "Plan con IA",
    )

    # 2) Firma extendida con config + aplicar_cadencia_fn + datos que proponen cambio real
    import json
    import analytics_csv as ac

    aplicado = []

    def _aplicar(yt, tt, inter):
        aplicado.append((yt, tt, inter))
        return {
            "max_publicaciones_dia": yt if yt is not None else 2,
            "max_publicaciones_tiktok_dia": tt if tt is not None else 2,
            "intervalo_horas": inter if inter is not None else 8,
            "aplicados": ["Intervalo: c/ 8h → c/ 3h"] if inter is not None else [],
        }

    # Escribir registros en analytics_importado.jsonl que sugieran cambio en volumen (3+/día) e intervalo (<3h -> 3h)
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    regs_imp = [
        {"tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "yt:1", "vistas": 2000, "likes": 100,
         "comentarios": 10, "fecha_publicacion": "2026-12-01", "fecha_hora_publicacion": "2026-12-01T10:00"},
        {"tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "yt:2", "vistas": 2500, "likes": 120,
         "comentarios": 12, "fecha_publicacion": "2026-12-01", "fecha_hora_publicacion": "2026-12-01T12:00"},
        {"tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "yt:3", "vistas": 2600, "likes": 130,
         "comentarios": 15, "fecha_publicacion": "2026-12-01", "fecha_hora_publicacion": "2026-12-01T14:00"},
        {"tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "yt:4", "vistas": 400, "likes": 10,
         "comentarios": 1, "fecha_publicacion": "2026-12-02", "fecha_hora_publicacion": "2026-12-02T15:00"},
        {"tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "yt:5", "vistas": 450, "likes": 12,
         "comentarios": 2, "fecha_publicacion": "2026-12-03", "fecha_hora_publicacion": "2026-12-03T15:00"},
    ]
    (logs_dir / ac.ARCHIVO_IMPORTADO).write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in regs_imp),
        encoding="utf-8",
    )

    cfg_pub = {"max_publicaciones_dia": 2, "max_publicaciones_tiktok_dia": 3, "intervalo_horas": 8}
    vista_ext = estadisticas.construir_vista_estadisticas(
        page,
        None,
        lambda **_k: {},
        lambda fn: fn(),
        lambda _u: None,
        analytics_base_dir=tmp_path,
        config=cfg_pub,
        aplicar_cadencia_fn=_aplicar,
    )
    # Localizar botón 'Plan con IA' por su tooltip
    candidatos = _buscar_controles(
        vista_ext,
        lambda c: callable(getattr(c, "on_click", None)) and "cadencia ideal" in str(getattr(c, "tooltip", "")).lower(),
    )
    assert len(candidatos) == 1
    candidatos[0].on_click(None)
    assert len(dialogos) == 1
    dlg = dialogos[0]

    import flet as ft
    assert getattr(dlg, "scrollable", False) is True
    columnas_scroll_interno = _buscar_controles(
        dlg,
        lambda c: isinstance(c, ft.Column) and getattr(c, "scroll", None) == ft.ScrollMode.AUTO,
    )
    assert len(columnas_scroll_interno) == 0

    textos_dlg = {
        str(getattr(c, "value", ""))
        for c in _buscar_controles(dlg, lambda c: isinstance(c, ft.Text))
    }
    for esperado in ("YT / día", "TikTok / día", "Intervalo", "Mejor franja", "Qué repetir", "Qué evitar", "Qué dicen tus datos"):
        assert esperado in textos_dlg, f"Falta '{esperado}' en el diálogo"

    # Verificar que 'Mejor franja' tiene expand=2
    cont_franja = _buscar_controles(
        dlg,
        lambda c: isinstance(c, ft.Container)
        and getattr(c, "expand", None) == 2
        and any(getattr(t, "value", "") == "Mejor franja" for t in _buscar_controles(c, lambda x: isinstance(x, ft.Text))),
    )
    assert len(cont_franja) == 1

    # Verificar checkboxes selectivos: YT (2->3) e Intervalo (8->3) activos; TikTok (3->3) deshabilitado
    checkboxes = _buscar_controles(dlg, lambda c: isinstance(c, ft.Checkbox))
    assert len(checkboxes) == 3
    por_lbl = {str(c.label): c for c in checkboxes}
    cb_yt = next(c for lbl, c in por_lbl.items() if lbl.startswith("YouTube:"))
    cb_tt = next(c for lbl, c in por_lbl.items() if lbl.startswith("TikTok:"))
    cb_int = next(c for lbl, c in por_lbl.items() if lbl.startswith("Intervalo"))
    assert cb_yt.disabled is False and cb_yt.value is True
    assert cb_int.disabled is False and cb_int.value is True
    assert cb_tt.disabled is True and cb_tt.value is False and "ya está así" in str(cb_tt.label)

    btn_aplicar = _buscar_controles(
        dlg,
        lambda c: callable(getattr(c, "on_click", None)) and "cambios tildados" in str(getattr(c, "tooltip", "")).lower(),
    )
    assert len(btn_aplicar) == 1
    assert btn_aplicar[0].content == "Aplicar 2 cambios"

    # Destildar YT y verificar que solo se aplica el intervalo (yt=None, tt=None, inter=3)
    cb_yt.value = False
    cb_yt.on_change(None)
    assert btn_aplicar[0].content == "Aplicar 1 cambio"
    btn_aplicar[0].on_click(None)
    assert aplicado == [(None, None, 3)]


def test_publicador_tiempo_hasta_reinicio_cupo():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import publicador

    tz_la = ZoneInfo("America/Los_Angeles")
    # Mediodía exacto PT -> faltan 12h 00m 00s
    r1 = publicador.tiempo_hasta_reinicio_cupo(datetime(2026, 12, 30, 12, 0, 0, tzinfo=tz_la))
    assert r1["segundos"] == 12 * 3600
    assert r1["texto_hms"] == "12h 00m 00s"
    assert r1["fecha_la"] == "2026-12-30"

    # Últimos minutos antes de medianoche PT -> 5m 45s
    r2 = publicador.tiempo_hasta_reinicio_cupo(datetime(2026, 12, 30, 23, 54, 15, tzinfo=tz_la))
    assert r2["segundos"] == 345
    assert r2["texto_hms"] == "5m 45s"
    assert r2["texto"] == "5m 45s"

    # Medianoche exacta PT -> 24h 00m 00s para el día siguiente
    r3 = publicador.tiempo_hasta_reinicio_cupo(datetime(2026, 12, 31, 0, 0, 0, tzinfo=tz_la))
    assert r3["segundos"] == 24 * 3600
    assert r3["texto_hms"] == "24h 00m 00s"
    assert r3["fecha_la"] == "2026-12-31"



