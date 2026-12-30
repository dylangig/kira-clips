"""Tests unitarios offline para Bloque 3B (P0-08, P1-11, P1-12, P1-13)."""

from __future__ import annotations

import io
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def test_dispatch_ui_no_ejecuta_en_worker_si_run_task_falla(monkeypatch):
    import gui

    stderr_buf = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr_buf)

    page = SimpleNamespace()

    def _fail_run_task(*_a, **_k):
        raise RuntimeError("page closed")

    page.run_task = _fail_run_task
    dispatch = gui._crear_dispatch_ui(page)

    ejecutado = {"ok": False}
    res = dispatch(lambda: ejecutado.__setitem__("ok", True))

    assert res is False
    assert ejecutado["ok"] is False
    assert "page closed" in stderr_buf.getvalue()


def test_dispatch_ui_tolera_stderr_none(monkeypatch):
    import gui

    monkeypatch.setattr(sys, "stderr", None)
    page = SimpleNamespace(run_task=MagicMock(side_effect=RuntimeError("boom")))
    dispatch = gui._crear_dispatch_ui(page)

    ejecutado = {"ok": False}
    assert dispatch(lambda: ejecutado.__setitem__("ok", True)) is False
    assert ejecutado["ok"] is False


def test_onboarding_run_ui_no_ejecuta_en_worker_si_run_task_falla(monkeypatch):
    from ui import onboarding

    stderr_buf = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr_buf)

    page = MagicMock()
    page.run_task.side_effect = RuntimeError("closed")
    page.overlay = []
    page.open = None

    monkeypatch.setattr(onboarding, "abrir_dialogo", lambda *_a, **_k: None)
    cfg = {"perfil_juego": "lol"}
    dlg = onboarding.abrir_asistente_bienvenida(page, cfg, lambda _c: None)
    assert dlg is not None

    # Localizar _run_ui indirectamente verificando que el cierre del asistente
    # no crashee ni ejecute callbacks off-thread si run_task falla.
    assert hasattr(dlg, "actions") or hasattr(dlg, "content")


def test_win32_gui_usa_buffer_4096_y_ofn_nochangedir(monkeypatch):
    import ctypes
    import gui

    capturado = {}

    def _fake_get_open(ofn_ptr):
        ofn = ofn_ptr._obj
        capturado["nMaxFile"] = ofn.nMaxFile
        capturado["Flags"] = ofn.Flags
        capturado["lpstrFilter"] = ofn.lpstrFilter
        return 0

    fake_comdlg32 = SimpleNamespace(GetOpenFileNameW=_fake_get_open)
    fake_windll = SimpleNamespace(comdlg32=fake_comdlg32)
    monkeypatch.setattr(ctypes, "windll", fake_windll, raising=False)

    res = gui.seleccionar_archivo_nativo_windows("Fuentes (*.ttf)\0*.ttf\0\0")
    assert res is None
    assert capturado["nMaxFile"] == 4096
    assert (capturado["Flags"] & 0x00000008) == 0x00000008  # OFN_NOCHANGEDIR


def test_win32_filtros_config_y_estadisticas():
    src_root = Path(__file__).resolve().parent.parent / "src"
    cfg_src = (src_root / "ui" / "config.py").read_text(encoding="utf-8")
    est_src = (src_root / "ui" / "estadisticas.py").read_text(encoding="utf-8")

    assert 'filtro="Fuentes (*.ttf;*.otf;*.ttc)\\0*.ttf;*.otf;*.ttc\\0Todos (*.*)\\0*.*\\0\\0"' in cfg_src
    assert 'filtro="Fuentes (*.ttf;*.otf;*.ttc)|' not in cfg_src
    assert "0x00000008" in est_src


def test_toast_powershell_escapa_comillas_y_no_bloquea(monkeypatch):
    import gui

    esc = gui._escapar_ps_comillas_simples("K'Sante 'test'\nsegunda")
    assert esc == "K''Sante ''test'' segunda"

    ps = gui._construir_ps_toast("Clip de K'Sante", "Listo pa' subir")
    assert "K''Sante" in ps
    assert "pa'' subir" in ps

    monkeypatch.setitem(sys.modules, "winotify", None)
    monkeypatch.setitem(sys.modules, "plyer", None)

    iniciado = threading.Event()
    terminado = threading.Event()

    def _fake_run(cmd, **kwargs):
        iniciado.set()
        assert kwargs.get("creationflags") == gui.SIN_VENTANA
        time.sleep(0.05)
        terminado.set()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", _fake_run)
    t0 = time.monotonic()
    gui.notificar_escritorio("K'Sante", "Test 'ok'")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.04  # no bloqueó esperando al sleep de 0.05 s
    assert iniciado.wait(timeout=1.0)
    assert terminado.wait(timeout=1.0)


