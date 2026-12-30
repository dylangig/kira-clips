"""Bloque 2: importador de CSV de analytics (TikTok Studio / YouTube Studio) + motor de insights.

Flujo:
  1. ``importar_csv(ruta)`` lee ``Content.csv`` / ``Overview.csv`` (TikTok) o ``Datos de la tabla.csv`` /
     ``Totales.csv`` / ``Datos del gráfico.csv`` (YouTube), sueltos, en carpeta o dentro de ``.zip``.
  2. Normaliza cada fila a un esquema común y la vincula con ``publicaciones.json`` y
     ``metricas_clips.jsonl`` (video_id, URL, título, fecha aproximada).
  3. Persiste de forma idempotente en ``logs/analytics_importado.jsonl`` (upsert por ``clave``).
  4. ``generar_insights_analytics()`` calcula cruces (duración, campeón, gancho, ritmo diario) y
     recomendaciones; ``obtener_pesos_analytics()`` expone pesos suaves para ``banco_estilo`` /
     ``titulos_ia`` (neutros si no hay datos).

No toca ``config.json`` ni ``.env`` y no lanza subprocesos.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import statistics
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

ARCHIVO_IMPORTADO = "analytics_importado.jsonl"
TIPO_CLIP = "analytics_import"
TIPO_DIARIO = "analytics_diario"
MIN_MUESTRA = 2
UMBRAL_MEJOR = 1.15
UMBRAL_PEOR = 0.87
ANGULOS = ("desventaja", "apuesta", "error_polemica", "reaccion")
TIPOS_GANCHO = ("pregunta", "desventaja", "descriptivo")
RANGOS_DURACION = ("<=20s", "21-29s", "30-36s", "37s+")
_TOTALES = {"total", "totales", "totalgeneral", "overall", "all", "todos", "todo"}


# --------------------------------------------------------------------------- Rutas
def _rutas(
    base_dir: Path | str | None = None,
    destino: Path | str | None = None,
    publicaciones_path: Path | str | None = None,
    metricas_path: Path | str | None = None,
) -> dict[str, Path]:
    if base_dir is not None:
        base = Path(base_dir)
        logs = base / "logs"
        pub = base / "publicaciones.json"
        met = logs / "metricas_clips.jsonl"
    else:
        try:
            import config_utils as _cu

            base = Path(_cu.BASE_DIR)
            logs = Path(_cu.LOGS_DIR)
            met = Path(os.environ.get("METRICAS_CLIPS_PATH") or _cu.METRICAS_CLIPS_PATH)
        except Exception:
            base = Path.cwd()
            logs = base / "logs"
            met = logs / "metricas_clips.jsonl"
        pub = base / "publicaciones.json"
    return {
        "destino": Path(destino) if destino is not None else logs / ARCHIVO_IMPORTADO,
        "publicaciones": Path(publicaciones_path) if publicaciones_path is not None else pub,
        "metricas": Path(metricas_path) if metricas_path is not None else met,
    }


# --------------------------------------------------------------------------- Parseo de valores
def _sin_tildes(texto: Any) -> str:
    s = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in s if not unicodedata.combining(c))


def normalizar_encabezado(texto: Any) -> str:
    """'Título del video' -> 'titulodelvideo'."""
    return re.sub(r"[^a-z0-9]+", "", _sin_tildes(texto).lower())


def normalizar_titulo(texto: Any) -> str:
    s = re.sub(r"#\w+", " ", _sin_tildes(texto).lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


_VACIOS = {"", "-", "--", "—", "–", "n/a", "na", "null", "none", "nan"}


def parse_numero(valor: Any, solo_decimal: bool = False) -> float | None:
    """Convierte '1.6K', '4,4 K', '1.234', '1,234.5', '2M', '12 345' a float. None si no es número."""
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    s = str(valor).strip().lower().replace("\u00a0", " ")
    if s in _VACIOS:
        return None
    s = s.replace("%", "").strip()
    mult = 1.0
    m = re.match(r"^([-+]?[\d.,\s]+?)\s*(k|mil|m|mill|millones|mm)?$", s)
    if not m:
        return None
    num, suf = m.group(1).strip().replace(" ", ""), m.group(2)
    if suf in ("k", "mil"):
        mult = 1e3
    elif suf in ("m", "mill", "millones", "mm"):
        mult = 1e6
    if not num or not re.search(r"\d", num):
        return None
    signo = -1.0 if num.startswith("-") else 1.0
    num = num.lstrip("+-")
    if "," in num and "." in num:
        dec = "," if num.rfind(",") > num.rfind(".") else "."
        mil = "." if dec == "," else ","
        num = num.replace(mil, "").replace(dec, ".")
    elif "," in num or "." in num:
        sep = "," if "," in num else "."
        partes = num.split(sep)
        miles = (
            not solo_decimal
            and not suf
            and len(partes) >= 2
            and all(len(p) == 3 for p in partes[1:])
            and 1 <= len(partes[0]) <= 3
            and partes[0] != "0"
        )
        if miles:
            num = "".join(partes)
        elif len(partes) == 2:
            num = partes[0] + "." + partes[1]
        else:
            num = "".join(partes)
    try:
        return signo * float(num) * mult
    except ValueError:
        return None


def parse_entero(valor: Any) -> int | None:
    n = parse_numero(valor)
    return None if n is None else int(round(n))


def parse_porcentaje(valor: Any) -> float | None:
    """'12,5%' / '12.5' -> 12.5 (siempre decimal; no interpreta separadores de miles)."""
    return parse_numero(valor, solo_decimal=True)


def parse_duracion(valor: Any) -> float | None:
    """'0:00:20', '1:05', '20', '20s', '1m 5s', '00:00:20.5' -> segundos."""
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    s = str(valor).strip().lower()
    if s in _VACIOS:
        return None
    if ":" in s:
        try:
            partes = [float(p.replace(",", ".")) for p in s.split(":")]
        except ValueError:
            return None
        total = 0.0
        for p in partes:
            total = total * 60 + p
        return total
    m = re.match(r"^(?:(\d+)\s*h)?\s*(?:(\d+)\s*m(?:in)?)?\s*(?:(\d+(?:[.,]\d+)?)\s*s(?:eg)?)?$", s)
    if m and any(m.groups()):
        h, mi, se = m.groups()
        return int(h or 0) * 3600 + int(mi or 0) * 60 + float((se or "0").replace(",", "."))
    n = parse_numero(s, solo_decimal=True)
    return n


_MESES = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "ago": 8, "aug": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12,
}


def _armar_fecha(y: int | None, m: int, d: int, ref: date) -> date | None:
    try:
        if y is None:
            f = date(ref.year, m, d)
            if f > ref + timedelta(days=1):
                f = date(ref.year - 1, m, d)
            return f
        return date(y, m, d)
    except ValueError:
        return None


def parse_fecha(valor: Any, ahora: date | datetime | None = None) -> str | None:
    """Devuelve 'YYYY-MM-DD' desde ISO, dd/mm/yyyy, 'Dec 4, 2026', '4 dic 2026', '12-04', etc."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    s = _sin_tildes(valor).strip().lower()
    if s in _VACIOS:
        return None
    ref = ahora.date() if isinstance(ahora, datetime) else (ahora or date.today())
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        f = _armar_fecha(int(m.group(1)), int(m.group(2)), int(m.group(3)), ref)
        return f.isoformat() if f else None
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        d_, mes = (b, a) if (b > 12 and a <= 12) else (a, b)
        f = _armar_fecha(y, mes, d_, ref)
        return f.isoformat() if f else None
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})(?![\d:])", s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        d_, mes = (b, a) if (a > 12 and b <= 12) else (a, b)
        f = _armar_fecha(None, mes, d_, ref)
        return f.isoformat() if f else None
    m = re.match(r"^(\d{1,2})\s+(?:de\s+)?([a-z]{3,})\.?(?:\s+de)?(?:,?\s+(\d{4}))?", s)
    if m and m.group(2)[:3] in _MESES:
        f = _armar_fecha(int(m.group(3)) if m.group(3) else None, _MESES[m.group(2)[:3]], int(m.group(1)), ref)
        return f.isoformat() if f else None
    m = re.match(r"^([a-z]{3,})\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?(?![\d:])", s)
    if m and m.group(1)[:3] in _MESES:
        f = _armar_fecha(int(m.group(3)) if m.group(3) else None, _MESES[m.group(1)[:3]], int(m.group(2)), ref)
        return f.isoformat() if f else None
    return None


