import importlib
import sys
import threading
import types
from pathlib import Path

_ROOT_PATH = Path(__file__).resolve().parent
for _p in (_ROOT_PATH, _ROOT_PATH / "scripts", _ROOT_PATH / "src"):
    _s = str(_p)
    if _s in sys.path:
        sys.path.remove(_s)
    sys.path.insert(0, _s)

import pytest

import config_utils
import main
try:
    import publicador
except Exception:
    publicador = None
try:
    import titulos_ia
except Exception:
    titulos_ia = None
try:
    import render_graficos
except Exception:
    render_graficos = None
try:
    import ia_clientes
except Exception:
    ia_clientes = None
try:
    import generador_copy
except Exception:
    generador_copy = None
try:
    import detector_jugadas
except Exception:
    detector_jugadas = None
try:
    import updater
except Exception:
    updater = None


_AI_ENV_KEYS = (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "COHERE_API_KEY",
    "COHERE_KEY_1",
    "COHERE_KEY_2",
    "OPENROUTER_API_KEY",
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "SAMBANOVA_API_KEY",
    "NVIDIA_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "TIKTOK_ACCESS_TOKEN",
    "WHISPER_CPP_MODEL",
    "TRANSCRIBE_BACKEND",
    "YT_MAX_DIARIO",
    "TT_MAX_DIARIO",
    "CLIPSLOL_SIN_CACHE_ANALISIS",
    "CLIPSLOL_CAMPEON_MANUAL",
)

_AI_ATTR_STR = (
    "GEMINI_API_KEY",
    "MISTRAL_API_KEY",
    "COHERE_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "SAMBANOVA_API_KEY",
    "NVIDIA_API_KEY",
)

_MODULOS_OPCIONALES = (
    "gui",
    "banco_estilo",
    "analytics_csv",
    "subtitulos_ass",
    "compilador",
    "gameplay_largo",
    "subir_video_largo",
    "lol_logger",
    "pub_tiktok",
    "pub_youtube",
    "pub_portada",
    "pub_metadata",
    "updater",
    "ui.publicador",
)


def _cargar_modulos_aislables() -> list:
    modulos = [
        m for m in (
            config_utils,
            main,
            publicador,
            titulos_ia,
            render_graficos,
            ia_clientes,
            generador_copy,
            detector_jugadas,
            updater,
        )
        if m is not None
    ]
    vistos = {id(m) for m in modulos}
    for nombre in _MODULOS_OPCIONALES:
        m = sys.modules.get(nombre)
        if m is None:
            try:
                m = importlib.import_module(nombre)
            except Exception:
                m = None
        if m is not None and id(m) not in vistos:
            modulos.append(m)
            vistos.add(id(m))
    return modulos


class _NoopTimerThread:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        return None

    def join(self, timeout=None):
        return None

    def is_alive(self):
        return False


def _crear_proxy_threading_ui_pub():
    def _thread_factory(*args, **kwargs):
        target = kwargs.get("target")
        if target is None and args:
            target = args[0]
        qname = str(getattr(target, "__qualname__", "") or "")
        if "_iniciar_timer_cupo" in qname:
            return _NoopTimerThread()
        return threading.Thread(*args, **kwargs)

    class _ThreadingProxy:
        Thread = staticmethod(_thread_factory)

        def __getattr__(self, name):
            return getattr(threading, name)

    return _ThreadingProxy()


def _real_app_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "App"


def _real_log_path() -> Path:
    return _real_app_dir() / "logs" / "metricas_clips.jsonl"


def _stat_meta(path: Path):
    if not path.exists():
        return None
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


@pytest.fixture(scope="session", autouse=True)
def _guarda_log_real_sesion():
    real_app = _real_app_dir()
    real_log = _real_log_path()
    real_uso = real_app / "uso_ia.json"
    real_banco = real_app / "banco_estilo.json"
    before_log = real_log.read_bytes() if real_log.exists() else b""
    before_uso = _stat_meta(real_uso)
    before_banco = _stat_meta(real_banco)
    yield
    after_log = real_log.read_bytes() if real_log.exists() else b""
    after_uso = _stat_meta(real_uso)
    after_banco = _stat_meta(real_banco)
    assert before_log == after_log, "Un test escribio en el log real (metricas_clips.jsonl)"
    assert before_uso == after_uso, "Un test modifico App/uso_ia.json real"
    assert before_banco == after_banco, "Un test modifico App/banco_estilo.json real"