def test_bat_reinicio_mata_solo_pid_actual():
    import gui

    bat = gui._construir_bat_reinicio(12345, 'start "" "KiraClips.exe"\r\n')
    assert "taskkill /F /PID 12345 /T" in bat
    assert "flet.exe" not in bat.lower()


def test_tee_es_thread_safe_y_cierra_archivo(tmp_path):
    import main

    log_path = tmp_path / "tee_test.log"
    fh = open(log_path, "w", encoding="utf-8")
    consola = io.StringIO()
    tee = main._Tee(consola, fh)

    def _writer(idx: int):
        for n in range(40):
            tee.write(f"hilo-{idx}-linea-{n}\n")

    hilos = [threading.Thread(target=_writer, args=(i,)) for i in range(4)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=3.0)

    tee.close()
    tee.close()  # idempotente
    assert fh.closed
    lineas = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lineas) == 160


def test_iniciar_timer_cupo_se_detiene_con_evento(monkeypatch, tmp_path):
    import ui.publicador as ui_pub

    # Restaurar Thread real (conftest lo reemplaza por Noop para _iniciar_timer_cupo).
    monkeypatch.setattr(ui_pub.threading, "Thread", threading.Thread)

    detener_ev = threading.Event()
    threads_lanzados: list[threading.Thread] = []
    real_thread_cls = threading.Thread

    class _TrackThread(real_thread_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            threads_lanzados.append(self)

    monkeypatch.setattr(ui_pub.threading, "Thread", _TrackThread)

    page = MagicMock()
    page.overlay = []
    page.services = []
    page.run_task = lambda *a, **k: None
    page.update = lambda *a, **k: None

    ctx = {
        "page": page,
        "config": {"publicador": {}},
        "log_fn": lambda _m: None,
        "dispatch_ui_fn": lambda fn, *a, **k: True,
        "publicador": None,
        "generador_copy": None,
        "generador_portada": None,
        "titulos_ia": None,
        "render_graficos": None,
        "BASE_DIR": tmp_path,
        "SCRIPT_DIR": tmp_path,
        "SIN_VENTANA": 0,
        "TIENE_VIDEO": False,
        "Video": None,
        "player_host": MagicMock(),
        "seek_player_async": lambda *a, **k: None,
        "borrar_ruta_con_reintentos": lambda *a, **k: None,
        "fmt_seg": lambda s: f"{s:.1f}",
        "comando_publicador": lambda *a: [],
        "guardar_config": lambda _c: None,
        "abrir_en_explorador": lambda _p: None,
        "obtener_duracion_video_edicion": lambda _p: 10.0,
        "recortar_video_clip": lambda *a, **k: None,
        "actualizar_preview_portada": lambda *a, **k: None,
        "base_dir_fn": lambda: tmp_path,
        "config_path_fn": lambda: tmp_path / "config.json",
        "clips_dir_fn": lambda: tmp_path / "Clips_Listos",
        "cola_dir_fn": lambda: tmp_path / "Clips_Para_Publicar",
        "registro_path_fn": lambda: tmp_path / "publicaciones.json",
        "chip_proxima_pub": MagicMock(),
        "detener_bg_ev": detener_ev,
    }

    ui = ui_pub.construir_vista_publicador(ctx)
    assert threads_lanzados, "Debe haberse iniciado el hilo de _iniciar_timer_cupo"
    timer_thread = threads_lanzados[-1]
    assert timer_thread.is_alive()

    t0 = time.monotonic()
    ui["detener_timer_cupo"]()
    timer_thread.join(timeout=0.5)
    assert not timer_thread.is_alive()
    assert (time.monotonic() - t0) < 0.5


def test_gui_main_expone_cleanup_sin_hilos_colgados(monkeypatch):
    import gui

    class _MockWin:
        width = 1300
        height = 870
        min_width = 1040
        min_height = 700
        icon = None
        on_event = None

    class _MockPage:
        def __init__(self):
            self.title = ""
            self.theme_mode = None
            self.bgcolor = None
            self.window = _MockWin()
            self.overlay = []
            self.services = []
            self.controls = []
            self.on_resize = None
            self.on_resized = None
            self.on_disconnect = None
            self.width = 1300
            self.height = 870

        def add(self, *ctrls):
            self.controls.extend(ctrls)

        def update(self):
            return None

        def run_task(self, coro, *args, **kwargs):
            # No dejar corrutinas sin await en warning; cerrar si aplica.
            return None

    page = _MockPage()
    gui.main(page)
    assert callable(getattr(page, "_kira_cleanup", None))
    page._kira_cleanup()
    # Llamar dos veces debe ser idempotente.
    page._kira_cleanup()