def parse_fecha_hora(valor: Any) -> datetime | None:
    """Parsea una fecha con hora a ``datetime`` local naive. Devuelve ``None`` si solo hay fecha."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.astimezone().replace(tzinfo=None) if valor.tzinfo is not None else valor
    s = str(valor).strip()
    if not s or s.lower() in _VACIOS:
        return None
    # Exigir hora explícita (HH:MM)
    if not re.search(r"\d{1,2}:\d{2}", s):
        return None
    # 1) ISO 8601 (con o sin Z / offset / T / espacio)
    s_iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}", s_iso):
        try:
            dt = datetime.fromisoformat(s_iso)
            return dt.astimezone().replace(tzinfo=None) if dt.tzinfo is not None else dt
        except ValueError:
            pass
    # 2) DD/MM/YYYY HH:MM[:SS] o DD-MM-YYYY HH:MM[:SS]
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})[T ]+(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        d_, mes = (b, a) if (b > 12 and a <= 12) else (a, b)
        hh, mm, ss = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
        try:
            return datetime(y, mes, d_, hh, mm, ss)
        except ValueError:
            return None
    # 3) YYYY/MM/DD HH:MM[:SS] o YYYY-MM-DD HH:MM[:SS] con mes/día de 1 dígito
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[T ]+(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m:
        y, mes, d_ = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm, ss = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
        try:
            return datetime(y, mes, d_, hh, mm, ss)
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------- Encabezados
_ALIASES: dict[str, tuple[str, ...]] = {
    "vistas": ("totalviews", "videoviews", "views", "vistas", "visualizaciones", "reproducciones", "totalplays", "plays"),
    "vistas_interesadas": ("vistasinteresadas", "visualizacionesinteresadas", "engagedviews", "vistascomprometidas"),
    "likes": ("totallikes", "likes", "megusta", "likesnumber"),
    "comentarios": ("totalcomments", "comments", "comentarios"),
    "compartidos": ("totalshares", "shares", "compartidos", "vecescompartido", "vecesquesecompartio", "vecesquesecomparti"),
    "guardados": ("totalsaves", "saves", "favorites", "totalfavorites", "guardados"),
    "follows": ("newfollowers", "followersgained", "nuevosseguidores", "seguidoresnuevos", "seguidoresganados", "totalnewfollowers"),
    "suscriptores": ("suscriptores", "subscribers", "suscriptoresganados", "subscribersgained", "suscriptoresnetos", "netsubscribers"),
    "impresiones": ("impresiones", "impressions"),
    "retencion_pct": ("promediodeporcentajevisto", "averagepercentageviewed", "viewedpercentage", "porcentajevistopromedio"),
    "completo_pct": ("watchedfullvideo", "completionrate", "finishrate", "videovistocompleto"),
    "prom_vista_s": ("averagewatchtime", "avgviewduration", "averageviewduration", "duracionpromediodelasvistas", "duracionmediadelasvistas", "tiempodevisualizacionpromedio"),
    "horas_vistas": ("tiempodevisualizacionhoras", "watchtimehours"),
    "titulo": ("videotitle", "titulodelvideo", "titulo", "title", "caption", "videoname", "tituloovideo"),
    "url": ("videolink", "link", "url", "videourl", "enlace"),
    "fecha": (
        "posttime", "publishtime", "createtime", "videopublishtime", "horadepublicaciondelvideo",
        "fechadepublicacion", "fechadepublicaciondelvideo", "publicadoel", "horadepublicacion",
        "fechadelvideo", "date", "fecha", "day", "dia",
    ),
    "duracion": ("duracion", "duration", "videoduration", "length", "duraciondelvideo"),
    "video_id": ("videoid", "idvideo", "contenido", "content", "idcontenido"),
}
_CAMPOS_ENTERO = {"vistas", "vistas_interesadas", "likes", "comentarios", "compartidos", "guardados", "follows", "suscriptores", "impresiones"}
_CAMPOS_PCT = {"retencion_pct", "completo_pct"}
_MARCAS_TIKTOK = {"totalviews", "totallikes", "totalcomments", "totalshares", "videolink", "profileviews", "videoviews", "posttime"}
_MARCAS_YT = {
    "contenido", "titulodelvideo", "impresiones", "suscriptores", "horadepublicaciondelvideo",
    "videopublishtime", "impressions", "subscribers", "averagepercentageviewed", "vistasinteresadas", "engagedviews",
}
_RE_YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _mapear_encabezados(headers: list[str]) -> dict[str, int]:
    norm = [normalizar_encabezado(h) for h in headers]
    mapa: dict[str, int] = {}
    for campo, aliases in _ALIASES.items():
        for al in aliases:
            if al in norm:
                mapa[campo] = norm.index(al)
                break
    if "ctr_pct" not in mapa:
        for i, h in enumerate(norm):
            if "clics" in h or "clickthrough" in h or h in ("ctr", "impressionsctr"):
                mapa["ctr_pct"] = i
                break
    if "fecha" not in mapa:
        for i, h in enumerate(norm):
            if "publish" in h or "publicacion" in h:
                mapa["fecha"] = i
                break
    return mapa


def _decodificar(datos: bytes) -> str:
    if datos.startswith((b"\xff\xfe", b"\xfe\xff")):
        return datos.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return datos.decode(enc)
        except UnicodeDecodeError:
            continue
    return datos.decode("utf-8", errors="replace")


def _leer_filas(texto: str) -> list[list[str]]:
    lineas = texto.splitlines()
    primera = next((ln for ln in lineas if ln.strip()), "")
    delim = max((",", ";", "\t"), key=lambda d: primera.count(d))
    if primera.count(delim) == 0:
        delim = ","
    return [fila for fila in csv.reader(io.StringIO(texto), delimiter=delim) if any(c.strip() for c in fila)]


def _detectar_fuente(headers_norm: set[str], nombre: str, forzada: str | None, pista: str = "") -> str:
    if forzada:
        f = _sin_tildes(forzada).lower()
        if f in ("tiktok", "youtube"):
            return f
        if f in ("yt", "youtube studio"):
            return "youtube"
    if headers_norm & _MARCAS_TIKTOK and not (headers_norm & _MARCAS_YT - {"contenido"}):
        return "tiktok"
    if headers_norm & _MARCAS_YT:
        return "youtube"
    txt = _sin_tildes(f"{pista} {nombre}").lower()
    if "tiktok" in txt or nombre.lower() in ("content.csv", "overview.csv"):
        return "tiktok"
    if any(k in txt for k in ("youtube", "datos de la tabla", "totales", "datos del grafico", "yt")):
        return "youtube"
    return "desconocido"


# --------------------------------------------------------------------------- Normalización de filas
def _url_normalizada(url: Any) -> str:
    s = str(url or "").strip().lower()
    s = re.sub(r"^https?://(www\.|m\.)?", "", s)
    return s.split("?")[0].rstrip("/")


def _id_tiktok(url: Any) -> str:
    m = re.search(r"/video/(\d{6,})", str(url or ""))
    return m.group(1) if m else ""


def _id_youtube(valor: Any) -> str:
    s = str(valor or "").strip()
    m = re.search(r"(?:shorts/|watch\?v=|youtu\.be/)([A-Za-z0-9_-]{11})", s)
    if m:
        return m.group(1)
    return s if _RE_YT_ID.match(s) and not s.isdigit() else ""


def _clave(reg: dict) -> str:
    f = reg["fuente"]
    if reg.get("video_id"):
        return f"{f}:{reg['video_id']}"
    tid = _id_tiktok(reg.get("url"))
    if tid:
        return f"{f}:{tid}"
    if reg.get("url"):
        return f"{f}:{_url_normalizada(reg['url'])}"
    return f"{f}:{normalizar_titulo(reg.get('titulo'))}|{reg.get('fecha_publicacion') or ''}"


def parsear_csv_texto(
    texto: str,
    nombre: str = "",
    fuente: str | None = None,
    pista: str = "",
    ahora: date | datetime | None = None,
) -> dict[str, Any]:
    """Parsea un CSV ya decodificado. Devuelve {'fuente','clips':[...],'diario':[...]}."""
    filas = _leer_filas(texto)
    vacio = {"fuente": "desconocido", "clips": [], "diario": [], "archivo": nombre}
    if len(filas) < 1:
        return vacio
    headers = filas[0]
    mapa = _mapear_encabezados(headers)
    norm = {normalizar_encabezado(h) for h in headers}
    src = _detectar_fuente(norm, Path(nombre).name, fuente, pista)
    if src == "desconocido" or not mapa:
        return vacio
    nivel_clip = any(k in mapa for k in ("titulo", "url")) or (
        "video_id" in mapa and "fecha" not in mapa
    )
    es_diario_nombre = any(k in _sin_tildes(nombre).lower() for k in ("overview", "totales", "grafico"))
    if es_diario_nombre and "titulo" not in mapa and "url" not in mapa:
        nivel_clip = False
    clips: list[dict] = []
    diario: list[dict] = []

    def val(fila: list[str], campo: str) -> str:
        i = mapa.get(campo)
        return fila[i].strip() if i is not None and i < len(fila) else ""

    for fila in filas[1:]:
        if not fila or not any(c.strip() for c in fila):
            continue
        if normalizar_encabezado(fila[0]) in _TOTALES or any(
            normalizar_encabezado(val(fila, c)) in _TOTALES for c in ("titulo", "video_id", "fecha")
        ):
            continue
        reg: dict[str, Any] = {"fuente": src, "archivo": Path(nombre).name}
        for campo in _CAMPOS_ENTERO:
            reg[campo] = parse_entero(val(fila, campo)) if campo in mapa else None
        for campo in _CAMPOS_PCT | {"ctr_pct"}:
            reg[campo] = parse_porcentaje(val(fila, campo)) if campo in mapa else None
        reg["horas_vistas"] = parse_numero(val(fila, "horas_vistas"), solo_decimal=True) if "horas_vistas" in mapa else None
        reg["prom_vista_s"] = parse_duracion(val(fila, "prom_vista_s")) if "prom_vista_s" in mapa else None
        fecha_raw = val(fila, "fecha") if "fecha" in mapa else ""
        fecha = parse_fecha(fecha_raw, ahora) if fecha_raw else None
        dt_pub = parse_fecha_hora(fecha_raw) if fecha_raw else None
        if nivel_clip:
            titulo = val(fila, "titulo")
            url = val(fila, "url")
            vid = _id_youtube(val(fila, "video_id")) or _id_youtube(url) if src == "youtube" else ""
            if not (titulo or url or vid):
                continue
            reg.update(
                {
                    "tipo": TIPO_CLIP,
                    "titulo": titulo,
                    "url": url,
                    "video_id": vid,
                    "fecha_publicacion": fecha,
                    "fecha_hora_publicacion": dt_pub.isoformat(timespec="minutes") if dt_pub else None,
                    "duracion_s": parse_duracion(val(fila, "duracion")) if "duracion" in mapa else None,
                }
            )
            reg["clave"] = _clave(reg)
            clips.append(reg)
        else:
            if not fecha:
                continue
            reg.update({"tipo": TIPO_DIARIO, "fecha_dia": fecha, "clave": f"{src}:dia:{fecha}"})
            diario.append(reg)
    return {"fuente": src, "clips": clips, "diario": diario, "archivo": nombre}


def _iterar_csvs(ruta: Path) -> Iterable[tuple[str, bytes, str]]:
    """Itera (nombre, bytes, pista) de un .csv, un .zip o una carpeta."""
    if ruta.is_dir():
        for p in sorted(ruta.rglob("*")):
            if p.suffix.lower() == ".csv":
                yield p.name, p.read_bytes(), str(p.parent)
            elif p.suffix.lower() == ".zip":
                yield from _iterar_csvs(p)
        return
    if ruta.suffix.lower() == ".zip":
        with zipfile.ZipFile(ruta) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if info.filename.lower().endswith(".csv"):
                    yield Path(info.filename).name, zf.read(info), f"{ruta.name}/{info.filename}"
        return
    yield ruta.name, ruta.read_bytes(), ruta.name


# --------------------------------------------------------------------------- Índice de vinculación
def _leer_json(path: Path) -> Any:
    for cand in (path, path.with_name(path.name + ".bak")):
        try:
            if cand.exists():
                return json.loads(cand.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
    return None


def _leer_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        if not path.exists():
            return out
        for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                d = json.loads(ln)
            except Exception:
                continue
            if isinstance(d, dict):
                out.append(d)
    except Exception:
        pass
    return out


def _clave_clip_desde_archivo(clip_archivo: Any) -> str:
    partes = [p for p in re.split(r"[\\/]+", str(clip_archivo or "")) if p]
    if partes and re.search(r"\.\w{2,4}$", partes[-1]):
        partes = partes[:-1]
    return "/".join(partes[-2:])


def _campeon_desde_clave(clave: str) -> str:
    carpeta = clave.split("/")[0] if "/" in clave else ""
    if not carpeta or carpeta.lower().startswith("partida"):
        return ""
    return re.sub(r"\s*(?:game\s*\d+)?\s*\d{1,2}-\d{1,2}\s*$", "", carpeta, flags=re.I).strip()


def _titulo_desde_clave(clave: str) -> str:
    nombre = clave.split("/")[-1]
    return re.sub(r"^Clip_\d+_", "", nombre).replace("_", " ").strip()


class _Entrada:
    def __init__(self, clave: str) -> None:
        self.clave = clave
        self.video_ids: set[str] = set()
        self.urls: set[str] = set()
        self.tiktok_ids: set[str] = set()
        self.titulos: set[str] = set()
        self.fechas: dict[str, set[str]] = {}
        self.fechas_hora: dict[str, str] = {}
        self.meta: dict[str, Any] = {}

    def meta_publica(self) -> dict[str, Any]:
        return {k: self.meta.get(k) for k in ("campeon", "duracion_s", "gancho_overlay", "cta_overlay", "angulo", "plantilla") if self.meta.get(k) not in (None, "")}


def construir_indice(publicaciones: Path, metricas: Path) -> list[_Entrada]:
    entradas: dict[str, _Entrada] = {}

    def get(clave: str) -> _Entrada:
        if clave not in entradas:
            entradas[clave] = _Entrada(clave)
        return entradas[clave]

    def registrar_url(e: _Entrada, url: Any) -> None:
        if not url:
            return
        e.urls.add(_url_normalizada(url))
        tid = _id_tiktok(url)
        if tid:
            e.tiktok_ids.add(tid)
        yid = _id_youtube(url)
        if yid:
            e.video_ids.add(yid)

    for ev in _leer_jsonl(metricas):
        if ev.get("tipo") in (TIPO_CLIP, TIPO_DIARIO):
            continue
        clave = _clave_clip_desde_archivo(ev.get("clip_archivo"))
        if not clave:
            continue
        e = get(clave)
        for k in ("campeon", "duracion_s", "gancho_overlay", "cta_overlay", "angulo", "plantilla"):
            if ev.get(k) not in (None, ""):
                e.meta[k] = ev[k]
        for k in ("titulo_yt", "titulo", "caption", "evento_texto"):
            if ev.get(k):
                e.titulos.add(normalizar_titulo(ev[k]))
        if ev.get("gancho_overlay"):
            e.titulos.add(normalizar_titulo(ev["gancho_overlay"]))
        if ev.get("video_id"):
            e.video_ids.add(str(ev["video_id"]))
        registrar_url(e, ev.get("url"))
        plat_ev = str(ev.get("plataforma") or "").lower()
        dt_ev = parse_fecha_hora(ev.get("fecha"))
        if plat_ev and dt_ev and plat_ev not in e.fechas_hora:
            e.fechas_hora[plat_ev] = dt_ev.isoformat(timespec="minutes")

    data = _leer_json(publicaciones)
    clips = data.get("clips") if isinstance(data, dict) else None
    for clave, plats in (clips or {}).items():
        if not isinstance(plats, dict):
            continue
        e = get(str(clave))
        e.meta.setdefault("campeon", _campeon_desde_clave(str(clave)))
        e.titulos.add(normalizar_titulo(_titulo_desde_clave(str(clave))))
        for plat, info in plats.items():
            if not isinstance(info, dict):
                continue
            if info.get("video_id"):
                e.video_ids.add(str(info["video_id"]))
            registrar_url(e, info.get("url"))
            for k in ("titulo", "caption"):
                if info.get(k):
                    e.titulos.add(normalizar_titulo(info[k]))
            if info.get("estado") == "publicado" or info.get("programado_para"):
                f = parse_fecha(info.get("programado_para") or info.get("fecha"))
                if f:
                    e.fechas.setdefault(str(plat).lower(), set()).add(f)
                dt_p = parse_fecha_hora(info.get("fecha") or info.get("programado_para"))
                if dt_p:
                    e.fechas_hora[str(plat).lower()] = dt_p.isoformat(timespec="minutes")
    for e in entradas.values():
        e.titulos.discard("")
    return list(entradas.values())


def vincular_registro(reg: dict, indice: list[_Entrada]) -> tuple[_Entrada | None, str]:
    """Busca la entrada de publicaciones/métricas que corresponde al registro importado."""
    vid = reg.get("video_id")
    if vid:
        for e in indice:
            if vid in e.video_ids:
                return e, "video_id"
    url = reg.get("url")
    if url:
        tid, nu = _id_tiktok(url), _url_normalizada(url)
        for e in indice:
            if (tid and tid in e.tiktok_ids) or (nu and nu in e.urls and "/tiktokstudio/" not in nu):
                return e, "url"
    tit = normalizar_titulo(reg.get("titulo"))
    fecha = reg.get("fecha_publicacion")
    plat = reg.get("fuente")
    if tit:
        exactos = [e for e in indice if tit in e.titulos]
        if not exactos:
            exactos = [
                e for e in indice
                if any(len(t) >= 12 and (t in tit or (len(tit) >= 12 and tit in t)) for t in e.titulos)
            ]
        if len(exactos) > 1 and fecha:
            exactos = [e for e in exactos if fecha in e.fechas.get(plat, set())] or exactos
        if len(exactos) == 1:
            return exactos[0], "titulo"
    if fecha:
        cand = [e for e in indice if fecha in e.fechas.get(plat, set())]
        if len(cand) == 1:
            return cand[0], "fecha"
    return None, ""


def _clasificar_angulo(texto: str) -> str:
    try:
        import titulos_ia as _ti

        return str(_ti.clasificar_angulo_copy(texto))
    except Exception:
        return ""


def _detectar_plantilla(texto: str) -> str:
    try:
        import titulos_ia as _ti

        return str(_ti.detectar_patron_plantilla(texto) or "")
    except Exception:
        return ""


def enriquecer_registro(reg: dict, indice: list[_Entrada]) -> dict:
    e, metodo = vincular_registro(reg, indice)
    reg["vinculo"] = metodo or None
    reg["clip_clave"] = e.clave if e else None
    if e is not None:
        for k, v in e.meta_publica().items():
            if reg.get(k) in (None, ""):
                reg[k] = v
        plat_reg = str(reg.get("fuente") or "").lower()
        if not reg.get("fecha_hora_publicacion") and plat_reg in e.fechas_hora:
            reg["fecha_hora_publicacion"] = e.fechas_hora[plat_reg]
    texto = reg.get("gancho_overlay") or reg.get("titulo") or ""
    if texto:
        reg.setdefault("angulo", None)
        if not reg.get("angulo"):
            reg["angulo"] = _clasificar_angulo(texto) or None
        if not reg.get("plantilla"):
            reg["plantilla"] = _detectar_plantilla(texto) or None
    return reg


# --------------------------------------------------------------------------- Persistencia idempotente
def _sin_volatiles(reg: dict) -> dict:
    return {k: v for k, v in reg.items() if k != "importado_en"}


def guardar_registros(registros: list[dict], destino: Path) -> dict[str, int]:
    """Upsert por 'clave' en un JSONL. Reimportar el mismo CSV no duplica ni reescribe de más."""
    existentes = _leer_jsonl(destino)
    orden: list[str] = []
    por_clave: dict[str, dict] = {}
    for r in existentes:
        c = r.get("clave")
        if not c:
            continue
        if c not in por_clave:
            orden.append(c)
        por_clave[c] = r
    nuevos = actualizados = sin_cambios = 0
    ahora = datetime.now().isoformat(timespec="seconds")
    for r in registros:
        c = r["clave"]
        previo = por_clave.get(c)
        if previo is None:
            nuevos += 1
            orden.append(c)
            por_clave[c] = {**r, "importado_en": ahora}
        elif _sin_volatiles(previo) == _sin_volatiles(r):
            sin_cambios += 1
        else:
            actualizados += 1
            por_clave[c] = {**r, "importado_en": ahora}
    if nuevos or actualizados:
        destino.parent.mkdir(parents=True, exist_ok=True)
        tmp = destino.with_name(destino.name + ".tmp")
        tmp.write_text(
            "".join(json.dumps(por_clave[c], ensure_ascii=False) + "\n" for c in orden), encoding="utf-8"
        )
        os.replace(tmp, destino)
    return {"nuevos": nuevos, "actualizados": actualizados, "sin_cambios": sin_cambios}


def importar_csv(
    ruta: Path | str,
    fuente: str | None = None,
    base_dir: Path | str | None = None,
    destino: Path | str | None = None,
    publicaciones_path: Path | str | None = None,
    metricas_path: Path | str | None = None,
    persistir: bool = True,
    ahora: date | datetime | None = None,
) -> dict[str, Any]:
    """Importa un CSV/ZIP/carpeta de TikTok Studio o YouTube Studio. Devuelve un resumen."""
    rutas = _rutas(base_dir, destino, publicaciones_path, metricas_path)
    resumen: dict[str, Any] = {
        "ok": False, "archivos": [], "registros": 0, "diarios": 0, "vinculados": 0,
        "nuevos": 0, "actualizados": 0, "sin_cambios": 0, "omitidos": [], "errores": [],
        "destino": str(rutas["destino"]), "detalle": [],
    }
    p = Path(str(ruta).strip().strip('"'))
    if not p.exists():
        resumen["errores"].append(f"No existe la ruta: {p}")
        return resumen
    clips: list[dict] = []
    diarios: list[dict] = []
    try:
        for nombre, datos, pista in _iterar_csvs(p):
            try:
                r = parsear_csv_texto(_decodificar(datos), nombre, fuente, pista, ahora)
            except Exception as ex:
                resumen["errores"].append(f"{nombre}: {ex}")
                continue
            if r["fuente"] == "desconocido" or not (r["clips"] or r["diario"]):
                resumen["omitidos"].append(nombre)
                continue
            resumen["archivos"].append({"archivo": nombre, "fuente": r["fuente"], "clips": len(r["clips"]), "diario": len(r["diario"])})
            clips.extend(r["clips"])
            diarios.extend(r["diario"])
    except (zipfile.BadZipFile, OSError) as ex:
        resumen["errores"].append(f"No se pudo leer {p.name}: {ex}")
        return resumen
    indice = construir_indice(rutas["publicaciones"], rutas["metricas"]) if clips else []
    # Deduplicar dentro del mismo import (última aparición gana).
    unicos: dict[str, dict] = {}
    for reg in clips:
        unicos[reg["clave"]] = enriquecer_registro(reg, indice)
    for reg in diarios:
        unicos[reg["clave"]] = reg
    registros = list(unicos.values())
    resumen["registros"] = sum(1 for r in registros if r["tipo"] == TIPO_CLIP)
    resumen["diarios"] = sum(1 for r in registros if r["tipo"] == TIPO_DIARIO)
    resumen["vinculados"] = sum(1 for r in registros if r.get("clip_clave"))
    resumen["detalle"] = registros
    if persistir and registros:
        resumen.update(guardar_registros(registros, rutas["destino"]))
    resumen["ok"] = bool(registros)
    if not registros and not resumen["errores"]:
        resumen["errores"].append("No se encontraron filas de clips válidas (revisá que sea un CSV de TikTok/YouTube Studio).")
    return resumen


# --------------------------------------------------------------------------- Insights
def cargar_registros_analytics(
    base_dir: Path | str | None = None,
    destino: Path | str | None = None,
    metricas_path: Path | str | None = None,
    incluir_metricas: bool = True,
) -> list[dict]:
    """Registros importados + eventos de metricas_clips.jsonl con vistas_24h (sin duplicar clips)."""
    rutas = _rutas(base_dir, destino, None, metricas_path)
    regs = [r for r in _leer_jsonl(rutas["destino"]) if r.get("tipo") in (TIPO_CLIP, TIPO_DIARIO)]
    if incluir_metricas:
        vistos = {r.get("clip_clave") for r in regs if r.get("tipo") == TIPO_CLIP and r.get("clip_clave")}
        for ev in _leer_jsonl(rutas["metricas"]):
            m = ev.get("metricas") if isinstance(ev.get("metricas"), dict) else {}
            vistas = parse_entero(m.get("vistas_24h"))
            clave = _clave_clip_desde_archivo(ev.get("clip_archivo"))
            if vistas is None or not clave or clave in vistos:
                continue
            vistos.add(clave)
            regs.append(
                {
                    "tipo": TIPO_CLIP, "fuente": ev.get("plataforma") or "metricas", "clave": f"metricas:{clave}",
                    "clip_clave": clave, "titulo": ev.get("titulo_yt") or "", "vistas": vistas,
                    "comentarios": parse_entero(m.get("comentarios")), "likes": parse_entero(m.get("likes")),
                    "compartidos": parse_entero(m.get("compartidos")),
                    "fecha_publicacion": parse_fecha(ev.get("fecha")),
                    "duracion_s": ev.get("duracion_s"), "campeon": ev.get("campeon"),
                    "gancho_overlay": ev.get("gancho_overlay"), "cta_overlay": ev.get("cta_overlay"),
                    "angulo": ev.get("angulo"),
                }
            )
    return regs


def clasificar_tipo_gancho(texto: Any, angulo: str | None = None) -> str:
    """'pregunta' si tiene signo de pregunta, 'desventaja' si el ángulo lo es, si no 'descriptivo'."""
    s = str(texto or "")
    if "?" in s or "¿" in s:
        return "pregunta"
    ang = angulo or _clasificar_angulo(s)
    if ang == "desventaja" or re.search(r"\b[1-5]\s?v\s?[1-5]\b", s.lower()):
        return "desventaja"
    return "descriptivo"


def rango_duracion(d: Any) -> str | None:
    n = parse_numero(d, solo_decimal=True)
    if n is None or n <= 0:
        return None
    r = round(n)
    if r <= 20:
        return "<=20s"
    if r <= 29:
        return "21-29s"
    if r <= 36:
        return "30-36s"
    return "37s+"


def _suma(vals: Iterable[Any]) -> int:
    return int(sum(v for v in vals if isinstance(v, (int, float))))


def _engagement(regs: list[dict]) -> float:
    base = [r for r in regs if (r.get("vistas") or 0) > 0]
    vistas = _suma(r.get("vistas") for r in base)
    inter = _suma((r.get("likes") or 0) + (r.get("comentarios") or 0) + (r.get("compartidos") or 0) for r in base)
    return round(inter / vistas * 100.0, 2) if vistas else 0.0


def _grupo(nombre: str, regs: list[dict]) -> dict[str, Any]:
    con_v = [r for r in regs if isinstance(r.get("vistas"), (int, float))]
    prom = round(_suma(r["vistas"] for r in con_v) / len(con_v), 1) if con_v else 0.0
    g: dict[str, Any] = {"grupo": nombre, "n": len(regs), "prom_vistas": prom, "engagement_pct": _engagement(regs)}
    vi = [r["vistas_interesadas"] for r in regs if isinstance(r.get("vistas_interesadas"), (int, float))]
    if vi:
        g["prom_vistas_interesadas"] = round(sum(vi) / len(vi), 1)
    return g


def _agrupar(regs: list[dict], clave_fn, orden: tuple[str, ...] | None = None) -> list[dict]:
    grupos: dict[str, list[dict]] = {}
    for r in regs:
        k = clave_fn(r)
        if k:
            grupos.setdefault(str(k), []).append(r)
    items = [_grupo(k, v) for k, v in grupos.items()]
    if orden:
        items.sort(key=lambda g: orden.index(g["grupo"]) if g["grupo"] in orden else 99)
    else:
        items.sort(key=lambda g: -g["prom_vistas"])
    return items


def _prom_vistas(regs: list[dict]) -> float:
    return _grupo("", regs)["prom_vistas"]


def _pct(a: float, b: float) -> int:
    return int(round((a / b - 1.0) * 100)) if b else 0


def combinar_registros_con_youtube(
    registros: list[dict] | None,
    videos_youtube: list[dict] | None,
    publicaciones_path: Path | str | None = None,
    metricas_path: Path | str | None = None,
) -> list[dict]:
    """Fusiona registros existentes con métricas en vivo de YouTube API y backfillea timestamps."""
    combinados = [dict(r) for r in (registros or [])]
    indice: list[_Entrada] = []
    pub_p = Path(publicaciones_path) if publicaciones_path is not None else None
    met_p = Path(metricas_path) if metricas_path is not None else None
    if (pub_p and pub_p.exists()) or (met_p and met_p.exists()):
        indice = construir_indice(pub_p or Path("__inexistente__"), met_p or Path("__inexistente__"))

    yt_por_id: dict[str, dict] = {}
    for r in combinados:
        if r.get("tipo", TIPO_CLIP) == TIPO_CLIP and str(r.get("fuente") or "").lower() == "youtube":
            vid = _id_youtube(r.get("video_id") or r.get("url"))
            if vid:
                yt_por_id[vid] = r

    for v in (videos_youtube or []):
        if not isinstance(v, dict):
            continue
        vid = _id_youtube(v.get("id") or v.get("video_id") or v.get("url"))
        raw_dt = v.get("published_at") or v.get("fecha")
        dt = parse_fecha_hora(raw_dt)
        fecha = parse_fecha(v.get("fecha") or v.get("published_at"))
        dt_iso = dt.isoformat(timespec="minutes") if dt else None
        vistas = parse_entero(v.get("vistas"))
        likes = parse_entero(v.get("likes"))
        comentarios = parse_entero(v.get("comentarios"))

        existente = yt_por_id.get(vid) if vid else None
        if existente is not None:
            for campo, val in (("vistas", vistas), ("likes", likes), ("comentarios", comentarios)):
                if val is not None and (existente.get(campo) is None or val > int(existente.get(campo) or 0)):
                    existente[campo] = val
            if not existente.get("fecha_hora_publicacion") and dt_iso:
                existente["fecha_hora_publicacion"] = dt_iso
            if not existente.get("fecha_publicacion") and fecha:
                existente["fecha_publicacion"] = fecha
            if not existente.get("url") and v.get("url"):
                existente["url"] = str(v.get("url"))
            if not existente.get("titulo") and v.get("titulo"):
                existente["titulo"] = str(v.get("titulo"))
        else:
            reg: dict[str, Any] = {
                "tipo": TIPO_CLIP,
                "fuente": "youtube",
                "clave": f"youtube:{vid or normalizar_titulo(v.get('titulo'))}",
                "video_id": vid,
                "titulo": str(v.get("titulo") or ""),
                "url": str(v.get("url") or (f"https://www.youtube.com/shorts/{vid}" if vid else "")),
                "vistas": vistas,
                "likes": likes,
                "comentarios": comentarios,
                "compartidos": None,
                "fecha_publicacion": fecha,
                "fecha_hora_publicacion": dt_iso,
                "duracion_s": parse_duracion(v.get("duracion_s")) if v.get("duracion_s") is not None else None,
            }
            if indice:
                enriquecer_registro(reg, indice)
            else:
                texto = reg.get("titulo") or ""
                if texto:
                    reg["angulo"] = _clasificar_angulo(texto) or None
            combinados.append(reg)
            if vid:
                yt_por_id[vid] = reg

    if indice:
        for r in combinados:
            if r.get("tipo", TIPO_CLIP) == TIPO_CLIP and not r.get("fecha_hora_publicacion"):
                e, _ = vincular_registro(r, indice)
                if e is not None:
                    plat_r = str(r.get("fuente") or "").lower()
                    if plat_r in e.fechas_hora:
                        r["fecha_hora_publicacion"] = e.fechas_hora[plat_r]
                    if not r.get("campeon") and e.meta.get("campeon"):
                        r["campeon"] = e.meta["campeon"]
                    if r.get("duracion_s") in (None, "") and e.meta.get("duracion_s") not in (None, ""):
                        r["duracion_s"] = e.meta["duracion_s"]
                    if not r.get("gancho_overlay") and e.meta.get("gancho_overlay"):
                        r["gancho_overlay"] = e.meta["gancho_overlay"]
                    if not r.get("angulo") and e.meta.get("angulo"):
                        r["angulo"] = e.meta["angulo"]
    return combinados


def _ritmo_diario(regs: list[dict]) -> list[dict]:
    por_dia: dict[tuple[str, str], int] = {}
    for r in regs:
        if r.get("fecha_publicacion"):
            k = (str(r.get("fuente")), r["fecha_publicacion"])
            por_dia[k] = por_dia.get(k, 0) + 1

    def etiqueta(r: dict) -> str | None:
        if not r.get("fecha_publicacion"):
            return None
        return "1-2/día" if por_dia[(str(r.get("fuente")), r["fecha_publicacion"])] <= 2 else "3+/día"

    return _agrupar(regs, etiqueta, ("1-2/día", "3+/día"))


ORDEN_VOLUMEN_DIA = ("1/día", "2/día", "3+/día")
ORDEN_ESPACIADO = ("<3h", "3-6h", "6-12h", "12h+ / otro día")
ORDEN_FRANJAS = ("Mañana (06-12)", "Tarde (12-18)", "Noche (18-24)", "Madrugada (00-06)")
NOMBRES_DIAS_SEMANA = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")


def _ritmo_diario_detallado(clips: list[dict]) -> list[dict]:
    por_dia: dict[tuple[str, str], int] = {}
    for r in clips:
        if r.get("fecha_publicacion"):
            k = (str(r.get("fuente")), r["fecha_publicacion"])
            por_dia[k] = por_dia.get(k, 0) + 1

    def etiqueta(r: dict) -> str | None:
        f = r.get("fecha_publicacion")
        if not f:
            return None
        n = por_dia[(str(r.get("fuente")), f)]
        if n <= 1:
            return "1/día"
        if n == 2:
            return "2/día"
        return "3+/día"

    return _agrupar(clips, etiqueta, ORDEN_VOLUMEN_DIA)


def _por_espaciado_horas(clips: list[dict]) -> tuple[list[dict], list[float]]:
    por_plat: dict[str, list[tuple[datetime, dict]]] = {}
    for r in clips:
        dt = parse_fecha_hora(r.get("fecha_hora_publicacion"))
        if dt is None:
            continue
        por_plat.setdefault(str(r.get("fuente") or "general").lower(), []).append((dt, r))

    etiquetados: list[tuple[str, dict]] = []
    deltas_24h: list[float] = []
    for items in por_plat.values():
        items.sort(key=lambda pair: pair[0])
        for idx in range(1, len(items)):
            dt_prev, _ = items[idx - 1]
            dt_act, reg = items[idx]
            delta_h = (dt_act - dt_prev).total_seconds() / 3600.0
            if delta_h < 0:
                continue
            if 0 < delta_h <= 24:
                deltas_24h.append(delta_h)
            if delta_h < 3:
                bucket = "<3h"
            elif delta_h < 6:
                bucket = "3-6h"
            elif delta_h < 12:
                bucket = "6-12h"
            else:
                bucket = "12h+ / otro día"
            etiquetados.append((bucket, reg))

    grupos: dict[str, list[dict]] = {}
    for b, r in etiquetados:
        grupos.setdefault(b, []).append(r)
    res = [_grupo(k, v) for k, v in grupos.items()]
    res.sort(key=lambda g: ORDEN_ESPACIADO.index(g["grupo"]) if g["grupo"] in ORDEN_ESPACIADO else 99)
    return res, deltas_24h


def _por_franja_horaria(clips: list[dict]) -> list[dict]:
    def etiqueta(r: dict) -> str | None:
        dt = parse_fecha_hora(r.get("fecha_hora_publicacion"))
        if dt is None:
            return None
        h = dt.hour
        if 6 <= h < 12:
            return "Mañana (06-12)"
        if 12 <= h < 18:
            return "Tarde (12-18)"
        if 18 <= h < 24:
            return "Noche (18-24)"
        return "Madrugada (00-06)"

    return _agrupar(clips, etiqueta, ORDEN_FRANJAS)


def _por_dia_semana(clips: list[dict]) -> list[dict]:
    def etiqueta(r: dict) -> str | None:
        f = r.get("fecha_publicacion")
        if f:
            try:
                return NOMBRES_DIAS_SEMANA[date.fromisoformat(str(f)[:10]).weekday()]
            except ValueError:
                pass
        dt = parse_fecha_hora(r.get("fecha_hora_publicacion"))
        if dt is not None:
            return NOMBRES_DIAS_SEMANA[dt.weekday()]
        return None

    return _agrupar(clips, etiqueta, NOMBRES_DIAS_SEMANA)


def _resumen_cadencia_actual(clips: list[dict], deltas_24h: list[float] | None = None) -> dict[str, Any]:
    n = len(clips)
    if n == 0:
        return {
            "dias_activos": 0,
            "span_dias": 0,
            "prom_clips_dia_activo": 0.0,
            "intervalo_mediano_h": None,
            "n_con_hora": 0,
            "muestra_nivel": "sin_datos",
        }
    fechas: list[date] = []
    fechas_set: set[str] = set()
    n_con_hora = 0
    for r in clips:
        f = r.get("fecha_publicacion")
        if f:
            try:
                d = date.fromisoformat(str(f)[:10])
                fechas.append(d)
                fechas_set.add(d.isoformat())
            except ValueError:
                pass
        if parse_fecha_hora(r.get("fecha_hora_publicacion")) is not None:
            n_con_hora += 1
    dias_activos = len(fechas_set)
    span_dias = ((max(fechas) - min(fechas)).days + 1) if fechas else 0
    prom_dia = round(len(fechas) / dias_activos, 2) if dias_activos > 0 else 0.0
    if deltas_24h is None:
        _, deltas_24h = _por_espaciado_horas(clips)
    med_h = round(float(statistics.median(deltas_24h)), 1) if deltas_24h else None
    if n < 10:
        nivel = "baja"
    elif n < 25:
        nivel = "media"
    else:
        nivel = "alta"
    return {
        "dias_activos": dias_activos,
        "span_dias": span_dias,
        "prom_clips_dia_activo": prom_dia,
        "intervalo_mediano_h": med_h,
        "n_con_hora": n_con_hora,
        "muestra_nivel": nivel,
    }


def generar_insights_analytics(
    registros: list[dict] | None = None,
    base_dir: Path | str | None = None,
    destino: Path | str | None = None,
    metricas_path: Path | str | None = None,
    min_muestra: int = MIN_MUESTRA,
    videos_youtube: list[dict] | None = None,
    publicaciones_path: Path | str | None = None,
) -> dict[str, Any]:
    """Calcula resumen, cruces, cadencia y recomendaciones. Sin datos devuelve un resultado neutro."""
    rutas = _rutas(base_dir, destino, publicaciones_path, metricas_path)
    origen_disco = registros is None
    if registros is None:
        registros = cargar_registros_analytics(base_dir, destino, metricas_path)
    if videos_youtube is not None or (origen_disco and rutas["publicaciones"].exists()):
        registros = combinar_registros_con_youtube(
            registros,
            videos_youtube,
            publicaciones_path=rutas["publicaciones"],
            metricas_path=rutas["metricas"],
        )
    clips = [r for r in registros if r.get("tipo", TIPO_CLIP) == TIPO_CLIP and isinstance(r.get("vistas"), (int, float))]
    diarios = [r for r in registros if r.get("tipo") == TIPO_DIARIO]
    vacio: dict[str, Any] = {
        "hay_datos": False, "n_clips": 0, "resumen": {}, "por_plataforma": [], "por_duracion": [],
        "por_campeon": [], "por_gancho": [], "por_angulo": [], "por_frecuencia": [],
        "cadencia": {
            "por_volumen_dia": [],
            "por_espaciado": [],
            "por_franja": [],
            "por_dia_semana": [],
            "habito": _resumen_cadencia_actual([]),
        },
        "recomendaciones": ["Todavía no hay datos: importá un CSV de TikTok Studio o YouTube Studio para ver insights."],
    }
    if not clips:
        vacio["texto"] = formatear_insights_texto(vacio)
        return vacio

    for r in clips:
        r.setdefault("_gancho_tipo", clasificar_tipo_gancho(r.get("gancho_overlay") or r.get("titulo"), r.get("angulo")))
    vistas = _suma(r["vistas"] for r in clips)
    prom = _prom_vistas(clips)
    follows = _suma(r.get("follows") for r in clips) or _suma(r.get("follows") for r in diarios)
    subs = _suma(r.get("suscriptores") for r in clips) or _suma(r.get("suscriptores") for r in diarios)
    resumen = {
        "vistas_total": vistas,
        "vistas_interesadas_total": _suma(r.get("vistas_interesadas") for r in clips) or None,
        "prom_vistas": prom,
        "likes": _suma(r.get("likes") for r in clips),
        "comentarios": _suma(r.get("comentarios") for r in clips),
        "compartidos": _suma(r.get("compartidos") for r in clips),
        "engagement_pct": _engagement(clips),
        "follows": follows or None,
        "suscriptores": subs or None,
    }
    por_dur = _agrupar(clips, lambda r: rango_duracion(r.get("duracion_s")), RANGOS_DURACION)
    por_gancho = _agrupar(clips, lambda r: r["_gancho_tipo"], TIPOS_GANCHO)
    por_frec = _ritmo_diario(clips)
    por_vol = _ritmo_diario_detallado(clips)
    por_esp, deltas_24h = _por_espaciado_horas(clips)
    por_franja = _por_franja_horaria(clips)
    por_dia = _por_dia_semana(clips)
    habito = _resumen_cadencia_actual(clips, deltas_24h)

    recs: list[str] = []

    def comparar(titulo_si: str, titulo_no: str, sub: list[dict], resto: list[dict], mejor_msg: str, peor_msg: str) -> None:
        if len(sub) < min_muestra or len(resto) < min_muestra:
            return
        a, b = _prom_vistas(sub), _prom_vistas(resto)
        if b <= 0:
            return
        delta = _pct(a, b)
        datos = f"{titulo_si}: {a:,.0f} vistas prom. (n={len(sub)}) vs {titulo_no}: {b:,.0f} (n={len(resto)})".replace(",", ".")
        if a / b >= UMBRAL_MEJOR:
            recs.append(f"{mejor_msg} (+{delta}%). {datos}.")
        elif a / b <= UMBRAL_PEOR:
            recs.append(f"{peor_msg} ({delta}%). {datos}.")

    con_dur = [r for r in clips if parse_numero(r.get("duracion_s"), solo_decimal=True)]
    cortos = [r for r in con_dur if round(float(parse_numero(r["duracion_s"], solo_decimal=True))) <= 22]
    largos = [r for r in con_dur if r not in cortos]
    comparar("≤22 s", ">22 s", cortos, largos,
             "Los clips de 22 s o menos rinden más: priorizá cortes cortos (menos pre/post-roll)",
             "Los clips de 22 s o menos rinden menos: no recortes de más, dejá que la jugada respire")
    mejores = [g for g in por_dur if g["n"] >= min_muestra and prom and g["prom_vistas"] / prom >= UMBRAL_MEJOR]
    if mejores:
        m = max(mejores, key=lambda g: g["prom_vistas"])
        recs.append(f"El rango de duración {m['grupo']} es el mejor ({m['prom_vistas']:,.0f} vistas prom., n={m['n']}).".replace(",", "."))
    pregunta = [r for r in clips if r["_gancho_tipo"] == "pregunta"]
    comparar("gancho con pregunta", "resto", pregunta, [r for r in clips if r not in pregunta],
             "Los ganchos con pregunta superan al resto: usá más preguntas en el overlay",
             "Los ganchos con pregunta rinden menos que los descriptivos: probá ganchos afirmativos")
    desv = [r for r in clips if r["_gancho_tipo"] == "desventaja"]
    comparar("gancho de desventaja (1v2, 1 de vida…)", "resto", desv, [r for r in clips if r not in desv],
             "Los ganchos de desventaja funcionan mejor: destacá el 1vX o la vida mínima desde el segundo 0",
             "Los ganchos de desventaja no están rindiendo mejor: no los fuerces si la jugada no lo justifica")
    tres = [r for r in clips if _ritmo_etiqueta(r, clips) == "3+/día"]
    uno_dos = [r for r in clips if _ritmo_etiqueta(r, clips) == "1-2/día"]
    if len(tres) >= min_muestra and len(uno_dos) >= min_muestra:
        a, b = _prom_vistas(tres), _prom_vistas(uno_dos)
        if b > 0 and a / b <= UMBRAL_PEOR:
            recs.append(
                f"Subir 3+ clips el mismo día baja el promedio ({_pct(a, b)}%: {a:,.0f} vs {b:,.0f} vistas). Limitá a 1-2 por día.".replace(",", ".")
            )
        elif b > 0 and a / b >= UMBRAL_MEJOR:
            recs.append(f"Los días con 3+ clips rinden más (+{_pct(a, b)}%): mantené ese ritmo.")
    esp_aptos = [g for g in por_esp if g["n"] >= min_muestra]
    if esp_aptos and prom:
        top_e = max(esp_aptos, key=lambda g: g["prom_vistas"])
        peor_e = min(esp_aptos, key=lambda g: g["prom_vistas"])
        if top_e["prom_vistas"] / prom >= UMBRAL_MEJOR:
            recs.append(
                f"Espaciar publicaciones {top_e['grupo']} rinde mejor ({top_e['prom_vistas']:,.0f} vistas prom., n={top_e['n']}).".replace(",", ".")
            )
        elif peor_e["prom_vistas"] / prom <= UMBRAL_PEOR:
            recs.append(
                f"Publicar con intervalo {peor_e['grupo']} rinde por debajo del promedio ({peor_e['prom_vistas']:,.0f} vistas, n={peor_e['n']}).".replace(",", ".")
            )
    fr_aptos = [g for g in por_franja if g["n"] >= min_muestra]
    if fr_aptos and prom:
        top_f = max(fr_aptos, key=lambda g: g["prom_vistas"])
        peor_f = min(fr_aptos, key=lambda g: g["prom_vistas"])
        if top_f["prom_vistas"] / prom >= UMBRAL_MEJOR:
            recs.append(
                f"La franja {top_f['grupo']} es tu mejor horario ({top_f['prom_vistas']:,.0f} vistas prom., n={top_f['n']}).".replace(",", ".")
            )
        elif peor_f["prom_vistas"] / prom <= UMBRAL_PEOR:
            recs.append(
                f"La franja {peor_f['grupo']} viene más floja ({peor_f['prom_vistas']:,.0f} vistas prom., n={peor_f['n']}).".replace(",", ".")
            )
    por_camp = _agrupar([r for r in clips if r.get("campeon")], lambda r: r.get("campeon"))
    aptos = [g for g in por_camp if g["n"] >= min_muestra]
    if aptos and prom:
        top = aptos[0]
        if top["prom_vistas"] / prom >= UMBRAL_MEJOR:
            recs.append(f"{top['grupo']} es tu campeón más fuerte ({top['prom_vistas']:,.0f} vistas prom., n={top['n']}): grabá más partidas con él.".replace(",", "."))
        if len(aptos) > 1 and aptos[-1]["prom_vistas"] / prom <= UMBRAL_PEOR:
            recs.append(f"{aptos[-1]['grupo']} rinde por debajo del promedio ({aptos[-1]['prom_vistas']:,.0f} vistas, n={aptos[-1]['n']}): elegí mejor sus jugadas.".replace(",", "."))
    if not recs:
        recs.append("Aún no hay diferencias claras entre grupos; seguí importando CSV para tener más muestra.")

    res = {
        "hay_datos": True, "n_clips": len(clips), "resumen": resumen,
        "por_plataforma": _agrupar(clips, lambda r: r.get("fuente")),
        "por_duracion": por_dur, "por_campeon": por_camp, "por_gancho": por_gancho,
        "por_angulo": _agrupar(clips, lambda r: r.get("angulo")), "por_frecuencia": por_frec,
        "cadencia": {
            "por_volumen_dia": por_vol,
            "por_espaciado": por_esp,
            "por_franja": por_franja,
            "por_dia_semana": por_dia,
            "habito": habito,
        },
        "recomendaciones": recs,
    }
    for r in clips:
        r.pop("_gancho_tipo", None)
    res["texto"] = formatear_insights_texto(res)
    return res


def _ritmo_etiqueta(reg: dict, regs: list[dict]) -> str | None:
    if not reg.get("fecha_publicacion"):
        return None
    n = sum(1 for r in regs if r.get("fecha_publicacion") == reg["fecha_publicacion"] and r.get("fuente") == reg.get("fuente"))
    return "1-2/día" if n <= 2 else "3+/día"


def formatear_insights_texto(ins: dict) -> str:
    """Texto plano en español para consola/UI."""
    lineas: list[str] = []
    r = ins.get("resumen") or {}
    if r:
        lineas.append(
            f"{ins.get('n_clips', 0)} clips · {r['vistas_total']:,} vistas · prom. {r['prom_vistas']:,.0f} · "
            f"engagement {r['engagement_pct']}%".replace(",", ".")
        )
        if r.get("vistas_interesadas_total"):
            lineas.append(f"Vistas interesadas: {r['vistas_interesadas_total']:,}".replace(",", "."))
        if r.get("follows") or r.get("suscriptores"):
            lineas.append(f"Seguidores nuevos: {r.get('follows') or 0} · Suscriptores: {r.get('suscriptores') or 0}")
    for titulo, clave in (("Duración", "por_duracion"), ("Gancho", "por_gancho"), ("Ritmo diario", "por_frecuencia"), ("Campeón", "por_campeon")):
        grupos = ins.get(clave) or []
        if grupos:
            lineas.append(f"{titulo}: " + " | ".join(f"{g['grupo']} {g['prom_vistas']:,.0f} (n={g['n']})".replace(",", ".") for g in grupos[:6]))
    cad = ins.get("cadencia") or {}
    for titulo, clave in (("Espaciado", "por_espaciado"), ("Franja horaria", "por_franja")):
        grupos = cad.get(clave) or []
        if grupos:
            lineas.append(f"{titulo}: " + " | ".join(f"{g['grupo']} {g['prom_vistas']:,.0f} (n={g['n']})".replace(",", ".") for g in grupos[:6]))
    lineas.append("Recomendaciones:")
    lineas.extend(f"• {x}" for x in ins.get("recomendaciones") or [])
    return "\n".join(lineas)


# --------------------------------------------------------------------------- Asesor estratégico (local + IA)
_MAP_ESPACIADO_HORAS = {
    "<3h": 3,
    "3-6h": 4,
    "6-12h": 6,
    "12h+ / otro día": 8,
}


def _clamp_int(valor: Any, minimo: int, maximo: int, default: int) -> int:
    try:
        if isinstance(valor, bool):
            return default
        n = int(round(float(valor)))
    except (TypeError, ValueError):
        return default
    return max(minimo, min(maximo, n))


def _lista_textos(valor: Any, maximo: int, fallback: list[str]) -> list[str]:
    if not isinstance(valor, list):
        return list(fallback[:maximo])
    out: list[str] = []
    for item in valor:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
        if len(out) >= maximo:
            break
    return out if out else list(fallback[:maximo])


def _plan_estrategia_local(insights: dict | None, config_publicador: dict | None = None) -> dict[str, Any]:
    """Calcula un plan de cadencia determinístico a partir de métricas locales (funciona sin IA)."""
    ins = insights if isinstance(insights, dict) else {}
    cfg = config_publicador if isinstance(config_publicador, dict) else {}
    cad = ins.get("cadencia") if isinstance(ins.get("cadencia"), dict) else {}
    habito = cad.get("habito") if isinstance(cad.get("habito"), dict) else {}
    n_clips = int(ins.get("n_clips") or 0)
    nivel = str(habito.get("muestra_nivel") or ("sin_datos" if n_clips == 0 else ("baja" if n_clips < 10 else ("media" if n_clips < 25 else "alta"))))
    resumen = ins.get("resumen") or {}
    prom_general = float(resumen.get("prom_vistas") or 0.0)

    base_yt = _clamp_int(cfg.get("max_publicaciones_dia", 2), 1, 6, 2)
    base_tt = _clamp_int(cfg.get("max_publicaciones_tiktok_dia", base_yt), 1, 6, base_yt)
    base_int = _clamp_int(cfg.get("intervalo_horas", 4), 2, 12, 4)

    if n_clips <= 0:
        return {
            "origen": "local",
            "modelo": "",
            "muestra_nivel": "sin_datos",
            "n_clips": 0,
            "diagnostico": "Todavía no hay clips con métricas para medir tu cadencia real.",
            "clips_dia_yt": base_yt,
            "clips_dia_tt": base_tt,
            "intervalo_horas": base_int,
            "franja_recomendada": "Tarde/Noche (18-22)",
            "dias_fuertes": [],
            "acciones_repetir": [
                "Mantené una base constante de 1–2 clips por día para juntar datos reales.",
                "Espaciá las subidas al menos 4 horas para no competir entre tus propios clips.",
                "Actualizá métricas de YouTube o importá CSV de TikTok Studio después de 10–15 clips.",
            ],
            "acciones_evitar": [
                "No subas muchos clips juntos en la misma hora al arrancar.",
                "Evitá sacar conclusiones con menos de 10–15 publicaciones.",
            ],
            "aviso_muestra": "Sin datos todavía: actualizá métricas de YouTube o importá un CSV para personalizar el plan.",
        }

    # Volumen diario recomendado
    clips_yt = base_yt
    clips_tt = base_tt
    por_vol = [g for g in (cad.get("por_volumen_dia") or []) if int(g.get("n") or 0) >= MIN_MUESTRA]
    por_frec = [g for g in (ins.get("por_frecuencia") or []) if int(g.get("n") or 0) >= MIN_MUESTRA]
    if por_vol:
        mejor_v = max(por_vol, key=lambda g: float(g.get("prom_vistas") or 0.0))
        mapa_vol = {"1/día": 1, "2/día": 2, "3+/día": 3}
        if prom_general > 0 and float(mejor_v.get("prom_vistas") or 0.0) / prom_general >= 1.1:
            sug = mapa_vol.get(mejor_v["grupo"], base_yt)
            clips_yt = _clamp_int(sug, 1, 6, base_yt)
            clips_tt = _clamp_int(sug, 1, 6, base_tt)
    elif len(por_frec) >= 2:
        por_g = {g["grupo"]: float(g.get("prom_vistas") or 0.0) for g in por_frec}
        if por_g.get("3+/día", 0) > 0 and por_g.get("1-2/día", 0) > 0:
            if por_g["3+/día"] / por_g["1-2/día"] <= UMBRAL_PEOR:
                clips_yt = min(base_yt, 2)
                clips_tt = min(base_tt, 2)
            elif por_g["3+/día"] / por_g["1-2/día"] >= UMBRAL_MEJOR:
                clips_yt = max(base_yt, 3)
                clips_tt = max(base_tt, 3)

    # Intervalo recomendado
    intervalo = base_int
    por_esp = [g for g in (cad.get("por_espaciado") or []) if int(g.get("n") or 0) >= MIN_MUESTRA]
    if por_esp and prom_general > 0:
        mejor_e = max(por_esp, key=lambda g: float(g.get("prom_vistas") or 0.0))
        if float(mejor_e.get("prom_vistas") or 0.0) / prom_general >= 1.08:
            intervalo = _clamp_int(_MAP_ESPACIADO_HORAS.get(mejor_e["grupo"], base_int), 2, 12, base_int)

    # Mejor franja horaria
    franja = "Tarde/Noche (18-22)"
    por_franja = [g for g in (cad.get("por_franja") or []) if int(g.get("n") or 0) >= MIN_MUESTRA]
    if por_franja:
        franja = str(max(por_franja, key=lambda g: float(g.get("prom_vistas") or 0.0))["grupo"])

    # Días fuertes
    por_dia = [
        g for g in (cad.get("por_dia_semana") or [])
        if int(g.get("n") or 0) >= MIN_MUESTRA and (prom_general <= 0 or float(g.get("prom_vistas") or 0.0) >= prom_general)
    ]
    por_dia.sort(key=lambda g: -float(g.get("prom_vistas") or 0.0))
    dias_fuertes = [str(g["grupo"]) for g in por_dia[:3]]

    # Diagnóstico
    prom_txt = f"{prom_general:,.0f}".replace(",", ".")
    eng = resumen.get("engagement_pct", 0)
    prom_dia_act = habito.get("prom_clips_dia_activo") or 0.0
    int_med = habito.get("intervalo_mediano_h")
    trozo_cad = f"Ritmo actual: {prom_dia_act:.1f} clips/día activo"
    if int_med is not None:
        trozo_cad += f" cada ~{int_med:.1f}h"
    diagnostico = f"Con {n_clips} clips promediás {prom_txt} vistas ({eng}% interacción). {trozo_cad}."

    # Acciones concretas
    recs = [str(x).strip() for x in (ins.get("recomendaciones") or []) if str(x).strip()]
    repetir = [r for r in recs if any(k in r.lower() for k in ("rinden más", "es el mejor", "superan", "funcionan mejor", "más fuerte", "mejor horario", "rinde mejor"))]
    evitar = [r for r in recs if any(k in r.lower() for k in ("baja el promedio", "rinden menos", "por debajo", "no están rindiendo", "más floja"))]
    if not repetir:
        repetir = [
            f"Publicá {clips_yt} clip(s)/día en YT y {clips_tt} en TikTok con {intervalo}h de margen.",
            f"Priorizá la franja {franja} para medir retención con consistencia.",
        ]
    if not evitar:
        evitar = [
            "No publiques varios clips seguidos en menos de 3 horas salvo evento especial.",
        ]

    aviso = ""
    if n_clips < 15:
        aviso = (
            f"Muestra chica ({n_clips} clips): tomá esta cadencia como orientativa hasta juntar 15+ publicaciones con métricas."
        )

    return {
        "origen": "local",
        "modelo": "",
        "muestra_nivel": nivel,
        "n_clips": n_clips,
        "diagnostico": diagnostico,
        "clips_dia_yt": _clamp_int(clips_yt, 1, 6, 2),
        "clips_dia_tt": _clamp_int(clips_tt, 1, 6, 2),
        "intervalo_horas": _clamp_int(intervalo, 2, 12, 4),
        "franja_recomendada": franja,
        "dias_fuertes": dias_fuertes,
        "acciones_repetir": repetir[:3],
        "acciones_evitar": evitar[:2],
        "aviso_muestra": aviso,
    }


def _compactar_grupos(grupos: list[dict] | None, limite: int = 5) -> list[dict]:
    out: list[dict] = []
    for g in (grupos or [])[:limite]:
        if isinstance(g, dict) and g.get("grupo") is not None:
            out.append({
                "g": str(g["grupo"]),
                "n": int(g.get("n") or 0),
                "v": round(float(g.get("prom_vistas") or 0.0)),
                "e": round(float(g.get("engagement_pct") or 0.0), 1),
            })
    return out


def construir_prompt_estrategia_ia(insights: dict, config_publicador: dict | None = None) -> str:
    """Arma un prompt compacto (<3500 chars) con solo agregados para pedir un plan de cadencia al LLM."""
    ins = insights if isinstance(insights, dict) else {}
    cad = ins.get("cadencia") if isinstance(ins.get("cadencia"), dict) else {}
    cfg = config_publicador if isinstance(config_publicador, dict) else {}
    payload = {
        "n": int(ins.get("n_clips") or 0),
        "res": {
            "v_tot": (ins.get("resumen") or {}).get("vistas_total"),
            "v_prom": round(float((ins.get("resumen") or {}).get("prom_vistas") or 0.0)),
            "eng": (ins.get("resumen") or {}).get("engagement_pct"),
        },
        "cfg": {
            "yt_dia": cfg.get("max_publicaciones_dia", 2),
            "tt_dia": cfg.get("max_publicaciones_tiktok_dia", cfg.get("max_publicaciones_dia", 2)),
            "int_h": cfg.get("intervalo_horas", 4),
        },
        "hab": cad.get("habito") or {},
        "vol": _compactar_grupos(cad.get("por_volumen_dia"), 4),
        "esp": _compactar_grupos(cad.get("por_espaciado"), 4),
        "fr": _compactar_grupos(cad.get("por_franja"), 4),
        "dias": _compactar_grupos(cad.get("por_dia_semana"), 7),
        "dur": _compactar_grupos(ins.get("por_duracion"), 4),
        "gan": _compactar_grupos(ins.get("por_gancho"), 3),
        "camp": _compactar_grupos(ins.get("por_campeon"), 4),
        "plat": _compactar_grupos(ins.get("por_plataforma"), 3),
    }
    datos_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    prompt = (
        "Sos estratega de crecimiento para clips verticales (TikTok/YouTube Shorts). "
        "Respondé en español rioplatense con voseo, directo y sin humo. "
        "Usá SOLO los datos agregados de abajo; NO inventes tendencias si muestra_nivel es 'baja' o 'sin_datos' "
        "(en ese caso aclaralo en aviso_muestra y sugerí una cadencia sostenible para juntar señal).\n"
        f"DATOS={datos_json}\n"
        "Devolvé ÚNICAMENTE un objeto JSON válido con estas claves exactas:\n"
        '{"diagnostico":"1-2 frases cortas","clips_dia_yt":2,"clips_dia_tt":2,"intervalo_horas":4,'
        '"franja_recomendada":"texto corto","dias_fuertes":["Lun","Jue"],'
        '"acciones_repetir":["hasta 3 bullets concretos"],"acciones_evitar":["hasta 2 bullets concretos"],'
        '"aviso_muestra":"texto corto o vacío"}'
    )
    if len(prompt) >= 3500:
        prompt = prompt[:3490]
    return prompt


def _extraer_objeto_json(texto: str | None) -> dict | None:
    """Extrae el primer objeto JSON dict desde texto libre, tolerando wrapper de lista de ia_clientes."""
    if not texto or not isinstance(texto, str):
        return None
    try:
        import ia_clientes as _ic

        datos = _ic.extraer_json(texto)
        if isinstance(datos, dict):
            return datos
        if isinstance(datos, list) and datos and isinstance(datos[0], dict):
            return datos[0]
    except Exception:
        pass
    i = texto.find("{")
    j = texto.rfind("}")
    if i != -1 and j > i:
        try:
            obj = json.loads(texto[i:j + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def _normalizar_plan_estrategia(raw: dict, fallback: dict, modelo: str = "") -> dict[str, Any]:
    plan = dict(fallback)
    plan["origen"] = "ia"
    plan["modelo"] = str(modelo or "")
    diag = str(raw.get("diagnostico") or "").strip()
    if diag:
        plan["diagnostico"] = diag
    plan["clips_dia_yt"] = _clamp_int(raw.get("clips_dia_yt"), 1, 6, int(fallback.get("clips_dia_yt") or 2))
    plan["clips_dia_tt"] = _clamp_int(raw.get("clips_dia_tt"), 1, 6, int(fallback.get("clips_dia_tt") or 2))
    plan["intervalo_horas"] = _clamp_int(raw.get("intervalo_horas"), 2, 12, int(fallback.get("intervalo_horas") or 4))
    franja = str(raw.get("franja_recomendada") or "").strip()
    if franja:
        plan["franja_recomendada"] = franja
    plan["dias_fuertes"] = _lista_textos(raw.get("dias_fuertes"), 3, list(fallback.get("dias_fuertes") or []))
    plan["acciones_repetir"] = _lista_textos(raw.get("acciones_repetir"), 3, list(fallback.get("acciones_repetir") or []))
    plan["acciones_evitar"] = _lista_textos(raw.get("acciones_evitar"), 2, list(fallback.get("acciones_evitar") or []))
    if "aviso_muestra" in raw and isinstance(raw.get("aviso_muestra"), str):
        av = raw["aviso_muestra"].strip()
        plan["aviso_muestra"] = av if av else str(fallback.get("aviso_muestra") or "")
    return plan


def generar_plan_estrategia_ia(
    insights: dict | None = None,
    config_publicador: dict | None = None,
    *,
    videos_youtube: list[dict] | None = None,
    base_dir: Path | str | None = None,
    publicaciones_path: Path | str | None = None,
    metricas_path: Path | str | None = None,
    llm_fn=None,
) -> dict[str, Any]:
    """Genera un plan de cadencia híbrido: métricas locales + 1 llamada compacta a IA (con fallback local)."""
    if insights is None:
        insights = generar_insights_analytics(
            base_dir=base_dir,
            metricas_path=metricas_path,
            videos_youtube=videos_youtube,
            publicaciones_path=publicaciones_path,
        )
    fallback = _plan_estrategia_local(insights, config_publicador)
    if int(insights.get("n_clips") or 0) <= 0:
        return fallback

    prompt = construir_prompt_estrategia_ia(insights, config_publicador)
    ultimo_motivo = "sin_respuesta"
    ultimo_err = ""
    if llm_fn is not None:
        texto: str | None = None
        modelo = ""
        try:
            resp = llm_fn(prompt)
            if isinstance(resp, tuple) and len(resp) >= 2:
                texto, modelo = str(resp[0] or ""), str(resp[1] or "")
            elif isinstance(resp, str):
                texto, modelo = resp, "mock"
        except Exception as ex:
            ultimo_motivo = "excepcion"
            ultimo_err = str(ex)[:120]
            texto = None
        if texto:
            obj = _extraer_objeto_json(texto)
            if obj is not None:
                return _normalizar_plan_estrategia(obj, fallback, modelo=modelo)
            ultimo_motivo = "json_invalido"
    else:
        excluir: set[str] = set()
        try:
            import ia_clientes as _ic

            for _ in range(2):
                texto, modelo = _ic._llm_chat(
                    prompt,
                    temperature=0.25,
                    max_tokens=4096,
                    timeout=25.0,
                    etiqueta="estrategia_publicacion",
                    excluir=excluir,
                    thinking_budget=0,
                    preferir_flash=True,
                )
                if not texto:
                    ultimo_motivo = "sin_respuesta"
                    break
                obj = _extraer_objeto_json(texto)
                if obj is not None:
                    return _normalizar_plan_estrategia(obj, fallback, modelo=modelo)
                ultimo_motivo = "json_invalido"
                if modelo:
                    excluir.add(modelo)
        except Exception as ex:
            ultimo_motivo = "excepcion"
            ultimo_err = str(ex)[:120]

    if ultimo_motivo == "json_invalido":
        fallback["nota_ia"] = "La IA devolvió una respuesta incompleta: mostrando plan basado en tus métricas locales."
    elif ultimo_motivo == "excepcion":
        fallback["nota_ia"] = f"Error al consultar la IA ({ultimo_err}): mostrando plan basado en tus métricas locales."
    else:
        fallback["nota_ia"] = "Sin respuesta de la IA (revisá conexión o cuota): mostrando plan basado en tus métricas locales."
    return fallback


_MAP_ESPACIADO_LEGIBLE = {
    "<3h": "menos de 3 horas",
    "3-6h": "entre 3 y 6 horas",
    "6-12h": "entre 6 y 12 horas",
    "12h+ / otro día": "más de 12 horas",
}


def _fmt_vistas(valor: Any) -> str:
    try:
        return f"{int(round(float(valor))):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "0"


def resumir_cadencia_legible(insights: dict | None) -> list[tuple[str, str]]:
    """Traduce las métricas de cadencia a hasta 3 frases claras en español simple (sin 'n=')."""
    ins = insights if isinstance(insights, dict) else {}
    if not ins.get("hay_datos") and not int(ins.get("n_clips") or 0):
        return []
    cad = ins.get("cadencia") if isinstance(ins.get("cadencia"), dict) else {}
    prom_general = float((ins.get("resumen") or {}).get("prom_vistas") or 0.0)
    out: list[tuple[str, str]] = []

    def _priorizar(grupos: list[dict] | None) -> list[dict]:
        validos = [g for g in (grupos or []) if isinstance(g, dict) and g.get("grupo")]
        if not validos:
            return []
        con_muestra = [g for g in validos if int(g.get("n") or 0) >= MIN_MUESTRA]
        return con_muestra if con_muestra else validos

    # 1) Ritmo diario
    vol = _priorizar(cad.get("por_volumen_dia"))
    if vol:
        vol_ord = sorted(vol, key=lambda g: -float(g.get("prom_vistas") or 0.0))
        top = vol_ord[0]
        if len(vol_ord) >= 2:
            peor = vol_ord[-1]
            out.append((
                "Ritmo diario",
                f"Te fue mejor subiendo {top['grupo']} ({_fmt_vistas(top['prom_vistas'])} vistas prom. en {int(top['n'])} clips) "
                f"que {peor['grupo']} ({_fmt_vistas(peor['prom_vistas'])} vistas).",
            ))
        else:
            out.append((
                "Ritmo diario",
                f"Hasta ahora subiste {top['grupo']} ({_fmt_vistas(top['prom_vistas'])} vistas prom. en {int(top['n'])} clips).",
            ))

    # 2) Tiempo entre clips
    esp = _priorizar(cad.get("por_espaciado"))
    if esp:
        esp_ord = sorted(esp, key=lambda g: -float(g.get("prom_vistas") or 0.0))
        top_e = esp_ord[0]
        lbl_top = _MAP_ESPACIADO_LEGIBLE.get(str(top_e["grupo"]), str(top_e["grupo"]))
        if len(esp_ord) >= 2:
            peor_e = esp_ord[-1]
            lbl_peor = _MAP_ESPACIADO_LEGIBLE.get(str(peor_e["grupo"]), str(peor_e["grupo"]))
            out.append((
                "Tiempo entre clips",
                f"Separarlos {lbl_top} promedió {_fmt_vistas(top_e['prom_vistas'])} vistas ({int(top_e['n'])} clips) "
                f"frente a {lbl_peor} ({_fmt_vistas(peor_e['prom_vistas'])} vistas).",
            ))
        else:
            out.append((
                "Tiempo entre clips",
                f"Separarlos {lbl_top} promedió {_fmt_vistas(top_e['prom_vistas'])} vistas ({int(top_e['n'])} clips).",
            ))

    # 3) Horario y días
    fr = _priorizar(cad.get("por_franja"))
    dias = [
        g for g in (cad.get("por_dia_semana") or [])
        if isinstance(g, dict) and int(g.get("n") or 0) >= MIN_MUESTRA
        and (prom_general <= 0 or float(g.get("prom_vistas") or 0.0) >= prom_general)
    ]
    dias.sort(key=lambda g: -float(g.get("prom_vistas") or 0.0))
    partes_hd: list[str] = []
    if fr:
        top_f = max(fr, key=lambda g: float(g.get("prom_vistas") or 0.0))
        partes_hd.append(f"Tu mejor horario fue {top_f['grupo']} ({_fmt_vistas(top_f['prom_vistas'])} vistas prom.).")
    if dias:
        partes_hd.append("Días más fuertes: " + ", ".join(str(g["grupo"]) for g in dias[:3]) + ".")
    if partes_hd:
        out.append(("Horario y días", " ".join(partes_hd)))

    return out[:3]


# --------------------------------------------------------------------------- Pesos para estilo/títulos
def pesos_neutros() -> dict[str, Any]:
    return {
        "hay_datos": False, "n": 0,
        "pesos_angulo": {a: 1.0 for a in ANGULOS},
        "pesos_gancho": {t: 1.0 for t in TIPOS_GANCHO},
        "pesos_campeon": {}, "duracion_ideal_max_s": None,
    }


def obtener_pesos_analytics(
    base_dir: Path | str | None = None,
    registros: list[dict] | None = None,
    destino: Path | str | None = None,
    min_muestra: int = MIN_MUESTRA,
) -> dict[str, Any]:
    """Pesos suaves (0.7–1.4) por ángulo/gancho/campeón. Neutros (1.0) si no hay CSV importados."""
    pesos = pesos_neutros()
    try:
        regs = registros if registros is not None else cargar_registros_analytics(base_dir, destino, incluir_metricas=False)
        clips = [r for r in regs if r.get("tipo", TIPO_CLIP) == TIPO_CLIP and isinstance(r.get("vistas"), (int, float))]
        if len(clips) < min_muestra:
            return pesos
        prom = _prom_vistas(clips)
        if prom <= 0:
            return pesos

        def peso(g: dict) -> float:
            return round(min(1.4, max(0.7, g["prom_vistas"] / prom)), 3) if g["n"] >= min_muestra else 1.0

        for g in _agrupar(clips, lambda r: r.get("angulo")):
            if g["grupo"] in pesos["pesos_angulo"]:
                pesos["pesos_angulo"][g["grupo"]] = peso(g)
        for g in _agrupar(clips, lambda r: clasificar_tipo_gancho(r.get("gancho_overlay") or r.get("titulo"), r.get("angulo"))):
            if g["grupo"] in pesos["pesos_gancho"]:
                pesos["pesos_gancho"][g["grupo"]] = peso(g)
        pesos["pesos_campeon"] = {g["grupo"]: peso(g) for g in _agrupar([r for r in clips if r.get("campeon")], lambda r: r.get("campeon"))}
        durs = [g for g in _agrupar(clips, lambda r: rango_duracion(r.get("duracion_s"))) if g["n"] >= min_muestra]
        if durs:
            top = max(durs, key=lambda g: g["prom_vistas"])["grupo"]
            pesos["duracion_ideal_max_s"] = {"<=20s": 20.0, "21-29s": 29.0, "30-36s": 36.0, "37s+": None}[top]
        pesos["hay_datos"] = True
        pesos["n"] = len(clips)
    except Exception:
        return pesos_neutros()
    return pesos


__all__ = [
    "importar_csv", "parsear_csv_texto", "generar_insights_analytics", "obtener_pesos_analytics",
    "cargar_registros_analytics", "formatear_insights_texto", "clasificar_tipo_gancho", "rango_duracion",
    "parse_numero", "parse_entero", "parse_porcentaje", "parse_duracion", "parse_fecha",
    "parse_fecha_hora", "combinar_registros_con_youtube", "construir_prompt_estrategia_ia",
    "generar_plan_estrategia_ia", "resumir_cadencia_legible",
]