@pytest.fixture(autouse=True)
def _aislar_entorno_tests(tmp_path, monkeypatch, request):
    app_dir = tmp_path / "_isolated_app"
    app_dir.mkdir(parents=True, exist_ok=True)
    logs = tmp_path / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    metricas = logs / "metricas_clips.jsonl"
    historial = logs / "historial_ganchos.json"
    clips = app_dir / "Clips_Listos"
    vods = app_dir / "VODs"
    cache = app_dir / "cache"
    eventos = app_dir / "Eventos_LoL"
    procesados = app_dir / "Procesados"
    config_path = app_dir / "config.json"

    monkeypatch.setenv("LOGS_DIR", str(logs))
    monkeypatch.setenv("METRICAS_CLIPS_PATH", str(metricas))
    monkeypatch.setenv("HISTORIAL_GANCHOS_PATH", str(historial))
    monkeypatch.setenv("CLIPS_DIR", str(clips))
    monkeypatch.setenv("CACHE_DIR", str(cache))
    monkeypatch.setenv("EVENTOS_DIR", str(eventos))
    monkeypatch.setenv("PROCESADOS_DIR", str(procesados))
    for env_key in _AI_ENV_KEYS:
        monkeypatch.delenv(env_key, raising=False)

    rutas_mod = {
        "BASE_DIR": app_dir,
        "CONFIG_PATH": config_path,
        "LOGS_DIR": logs,
        "METRICAS_CLIPS_PATH": metricas,
        "HISTORIAL_GANCHOS_PATH": historial,
        "CLIPS_DIR": clips,
        "VOD_DIR": vods,
        "VODS_DIR": vods,
        "CACHE_DIR": cache,
        "EVENTOS_LOL_DIR": eventos,
        "EVENTOS_DIR": eventos,
        "PROCESADOS_DIR": procesados,
        "REGISTRO_PATH": app_dir / "publicaciones.json",
        "_USO_PATH": app_dir / "uso_ia.json",
        "BANCO_ESTILO_PATH": app_dir / "banco_estilo.json",
        "TOKEN_YOUTUBE": app_dir / "token_youtube.json",
        "CLIENT_SECRETS": app_dir / "client_secrets.json",
        "PERFIL_TIKTOK": app_dir / "perfil_tiktok",
        "TOKEN_LARGOS_DEFAULT": app_dir / "token_youtube_largos.json",
        "CLIENT_SECRETS_DEFAULT": app_dir / "client_secrets.json",
    }

    modulos = _cargar_modulos_aislables()

    for mod in modulos:
        for attr, val in rutas_mod.items():
            if hasattr(mod, attr) or attr in ("LOGS_DIR", "METRICAS_CLIPS_PATH"):
                monkeypatch.setattr(mod, attr, val, raising=False)
        for attr in _AI_ATTR_STR:
            if hasattr(mod, attr):
                monkeypatch.setattr(mod, attr, "", raising=False)
        if hasattr(mod, "COHERE_KEYS"):
            monkeypatch.setattr(mod, "COHERE_KEYS", [], raising=False)

    if ia_clientes is not None:
        monkeypatch.setattr(ia_clientes, "LLM_PROVIDERS", [], raising=False)
        monkeypatch.setattr(ia_clientes, "VISION_PROVIDERS", [], raising=False)
        monkeypatch.setattr(ia_clientes, "_USO_PATH", app_dir / "uso_ia.json", raising=False)
        monkeypatch.setattr(ia_clientes, "_USO", None, raising=False)
        monkeypatch.setattr(ia_clientes, "_LLM_BLOQUEOS", {}, raising=False)
        monkeypatch.setattr(ia_clientes, "_VENTANAS", {}, raising=False)
        monkeypatch.setattr(ia_clientes, "_AVISOS", set(), raising=False)
        monkeypatch.setattr(ia_clientes, "_IMGS_APRENDIDO", {}, raising=False)
        enfriamiento = getattr(ia_clientes, "_ENFRIAMIENTO_429", None)
        if enfriamiento is not None and hasattr(enfriamiento, "reset"):
            enfriamiento.reset()

    ui_pub = sys.modules.get("ui.publicador")
    if ui_pub is not None and hasattr(ui_pub, "threading"):
        monkeypatch.setattr(ui_pub, "threading", _crear_proxy_threading_ui_pub(), raising=False)

    test_file = Path(str(request.node.fspath)).name
    if updater is not None and test_file != "test_updater.py":
        monkeypatch.setattr(updater.MonitorActualizaciones, "iniciar", lambda self: self, raising=False)
        monkeypatch.setattr(
            updater,
            "verificar_actualizacion",
            lambda *a, **k: {
                "disponible": False,
                "version_actual": updater.APP_VERSION,
                "version_nueva": updater.APP_VERSION,
                "url_zip": "",
                "notas": "",
            },
            raising=False,
        )

    yield
