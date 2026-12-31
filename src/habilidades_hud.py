"""Overlay de habilidades (Q/W/E/R) detectadas leyendo la barra del HUD del VOD con OpenCV.

La Live Client API de LoL no informa casts, asi que se leen del video: cuando el icono de una
habilidad pasa de "lista" a "en cooldown" (se oscurece/tiñe de golpe) se registra un cast.
Cada cast se muestra como un badge (icono real recortado del HUD + letra) sobre el bloque de juego.

Modulo aislado: no toca Shorts/TikTok scheduler ni config.json. Se activa con
``config["overlay_habilidades"] = true`` o la variable de entorno ``HABILIDADES_OVERLAY=1``.
"""
from __future__ import annotations

import base64
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    import cv2
    import numpy as np
except Exception:  # pragma: no cover - OpenCV es opcional en tiempo de import
    cv2 = None
    np = None

# Region de referencia de la barra (Q..R) en 1920x1080 (fallback si la auto-deteccion de escala no alcanza confianza).
REGION = (800, 988, 180, 42)  # x, y, w, h
SLOTS = {"Q": (6, 4, 36, 32), "W": (51, 4, 36, 32), "E": (95, 4, 36, 32), "R": (139, 4, 36, 32)}
# Geometria universal relativa al ancla inferior-central (960, 1080) a escala k=1.00 (HUD Scale 0% en 1920x1080).
_ANCLA_X, _ANCLA_Y = 960.0, 1080.0
_SLOTS_REL_K1 = {
    "Q": (-156.0, -92.0, 40.0, 40.0),
    "W": (-111.0, -92.0, 40.0, 40.0),
    "E": (-66.0, -92.0, 40.0, 40.0),
    "R": (-21.0, -92.0, 40.0, 40.0),
}
_HUD_BANDA_AUTO = (620, 860, 640, 220)  # x, y, w, h
_HUD_SCORE_MIN = 120.0
FPS_ANALISIS = 20
MAX_CASTS = 20
DEBOUNCE_S = 0.70
DEBOUNCE_RECAST_S = 0.22
PRE_LEAD_S = 0.05
BADGE_S = 0.85
COMBO_GAP_S = 1.15
COMBO_HOLD_MAX_S = 1.25
MAX_EN_FILA = 4
CACHE_VERSION = 7
SIDECAR_CASTS = "habilidades_casts.json"
PRE_HAB_SUFFIX = ".pre_hab.mp4"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".m4v", ".flv", ".webm", ".ts", ".avi"}
_STRUCT_DIRS = {"clips_listos", "clips_para_publicar", "clips_publicados", "app", "_descartados"}
_RE_FECHA_OBS = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\s+(\d{2})-(\d{2})-(\d{2})$")


def _reemplazar_con_reintentos(origen: Path, destino: Path, intentos: int = 8, espera_s: float = 0.25) -> None:
    """Reemplaza ``destino`` con ``origen`` tolerando locks transitorios de libmpv en Windows."""
    ultimo: Exception | None = None
    for i in range(max(1, int(intentos))):
        try:
            os.replace(origen, destino)
            return
        except PermissionError as ex:
            ultimo = ex
            if i < intentos - 1:
                gc.collect()
                time.sleep(espera_s)
    if ultimo is not None:
        raise ultimo


def resolver_vod_origen_clip(
    clip_dir: Path | str,
    meta: dict | None = None,
    base_dir: Path | str | None = None,
) -> Path | None:
    """Intenta localizar el VOD original correspondiente a un clip en ``metadata.json``, ``VODs/`` o ``Procesados/``."""
    carpeta = Path(clip_dir)
    if meta is None:
        meta = {}
        jp = carpeta / "metadata.json"
        if jp.is_file():
            try:
                cargado = json.loads(jp.read_text(encoding="utf-8"))
                if isinstance(cargado, dict):
                    meta = cargado
            except Exception:
                meta = {}

    if isinstance(meta, dict):
        for clave in ("vod_origen", "video_origen", "vod_path"):
            raw = str(meta.get(clave) or "").strip()
            if raw:
                cand = Path(raw)
                if cand.is_file():
                    return cand

    base: Path | None = Path(base_dir) if base_dir is not None else None
    if base is None:
        for par in carpeta.parents:
            if par.name.lower() in ("clips_listos", "clips_para_publicar", "clips_publicados"):
                base = par.parent
                break
    if base is None:
        try:
            import config_utils
            base = Path(config_utils.BASE_DIR)
        except Exception:
            return None

    candidatos: list[str] = []
    for par in list(carpeta.parents)[:3]:
        nombre = par.name.strip()
        low = nombre.lower()
        if not nombre or low in _STRUCT_DIRS or low.startswith("partida_") or low.startswith("game "):
            continue
        if low not in candidatos:
            candidatos.append(low)
        m_obs = _RE_FECHA_OBS.match(nombre)
        if m_obs:
            _anio, mes, dia, hora, _min, _seg = m_obs.groups()
            ses = f"vod_{dia}-{mes}_{hora}hs"
            if ses not in candidatos:
                candidatos.append(ses)

    if not candidatos:
        return None
    cand_set = set(candidatos)

    for sub_raiz in (base / "VODs", base / "Procesados"):
        if not sub_raiz.is_dir():
            continue
        # Archivos directos
        try:
            for item in sub_raiz.iterdir():
                if item.is_file() and item.suffix.lower() in VIDEO_EXTS and item.stem.lower() in cand_set:
                    return item
        except OSError:
            pass
        # 1 nivel de subcarpeta
        try:
            for d in sub_raiz.iterdir():
                if not d.is_dir():
                    continue
                try:
                    videos_d = [
                        f for f in d.iterdir()
                        if f.is_file() and f.suffix.lower() in VIDEO_EXTS
                    ]
                except OSError:
                    continue
                for f in videos_d:
                    if f.stem.lower() in cand_set:
                        return f
                d_low = d.name.lower()
                if len(videos_d) == 1 and (d_low in cand_set or (d_low.startswith("vod_") and d_low in cand_set)):
                    return videos_d[0]
        except OSError:
            pass
    return None


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def activo(config: dict | None = None) -> bool:
    if os.environ.get("HABILIDADES_OVERLAY", "") == "1":
        return True
    return bool((config or {}).get("overlay_habilidades", False))


def _leer_frames(
    video: Path,
    inicio: float,
    dur: float,
    ffmpeg_bin: str,
    region: tuple[int, int, int, int] = REGION,
):
    x, y, w, h = region
    vf = f"scale=1920:1080:flags=bilinear,fps={FPS_ANALISIS},crop={w}:{h}:{x}:{y}"
    cmd = [ffmpeg_bin, "-v", "error", "-ss", f"{max(0.0, inicio):.3f}", "-t", f"{dur:.3f}", "-i", str(video),
           "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=180, creationflags=_flags())
    if r.returncode != 0 or not r.stdout:
        return np.empty((0, h, w, 3), dtype=np.uint8)
    buf = np.frombuffer(r.stdout, dtype=np.uint8)
    n = buf.size // (w * h * 3)
    return buf[: n * w * h * 3].reshape(n, h, w, 3)


def _serie_lista(hsv, slot) -> "np.ndarray":
    """Fraccion del borde del icono con color dorado: habilidad lista (el borde dorado desaparece en cooldown)."""
    sx, sy, sw, sh = slot
    banda = np.zeros(hsv.shape[1:3], dtype=bool)
    banda[sy:sy + sh - 4, sx:sx + 3] = True
    banda[sy:sy + sh - 4, sx + sw - 3:sx + sw] = True
    banda[sy:sy + 3, sx:sx + sw] = True
    z = hsv[:, banda]
    oro = (z[..., 0] >= 10) & (z[..., 0] <= 32) & (z[..., 1] >= 80) & (z[..., 2] >= 110)
    return oro.mean(axis=1)


def _tinte_rojo(hsv_frame, slot) -> float:
    sx, sy, sw, sh = slot
    z = hsv_frame[sy + 4:sy + sh - 4, sx + 4:sx + sw - 4].reshape(-1, 3)
    return float((((z[:, 0] < 8) | (z[:, 0] > 172)) & (z[:, 1] > 100) & (z[:, 2] > 80)).mean())


def _icono_a_b64(icono) -> str:
    if cv2 is None or icono is None:
        return ""
    try:
        ok, buf = cv2.imencode(".png", icono)
        if not ok:
            return ""
        return base64.b64encode(buf.tobytes()).decode("ascii")
    except Exception:
        return ""


def _b64_a_icono(b64: str):
    if cv2 is None or np is None or not b64:
        return None
    try:
        raw = base64.b64decode(b64.encode("ascii"))
        arr = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def serializar_casts(casts: list[dict]) -> list[dict]:
    out: list[dict] = []
    for c in casts or []:
        if not isinstance(c, dict):
            continue
        try:
            t_val = round(float(c["t"]), 2)
        except (KeyError, TypeError, ValueError):
            continue
        tecla = str(c.get("tecla") or "").strip().upper()
        if not tecla:
            continue
        b64 = c.get("icono_b64") or _icono_a_b64(c.get("icono"))
        if not b64:
            continue
        item = {"t": t_val, "tecla": tecla, "icono_b64": str(b64)}
        tipo = str(c.get("tipo") or "").strip().lower()
        if tipo in ("cast", "recast"):
            item["tipo"] = tipo
        out.append(item)
    return out


def deserializar_casts(items: list[dict]) -> list[dict]:
    if cv2 is None or np is None:
        return []
    out: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        try:
            t_val = round(float(item["t"]), 2)
        except (KeyError, TypeError, ValueError):
            continue
        tecla = str(item.get("tecla") or "").strip().upper()
        if not tecla:
            continue
        icono = _b64_a_icono(str(item.get("icono_b64") or ""))
        if icono is None:
            continue
        obj = {"t": t_val, "tecla": tecla, "icono": icono}
        tipo = str(item.get("tipo") or "").strip().lower()
        if tipo in ("cast", "recast"):
            obj["tipo"] = tipo
        out.append(obj)
    out.sort(key=lambda c: c["t"])
    return out


def guardar_casts_clip(clip_dir: Path | str, casts: list[dict]) -> Path | None:
    """Guarda los casts detectados en ``<clip_dir>/habilidades_casts.json`` para ediciones ``_vN``."""
    carpeta = Path(clip_dir)
    dest = carpeta / SIDECAR_CASTS
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")
    payload = {"version": 1, "casts": serializar_casts(casts)}
    try:
        carpeta.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, dest)
        return dest
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def cargar_casts_clip(clip_dir: Path | str) -> list[dict]:
    """Lee ``<clip_dir>/habilidades_casts.json`` y devuelve los casts deserializados."""
    if cv2 is None or np is None:
        return []
    ruta = Path(clip_dir) / SIDECAR_CASTS
    if not ruta.is_file():
        return []
    try:
        data = json.loads(ruta.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("casts"), list):
            return deserializar_casts(data["casts"])
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return []


def construir_region_y_slots_por_escala(
    k: float,
    margen: int = 4,
) -> tuple[tuple[int, int, int, int], dict[str, tuple[int, int, int, int]]]:
    """Devuelve ``(region, slots)`` en 1920x1080 para un factor de escala de HUD ``k`` (0.85..1.75)."""
    kf = float(k)
    abs_slots: dict[str, tuple[int, int, int, int]] = {}
    for tecla, (dx, dy, sw, sh) in _SLOTS_REL_K1.items():
        sx = int(round(_ANCLA_X + dx * kf))
        sy = int(round(_ANCLA_Y + dy * kf))
        w = max(12, int(round(sw * kf)))
        h = max(12, int(round(sh * kf)))
        abs_slots[tecla] = (sx, sy, w, h)
    rx0 = max(0, min(v[0] for v in abs_slots.values()) - int(margen))
    ry0 = max(0, min(v[1] for v in abs_slots.values()) - int(margen))
    rx1 = min(1920, max(v[0] + v[2] for v in abs_slots.values()) + int(margen))
    ry1 = min(1080, max(v[1] + v[3] for v in abs_slots.values()) + int(margen))
    region = (rx0, ry0, max(16, rx1 - rx0), max(16, ry1 - ry0))
    slots = {t: (sx - rx0, sy - ry0, w, h) for t, (sx, sy, w, h) in abs_slots.items()}
    return region, slots


def detectar_escala_hud_en_frame(
    frame_bgr,
    *,
    origen_xy: tuple[int, int] = (0, 0),
) -> tuple[float, float]:
    """Encuentra el mejor factor de escala ``k`` (HUD 0%..100%) buscando los 4 slots Q..R + barra de vida."""
    if cv2 is None or np is None or frame_bgr is None or frame_bgr.size == 0:
        return 0.0, 1.0
    ox, oy = int(origen_xy[0]), int(origen_xy[1])
    h_img, w_img = frame_bgr.shape[:2]
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    sobx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
    soby = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
    # Verde normal o amarillo (modo daltónico de LoL)
    hp_color = ((hsv[..., 0] >= 18) & (hsv[..., 0] <= 88) & (hsv[..., 1] >= 65) & (hsv[..., 2] >= 55)).astype(np.float32)

    best_score = -1e9
    best_k = 1.0
    for k in np.linspace(0.85, 1.75, 91):
        kf = float(k)
        y0 = int(round(_ANCLA_Y - 92.0 * kf)) - oy
        y1 = int(round(_ANCLA_Y - 52.0 * kf)) - oy
        yhp0 = int(round(_ANCLA_Y - 36.0 * kf)) - oy
        yhp1 = int(round(_ANCLA_Y - 26.0 * kf)) - oy
        xq = int(round(_ANCLA_X - 156.0 * kf)) - ox
        xr2 = int(round(_ANCLA_X + 19.0 * kf)) - ox
        xhp0 = int(round(_ANCLA_X - 189.0 * kf)) - ox
        xhp1 = int(round(_ANCLA_X + 95.0 * kf)) - ox
        if y0 < 2 or yhp1 >= h_img - 1 or xhp0 < 0 or xhp1 >= w_img or xq < 1 or xr2 >= w_img - 1:
            continue
        if y1 <= y0 + 8 or yhp1 <= yhp0 + 2:
            continue

        h_edge = float(
            soby[max(0, y0 - 1):min(h_img, y0 + 2), xq:xr2].mean()
            + soby[max(0, y1 - 1):min(h_img, y1 + 2), xq:xr2].mean()
        )
        xs_v = [int(round(_ANCLA_X + d * kf)) - ox for d in (-156, -116, -111, -71, -66, -26, -21, 19)]
        v_edge = float(np.mean([sobx[y0:y1, max(0, x - 1):min(w_img, x + 2)].mean() for x in xs_v]))

        gaps = [
            float(gray[y0 + 2:y1 - 2, max(0, int(round(_ANCLA_X + a * kf)) - ox):min(w_img, int(round(_ANCLA_X + b * kf)) - ox)].mean())
            for a, b in ((-116, -111), (-71, -66), (-26, -21))
            if int(round(_ANCLA_X + b * kf)) > int(round(_ANCLA_X + a * kf))
        ]
        slots_v = [
            float(gray[y0 + 3:y1 - 3, max(0, int(round(_ANCLA_X + a * kf)) - ox):min(w_img, int(round(_ANCLA_X + b * kf)) - ox)].mean())
            for a, b in ((-156, -116), (-111, -71), (-66, -26), (-21, 19))
        ]
        gap_bonus = max(0.0, float(np.mean(slots_v) - np.mean(gaps))) if gaps else 0.0

        hp_g = float(hp_color[yhp0:yhp1, xhp0:xhp1].mean())
        ab_g = float(hp_color[y0:y1, xq:xr2].mean())
        hp_edge = float(soby[max(0, yhp0 - 1):min(h_img, yhp0 + 2), xhp0:xhp1].mean())
        sc = h_edge + 1.2 * v_edge + 1.0 * gap_bonus + 0.8 * hp_edge + (hp_g - ab_g) * 220.0
        if sc > best_score:
            best_score = sc
            best_k = round(kf, 3)
    return (0.0 if best_score < -1e8 else best_score), best_k


def detectar_region_hud(
    video: Path,
    inicio: float,
    fin: float,
    ffmpeg_bin: str = "ffmpeg",
) -> tuple[tuple[int, int, int, int], dict[str, tuple[int, int, int, int]]] | None:
    """Detecta automáticamente la escala del HUD (0%..100%) tomando la mediana temporal de 5 frames."""
    if cv2 is None or np is None:
        return None
    vp = Path(video)
    if not vp.is_file() or fin <= inicio:
        return None
    bx, by, bw, bh = _HUD_BANDA_AUTO
    dur = max(0.5, float(fin) - float(inicio))
    fracs = (0.12, 0.30, 0.50, 0.70, 0.88)
    frames: list[np.ndarray] = []
    vf = f"scale=1920:1080:flags=bilinear,crop={bw}:{bh}:{bx}:{by}"
    for fr in fracs:
        t_s = max(0.0, float(inicio) + dur * fr)
        cmd = [
            ffmpeg_bin, "-v", "error", "-ss", f"{t_s:.3f}", "-i", str(vp),
            "-frames:v", "1", "-an", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=_flags())
            if r.returncode == 0 and len(r.stdout) >= bw * bh * 3:
                arr = np.frombuffer(r.stdout[: bw * bh * 3], dtype=np.uint8).reshape(bh, bw, 3)
                frames.append(arr)
        except Exception:
            continue
    if len(frames) < 2:
        return None
    mediana = np.median(np.stack(frames, axis=0), axis=0).astype(np.uint8)
    score, k = detectar_escala_hud_en_frame(mediana, origen_xy=(bx, by))
    if score < _HUD_SCORE_MIN:
        return None
    return construir_region_y_slots_por_escala(k)


def _escalar_slots_a_region(region: tuple[int, int, int, int]) -> dict[str, tuple[int, int, int, int]]:
    _rx, _ry, rw, rh = region
    if (rw, rh) == (REGION[2], REGION[3]):
        return dict(SLOTS)
    sx_f = rw / float(REGION[2])
    sy_f = rh / float(REGION[3])
    return {
        t: (int(round(sx * sx_f)), int(round(sy * sy_f)), max(8, int(round(sw * sx_f))), max(8, int(round(sh * sy_f))))
        for t, (sx, sy, sw, sh) in SLOTS.items()
    }


def _parche_normalizado(bgr_crop, hsv_crop) -> "np.ndarray | None":
    """Devuelve un parche 16x16 normalizado en brillo/contraste ignorando texto blanco."""
    if bgr_crop.size == 0 or hsv_crop.size == 0:
        return None
    white_txt = (hsv_crop[..., 1] < 45) & (hsv_crop[..., 2] > 185)
    gray = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2GRAY).astype(np.float32)
    valid = ~white_txt
    if valid.sum() >= 12:
        gray = gray.copy()
        gray[white_txt] = float(gray[valid].mean())
    patch = cv2.resize(gray, (16, 16), interpolation=cv2.INTER_AREA)
    mean_p = float(patch.mean())
    return patch - mean_p


def _correlacion_parches(a, b) -> float:
    af = a.ravel().astype(np.float32)
    bf = b.ravel().astype(np.float32)
    na = float(np.linalg.norm(af))
    nb = float(np.linalg.norm(bf))
    if na < 1e-4 or nb < 1e-4:
        return 1.0
    return float(np.dot(af, bf) / (na * nb))


def _recortar_icono_slot(frame, sx0: int, sy0: int, sx1: int, sy1: int):
    """Recorta el ícono del slot con un inset limpio de 2 px cuando hay tamaño suficiente."""
    w_s, h_s = sx1 - sx0, sy1 - sy0
    if w_s >= 16 and h_s >= 16:
        return frame[sy0 + 2:sy1 - 2, sx0 + 2:sx1 - 2].copy()
    return frame[sy0:sy1, sx0:sx1].copy()


def _elegir_icono_limpio(
    frames,
    idx: int,
    slot_bounds: tuple[int, int, int, int],
    v_clean,
    b_cd,
    wht_frac,
    icono_ref,
    *,
    s_clean=None,
    s_ref: float = 0.0,
    permitir_ref: bool = True,
):
    """Elige un recorte limpio previo a ``idx`` evitando flashes blancos, desaturación y CD azul."""
    sx0, sy0, sx1, sy1 = slot_bounds
    n_fr = len(frames)
    s_min = max(55.0, float(s_ref) * 0.65)
    for offset in (1, 2, 3, 4):
        k = idx - offset
        if 0 <= k < n_fr:
            s_ok = True if s_clean is None else (float(s_clean[k]) >= s_min)
            if wht_frac[k] < 0.18 and b_cd[k] < 0.55 and v_clean[k] >= 95.0 and s_ok:
                return _recortar_icono_slot(frames[k], sx0, sy0, sx1, sy1)
    if permitir_ref and icono_ref is not None:
        return icono_ref.copy()
    return _recortar_icono_slot(frames[max(0, min(n_fr - 1, idx - 2))], sx0, sy0, sx1, sy1)


def detectar_casts(
    video: Path,
    inicio: float,
    fin: float,
    ffmpeg_bin: str = "ffmpeg",
    *,
    usar_cache: bool = True,
    region: tuple[int, int, int, int] | None = None,
) -> list[dict]:
    """Devuelve ``[{'t': seg_relativo_al_clip, 'tecla': 'Q', 'icono': ndarray BGR, 'tipo': 'cast'|'recast'}, ...]``.

    - Auto-detecta la escala del HUD (0%..100%) cuando ``region`` es ``None``.
    - Excluye el texto blanco del contador de cooldown/costo para evitar disparos tardios en medio del CD.
    - Usa baseline relativo por slot (funciona bien con campeones de iconos azules como Sylas).
    - Detecta recasts (ej. Sylas E1 -> E2, Lee Sin Q1 -> Q2), bloqueos oscuros/resets (ej. Locke E)
      y multi-casts rapidos/buffereados con barra dorada superior (ej. Locke Q1/Q2/Q3).
    """
    if cv2 is None or np is None or fin <= inicio:
        return []
    if region is None:
        auto = detectar_region_hud(Path(video), inicio, fin, ffmpeg_bin)
        if auto is not None:
            reg, slots_eff = auto
        else:
            reg, slots_eff = REGION, dict(SLOTS)
    else:
        reg = tuple(int(v) for v in region)
        slots_eff = _escalar_slots_a_region(reg)

    try:
        import cache_analisis as _cache_analisis
    except Exception:
        _cache_analisis = None

    clave = None
    if usar_cache and _cache_analisis is not None:
        clave = _cache_analisis.clave_analisis(
            "habilidades_hud",
            video,
            inicio,
            fin,
            extra={"region": list(reg), "fps": FPS_ANALISIS},
            version=CACHE_VERSION,
        )
        hit = _cache_analisis.cargar_cache_analisis(clave)
        if isinstance(hit, dict) and isinstance(hit.get("casts"), list):
            return deserializar_casts(hit["casts"])

    frames = _leer_frames(Path(video), inicio, fin - inicio, ffmpeg_bin, region=reg)
    if len(frames) < 12:
        if usar_cache and _cache_analisis is not None and clave is not None:
            _cache_analisis.guardar_cache_analisis(clave, {"casts": []})
        return []
    hsv = np.array([cv2.cvtColor(f, cv2.COLOR_BGR2HSV) for f in frames])
    n_fr = len(frames)
    fh, fw = frames.shape[1:3]
    casts: list[dict] = []

    # 1ª pasada: pre-cálculo de métricas por slot para poder detectar bloqueos globales (CC/muerte).
    datos_slots: dict[str, dict] = {}
    for tecla, (sx, sy, sw, sh) in slots_eff.items():
        sx0, sy0 = max(0, sx), max(0, sy)
        sx1, sy1 = min(fw, sx + sw), min(fh, sy + sh)
        w_s, h_s = sx1 - sx0, sy1 - sy0
        if w_s < 8 or h_s < 8:
            continue
        px, py = max(2, w_s // 8), max(2, h_s // 8)
        ix0, ix1 = sx0 + px, sx1 - px
        iy0, iy1 = sy0 + py, sy1 - py
        if ix1 - ix0 < 6 or iy1 - iy0 < 6:
            ix0, ix1, iy0, iy1 = sx0, sx1, sy0, sy1

        # Anillo perimetral exterior del slot para detectar borde dorado de recast (ej. Sylas E1 -> E2)
        ring_mask = np.zeros((h_s, w_s), dtype=bool)
        bw = max(2, min(4, w_s // 9))
        ring_mask[:bw, :] = True
        ring_mask[-bw:, :] = True
        ring_mask[:, :bw] = True
        ring_mask[:, -bw:] = True
        ring_h = hsv[:, sy0:sy1, sx0:sx1][:, ring_mask]
        gold_w = (
            (ring_h[..., 0] >= 12)
            & (ring_h[..., 0] <= 40)
            & (ring_h[..., 1] >= 45)
            & (ring_h[..., 2] >= 160)
        ).mean(axis=1)
        ring_v = ring_h[..., 2].mean(axis=1)

        # Franja superior de 5 px arriba del slot (barra dorada de duración multi-cast/recast)
        top_y0 = max(0, sy0 - 5)
        top_y1 = min(fh, sy0 + 1)
        if top_y1 > top_y0:
            top_h = hsv[:, top_y0:top_y1, sx0:sx1]
            top_gold = (
                (top_h[..., 0] >= 12)
                & (top_h[..., 0] <= 38)
                & (top_h[..., 1] >= 80)
                & (top_h[..., 2] >= 120)
            ).mean(axis=(1, 2))
        else:
            top_gold = np.zeros(n_fr, dtype=np.float32)

        z_hsv = hsv[:, iy0:iy1, ix0:ix1]
        z_bgr = frames[:, iy0:iy1, ix0:ix1]
        b_cd = np.empty(n_fr, dtype=np.float32)
        v_clean = np.empty(n_fr, dtype=np.float32)
        s_clean = np.empty(n_fr, dtype=np.float32)
        cyan_oom = np.empty(n_fr, dtype=np.float32)
        wht_frac = np.empty(n_fr, dtype=np.float32)
        red_x = np.empty(n_fr, dtype=np.float32)
        patches = np.empty((n_fr, 16, 16), dtype=np.float32)

        for i in range(n_fr):
            fr_h = z_hsv[i]
            white_txt = (fr_h[..., 1] < 45) & (fr_h[..., 2] > 185)
            wht_frac[i] = float(white_txt.mean())
            valid = ~white_txt
            pix_h = fr_h[valid] if int(valid.sum()) >= 10 else fr_h.reshape(-1, 3)
            # Azul sólido característico del overlay de cooldown de LoL (excluye gota celeste sin maná y gris muerto)
            b_cd[i] = float(
                (
                    (pix_h[:, 0] >= 96)
                    & (pix_h[:, 0] <= 128)
                    & (pix_h[:, 1] >= 75)
                    & (pix_h[:, 2] >= 35)
                    & (pix_h[:, 2] <= 168)
                ).mean()
            )
            v_clean[i] = float(pix_h[:, 2].mean())
            s_clean[i] = float(pix_h[:, 1].mean())
            cyan_oom[i] = float(
                ((pix_h[:, 0] >= 82) & (pix_h[:, 0] <= 97) & (pix_h[:, 1] >= 90) & (pix_h[:, 2] >= 145)).mean()
            )
            red_x[i] = float(
                (((pix_h[:, 0] < 8) | (pix_h[:, 0] > 172)) & (pix_h[:, 1] > 100) & (pix_h[:, 2] > 70)).mean()
            )
            p_norm = _parche_normalizado(z_bgr[i], fr_h)
            patches[i] = p_norm if p_norm is not None else 0.0

        datos_slots[tecla] = {
            "bounds": (sx0, sy0, sx1, sy1),
            "gold_w": gold_w,
            "ring_v": ring_v,
            "top_gold": top_gold,
            "b_cd": b_cd,
            "v_clean": v_clean,
            "s_clean": s_clean,
            "cyan_oom": cyan_oom,
            "wht_frac": wht_frac,
            "red_x": red_x,
            "patches": patches,
        }

    # Conteo por frame de slots bloqueados globalmente (CC / muerte / intargeteabilidad)
    global_lock = np.zeros(n_fr, dtype=np.int32)
    for i in range(n_fr):
        i_end = min(n_fr, i + 3)
        i_pre = max(0, i - 2)
        cnt = 0
        for d_s in datos_slots.values():
            r_max = float(d_s["red_x"][i:i_end].max())
            v_cur = float(d_s["v_clean"][i])
            v_prev = float(d_s["v_clean"][i_pre])
            if r_max >= 0.12 or (v_cur < 85.0 and v_prev >= 105.0):
                cnt += 1
        global_lock[i] = cnt

    # 2ª pasada: máquina de estados por slot
    for tecla, d_s in datos_slots.items():
        sx0, sy0, sx1, sy1 = d_s["bounds"]
        gold_w = d_s["gold_w"]
        ring_v = d_s["ring_v"]
        top_gold = d_s["top_gold"]
        b_cd = d_s["b_cd"]
        v_clean = d_s["v_clean"]
        s_clean = d_s["s_clean"]
        cyan_oom = d_s["cyan_oom"]
        wht_frac = d_s["wht_frac"]
        red_x = d_s["red_x"]
        patches = d_s["patches"]

        estado = "lista"
        clean_ref = None
        s_ref = 0.0
        peak_gold_active = 0.0
        gold_depleted_frames = 0
        ultimo_t = -999.0
        ultimo_tipo = "cast"
        recast_orig = None
        skip_recast_until = -1

        # Inicializar clean_ref e identificar si el clip ya arranca con una fase dorada activa
        for k_ini in range(min(3, n_fr)):
            if clean_ref is None and v_clean[k_ini] >= 95.0 and b_cd[k_ini] <= 0.50 and wht_frac[k_ini] < 0.18 and red_x[k_ini] < 0.10:
                clean_ref = _recortar_icono_slot(frames[k_ini], sx0, sy0, sx1, sy1)
                s_ref = float(s_clean[k_ini])
            if estado == "lista" and (gold_w[k_ini] >= 0.18 or top_gold[k_ini] >= 0.07):
                estado = "activa_dorada"
                peak_gold_active = max(float(gold_w[k_ini]), float(top_gold[k_ini]))

        for i in range(2, n_fr - 3):
            t = i / FPS_ANALISIS
            pre_cd_max = float(b_cd[max(0, i - 3):i].max())
            pre_cd_mean = float(b_cd[i - 2:i].mean())
            pre_v = float(v_clean[i - 2:i].mean())
            pre_rv = float(ring_v[i - 2:i].mean())

            # Actualizar seguimiento de fase dorada activa
            if estado == "activa_dorada":
                peak_gold_active = max(peak_gold_active, float(gold_w[i]), float(top_gold[i]))
                if gold_w[i] <= 0.08 and top_gold[i] <= 0.02:
                    gold_depleted_frames += 1
                else:
                    gold_depleted_frames = 0

            # Recuperación a "lista" desde "activa_oscura" o "cd" (habilita resets de kill)
            if estado in ("activa_oscura", "cd") and b_cd[i] <= 0.45 and v_clean[i] >= 100.0 and red_x[i] < 0.10:
                estado = "lista"
                peak_gold_active = 0.0
                gold_depleted_frames = 0

            # Actualizar ícono de referencia limpio en estado estable "lista"
            if (
                estado == "lista"
                and v_clean[i] >= 95.0
                and b_cd[i] <= 0.50
                and wht_frac[i] < 0.18
                and red_x[i] < 0.10
                and i >= skip_recast_until
            ):
                clean_ref = _recortar_icono_slot(frames[i], sx0, sy0, sx1, sy1)
                s_ref = float(s_clean[i])

            post_cd_min = float(b_cd[i:i + 3].min())
            post_cd_mean = float(b_cd[i:i + 3].mean())
            post_v = float(v_clean[i:i + 3].mean())
            post_gw_mean = float(gold_w[i:i + 3].mean())

            # 1) Recast A / habilidad activa: borde dorado brillante en el perímetro
            #    (directo como Sylas E1 / Akali W, con micro-CD interno como Locke W1,
            #     o tras vuelo como Akali E1 / Lee Sin Q1)
            if i >= 3 and i >= skip_recast_until:
                pre_gw_max = float(gold_w[i - 3:i].max())
                post_gw_min = float(gold_w[i:i + 3].min())
                post_rv = float(ring_v[i:i + 3].mean())
                borde_dorado_clasico = (
                    pre_gw_max <= 0.25
                    and post_gw_min >= 0.34
                    and post_rv >= 112.0
                    and (post_rv - pre_rv) >= 16.0
                )
                borde_dorado_con_microcd = (
                    pre_gw_max <= 0.15
                    and post_gw_min >= 0.28
                    and post_rv >= 120.0
                    and (post_rv - pre_rv) >= 6.0
                    and post_cd_min >= 0.65
                    and (post_cd_mean - pre_cd_mean) >= 0.35
                )
                if borde_dorado_clasico or borde_dorado_con_microcd:
                    cast_i = None
                    if pre_cd_max <= 0.48 and pre_v >= 90.0:
                        cast_i = i
                    elif borde_dorado_clasico and pre_cd_max <= 0.20 and pre_v < 70.0:
                        # Proyectil en vuelo: retroceder al último instante en que el ícono estaba listo
                        for j in range(i - 1, max(1, i - 14), -1):
                            if b_cd[j - 1] <= 0.48 and v_clean[j - 1] >= 88.0 and gold_w[j - 1] <= 0.25:
                                cast_i = j
                                break
                    if cast_i is not None:
                        t_c = cast_i / FPS_ANALISIS
                        if t_c - ultimo_t >= DEBOUNCE_RECAST_S:
                            icono = _elegir_icono_limpio(
                                frames, cast_i, (sx0, sy0, sx1, sy1),
                                v_clean, b_cd, wht_frac, clean_ref,
                                s_clean=s_clean, s_ref=s_ref,
                            )
                            casts.append({"t": round(t_c, 2), "tecla": tecla, "icono": icono, "tipo": "recast"})
                            ultimo_t = t_c
                            ultimo_tipo = "recast"
                            estado = "activa_dorada"
                            peak_gold_active = float(gold_w[i:i + 3].max())
                            gold_depleted_frames = 0
                            recast_orig = patches[max(0, cast_i - 3):cast_i].mean(axis=0)
                            skip_recast_until = i + 5
                            continue

            # 2) Cast con bloqueo oscuro / estado activo (Locke E, dashes/channels con o sin reset)
            if (
                estado != "activa_oscura"
                and i >= skip_recast_until
                and int(global_lock[i]) < 3
                and float(red_x[i:i + 3].max()) < 0.12
                and float(red_x[max(0, i - 2):i].max()) < 0.10
                and pre_cd_max <= 0.52
                and pre_v >= 95.0
                and pre_rv >= 78.0
                and float(v_clean[i:i + 3].max()) <= 75.0
                and (pre_v - post_v) >= 45.0
                and (pre_rv - float(ring_v[i:i + 3].mean())) >= 28.0
                and post_cd_min < 0.65
                and post_gw_mean < 0.25
            ):
                cast_i = i
                if i >= 2 and float(s_clean[i - 1] - s_clean[i - 2]) >= 35.0:
                    cast_i = i - 1
                t_c = cast_i / FPS_ANALISIS
                deb_lock = DEBOUNCE_RECAST_S if (estado == "lista" or ultimo_tipo == "recast") else 0.30
                if t_c - ultimo_t >= deb_lock:
                    icono = _elegir_icono_limpio(
                        frames, cast_i, (sx0, sy0, sx1, sy1),
                        v_clean, b_cd, wht_frac, clean_ref,
                        s_clean=s_clean, s_ref=s_ref,
                    )
                    casts.append({"t": round(t_c, 2), "tecla": tecla, "icono": icono, "tipo": "cast"})
                    ultimo_t = t_c
                    ultimo_tipo = "cast"
                    estado = "activa_oscura"
                    peak_gold_active = 0.0
                    gold_depleted_frames = 0
                    recast_orig = None
                    skip_recast_until = i + 4
                    continue

            # 3a) Cast normal: lista/activa_dorada -> cooldown azul sólido de LoL
            if (
                pre_cd_max <= 0.48
                and pre_v >= 90.0
                and post_cd_min >= 0.65
                and (post_cd_mean - pre_cd_mean) >= 0.35
                and post_gw_mean < 0.25
                and (pre_v - post_v >= 12.0 or pre_rv >= 82.0)
            ):
                if estado == "activa_oscura":
                    # Ya fue registrado al entrar en bloqueo oscuro
                    estado = "cd"
                    peak_gold_active = 0.0
                    gold_depleted_frames = 0
                    continue
                if estado == "activa_dorada" and peak_gold_active >= 0.18 and gold_depleted_frames >= 3:
                    # El borde dorado se agotó por timeout antes de entrar en CD: no es un cast nuevo
                    estado = "cd"
                    peak_gold_active = 0.0
                    gold_depleted_frames = 0
                    continue
                top_gold_win_max = float(top_gold[max(0, i - 2):min(n_fr, i + 3)].max())
                es_multicast = top_gold_win_max >= 0.05
                deb_req = DEBOUNCE_RECAST_S if (es_multicast or ultimo_tipo == "recast" or estado == "activa_dorada") else DEBOUNCE_S
                if t - ultimo_t >= deb_req:
                    icono = _elegir_icono_limpio(
                        frames, i, (sx0, sy0, sx1, sy1),
                        v_clean, b_cd, wht_frac, clean_ref,
                        s_clean=s_clean, s_ref=s_ref,
                    )
                    tipo_ev = "recast" if float(top_gold[i:min(n_fr, i + 3)].mean()) >= 0.05 else "cast"
                    casts.append({"t": round(t, 2), "tecla": tecla, "icono": icono, "tipo": tipo_ev})
                    ultimo_t = t
                    ultimo_tipo = tipo_ev
                    estado = "cd"
                    peak_gold_active = 0.0
                    gold_depleted_frames = 0
                    recast_orig = None
                    skip_recast_until = i + 3
                    continue

            # 3b) Cast buffereado / reinicio del barrido radial en multi-cast (con top_gold activo)
            top_gold_buf = float(top_gold[max(0, i - 2):min(n_fr, i + 2)].max())
            if (
                top_gold_buf >= 0.05
                and estado in ("cd", "lista")
                and post_gw_mean < 0.25
                and (float(b_cd[i - 1]) <= 0.42 or float(wht_frac[i - 1]) >= 0.25)
                and post_cd_min >= 0.68
                and (post_cd_mean - float(b_cd[max(0, i - 2):i].min())) >= 0.35
                and t - ultimo_t >= DEBOUNCE_RECAST_S
            ):
                icono = _elegir_icono_limpio(
                    frames, i, (sx0, sy0, sx1, sy1),
                    v_clean, b_cd, wht_frac, clean_ref,
                    s_clean=s_clean, s_ref=s_ref,
                )
                casts.append({"t": round(t, 2), "tecla": tecla, "icono": icono, "tipo": "recast"})
                ultimo_t = t
                ultimo_tipo = "recast"
                estado = "cd"
                recast_orig = None
                skip_recast_until = i + 3
                continue

            # 4) Recast B: robo de ulti / cambio estructural de dibujo sin borde dorado completo (ej. Sylas R1 -> ulti robada)
            if i >= 3 and i + 5 <= n_fr and i >= skip_recast_until:
                if (
                    pre_cd_max <= 0.45
                    and pre_v >= 95.0
                    and float(b_cd[i + 2:i + 5].max()) <= 0.35
                    and float(v_clean[i + 2:i + 5].mean()) >= 100.0
                    and float(cyan_oom[i + 2:i + 5].max()) < 0.50
                    and float(s_clean[i + 2:i + 5].mean()) >= 50.0
                    and float(s_clean[i - 3:i].mean()) >= 50.0
                ):
                    p_prev = patches[i - 3:i].mean(axis=0)
                    p_post = patches[i + 2:i + 5].mean(axis=0)
                    pre_stab = float(np.abs(patches[i - 3:i] - p_prev).mean())
                    post_stab = float(np.abs(patches[i + 2:i + 5] - p_post).mean())
                    cdiff = float(np.abs(p_post - p_prev).mean())
                    corr = _correlacion_parches(p_prev, p_post)
                    if pre_stab < 12.0 and post_stab < 14.0 and cdiff >= 32.0 and corr < 0.55:
                        if recast_orig is not None and _correlacion_parches(p_post, recast_orig) > 0.78:
                            # El recast expiró y volvió al icono original sin castearse
                            recast_orig = None
                            skip_recast_until = i + 5
                            continue
                        if t - ultimo_t >= DEBOUNCE_RECAST_S:
                            icono = _elegir_icono_limpio(
                                frames, i, (sx0, sy0, sx1, sy1),
                                v_clean, b_cd, wht_frac, clean_ref,
                                s_clean=s_clean, s_ref=s_ref,
                                permitir_ref=False,
                            )
                            casts.append({"t": round(t, 2), "tecla": tecla, "icono": icono, "tipo": "recast"})
                            ultimo_t = t
                            ultimo_tipo = "recast"
                            recast_orig = p_prev
                            skip_recast_until = i + 5

    casts.sort(key=lambda c: c["t"])
    resultado = casts[:MAX_CASTS]
    if usar_cache and _cache_analisis is not None and clave is not None:
        _cache_analisis.guardar_cache_analisis(clave, {"casts": serializar_casts(resultado)})
    return resultado


def planificar_layout_combo(
    casts: list[dict],
    *,
    ancho_canvas: int = 1080,
    ancho_badge: int = 116,
    sep: int = 14,
    max_en_fila: int = MAX_EN_FILA,
    badge_s: float = BADGE_S,
    pre_lead_s: float = PRE_LEAD_S,
    combo_gap_s: float = COMBO_GAP_S,
    combo_hold_max_s: float = COMBO_HOLD_MAX_S,
) -> list[dict]:
    """Agrupa casts consecutivos en filas compactas centradas (sin huecos) y calcula ``x, t0, t1``."""
    ordenados = sorted(
        (dict(c) for c in (casts or []) if isinstance(c, dict) and "t" in c),
        key=lambda c: float(c["t"]),
    )
    if not ordenados:
        return []

    grupos: list[list[dict]] = []
    for c in ordenados:
        if not grupos or len(grupos[-1]) >= max_en_fila or (float(c["t"]) - float(grupos[-1][-1]["t"])) > combo_gap_s:
            grupos.append([c])
        else:
            grupos[-1].append(c)

    plan: list[dict] = []
    for g_idx, grupo in enumerate(grupos):
        m = len(grupo)
        total_w = m * ancho_badge + (m - 1) * sep
        x_ini = (ancho_canvas - total_w) // 2
        chunk_last_t0 = max(0.0, float(grupo[-1]["t"]) - pre_lead_s)
        next_t0: float | None = None
        if g_idx + 1 < len(grupos):
            next_t0 = max(0.0, float(grupos[g_idx + 1][0]["t"]) - pre_lead_s)

        prev_t1 = 0.0
        for k, c in enumerate(grupo):
            t0 = max(0.0, float(c["t"]) - pre_lead_s)
            t1 = min(t0 + combo_hold_max_s, max(t0 + badge_s, min(chunk_last_t0 + 0.40, t0 + badge_s + 0.25)))
            if next_t0 is not None:
                t1 = min(t1, max(t0 + 0.12, next_t0 - 0.05))
            if k > 0 and t1 < prev_t1:
                t1 = min(t0 + combo_hold_max_s, prev_t1)
                if next_t0 is not None:
                    t1 = min(t1, max(t0 + 0.12, next_t0 - 0.05))
            if next_t0 is not None and t1 >= next_t0 - 0.02:
                t1 = max(t0 + 0.08, next_t0 - 0.03)
            prev_t1 = max(prev_t1, t1)
            x = x_ini + k * (ancho_badge + sep)
            plan.append({
                **c,
                "x": int(x),
                "t0": round(t0, 2),
                "t1": round(t1, 2),
                "slot_idx": k,
                "grupo_len": m,
            })
    return plan


def calcular_y_pos(config: dict | None = None, y_pos: int | None = None) -> int:
    """Calcula la altura ``y`` de la fila de badges según el layout activo."""
    if y_pos is not None:
        return max(40, min(1680, int(y_pos)))
    if isinstance(config, dict) and config.get("overlay_habilidades_y") is not None:
        try:
            return max(40, min(1680, int(config["overlay_habilidades_y"])))
        except (TypeError, ValueError):
            pass
    gameplay_y = 640
    if isinstance(config, dict):
        try:
            import render_graficos as _rg
            lay = _rg.obtener_layout_activo(config)
            if isinstance(lay, dict) and lay.get("gameplay_y") is not None:
                gameplay_y = int(lay["gameplay_y"])
        except Exception:
            gameplay_y = 640
    gameplay_y = max(0, min(1600, gameplay_y))
    return max(gameplay_y + 40, min(1460, gameplay_y + int(round((1920 - gameplay_y) * 0.54))))


def remapear_casts(
    casts: list[dict],
    mapear,
    duracion_max: float | None = None,
) -> list[dict]:
    """Remapea los timestamps de los casts tras cambios de velocidad en ediciones ``_vN``."""
    out: list[dict] = []
    for c in casts or []:
        if not isinstance(c, dict) or "t" not in c:
            continue
        try:
            t_nuevo = round(float(mapear(float(c["t"]))), 2)
        except Exception:
            continue
        if t_nuevo < 0.0:
            t_nuevo = 0.0
        if duracion_max is not None and t_nuevo >= float(duracion_max) - 0.1:
            continue
        copia = dict(c)
        copia["t"] = t_nuevo
        out.append(copia)
    out.sort(key=lambda c: c["t"])
    return out


def _badge_png(icono, tecla: str, ruta: Path, lado: int = 104) -> bool:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return False
    rgb = cv2.cvtColor(icono, cv2.COLOR_BGR2RGB)
    ic = Image.fromarray(rgb).resize((lado, lado), Image.LANCZOS).convert("RGBA")
    marco = 6
    tam = lado + marco * 2
    img = Image.new("RGBA", (tam, tam + 26), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, tam - 1, tam - 1), radius=18, fill=(10, 14, 22, 235), outline=(200, 170, 110, 255), width=3)
    mask = Image.new("L", ic.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, lado - 1, lado - 1), radius=12, fill=255)
    img.paste(ic, (marco, marco), mask)
    try:
        fuente = ImageFont.truetype("arialbd.ttf" if os.name == "nt" else "DejaVuSans-Bold.ttf", 30)
    except Exception:
        fuente = ImageFont.load_default()
    cx = tam // 2
    d.rounded_rectangle((cx - 24, tam - 10, cx + 24, tam + 24), radius=10, fill=(200, 170, 110, 255))
    d.text((cx, tam + 7), tecla, font=fuente, fill=(15, 15, 20, 255), anchor="mm")
    img.save(ruta)
    return True


def renderizar_casts_en_clip(
    clip: Path | str,
    casts: list[dict],
    *,
    ffmpeg_bin: str = "ffmpeg",
    enc_args: list[str] | None = None,
    y_pos: int | None = None,
    config: dict | None = None,
    guardar_backup_pre_hab: bool = False,
) -> dict:
    """Superpone badges de casts ya detectados sobre ``clip`` (1080x1920)."""
    res = {"aplicado": False, "casts": len(casts or [])}
    clip = Path(clip)
    if cv2 is None or not clip.exists() or not casts:
        return res

    fuente_render = clip
    pre_hab = clip.with_name(clip.stem + PRE_HAB_SUFFIX)
    if guardar_backup_pre_hab and clip.name == "video.mp4":
        try:
            if pre_hab.is_file() and pre_hab.stat().st_size > 1024:
                fuente_render = pre_hab
        except OSError:
            fuente_render = clip

    y_eff = calcular_y_pos(config, y_pos)
    plan = planificar_layout_combo(casts, ancho_badge=104 + 12, sep=14)
    tmp_png: list[Path] = []
    cmd = [ffmpeg_bin, "-y", "-i", str(fuente_render)]
    partes: list[str] = []
    last = "0:v"
    n = 0
    for c in plan:
        png = clip.parent / f"_hab_{clip.stem}_{n}.png"
        if not _badge_png(c["icono"], c["tecla"], png):
            continue
        tmp_png.append(png)
        t0 = float(c["t0"])
        t1 = float(c["t1"])
        dur_in = max(0.4, (t1 - t0) + 0.2)
        fade_out_d = 0.12
        fade_out_st = max(t0 + 0.04, t1 - fade_out_d)
        cmd += ["-itsoffset", f"{t0:.2f}", "-loop", "1", "-t", f"{dur_in:.2f}", "-i", str(png)]
        n += 1
        x = int(c["x"])
        out = "vout" if n == len(plan) else f"vh{n}"
        partes.append(
            f"[{n}:v]format=rgba,fade=t=in:st={t0:.2f}:d=0.02:alpha=1,fade=t=out:st={fade_out_st:.2f}:d={fade_out_d:.2f}:alpha=1[hb{n}]"
        )
        partes.append(f"[{last}][hb{n}]overlay={x}:{y_eff}:eof_action=pass:enable='between(t,{t0:.2f},{t1:.2f})':format=auto[{out}]")
        last = out
    if n == 0:
        return res
    if last != "vout":  # si algun badge fallo, cerrar la cadena
        partes[-1] = partes[-1].rsplit("[", 1)[0] + "[vout]"
    salida = clip.with_name(clip.stem + ".hab_tmp" + clip.suffix)
    cmd += ["-filter_complex", ";".join(partes), "-map", "[vout]", "-map", "0:a?"]
    cmd += list(enc_args or ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"])
    cmd += ["-c:a", "copy", "-movflags", "+faststart", str(salida)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, creationflags=_flags())
        if r.returncode == 0 and salida.exists() and salida.stat().st_size > 1024:
            if clip.name == "video.mp4":
                if guardar_backup_pre_hab and not pre_hab.exists():
                    try:
                        shutil.copy2(clip, pre_hab)
                    except OSError:
                        pass
                orig = clip.parent / "video.orig.mp4"
                if not orig.exists():
                    try:
                        shutil.copy2(clip, orig)
                    except OSError:
                        pass
            _reemplazar_con_reintentos(salida, clip)
            res["aplicado"] = True
        else:
            res["error"] = (r.stderr or "")[-300:]
    finally:
        for p in tmp_png + [salida]:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
    return res


def quitar_overlay_habilidades(clip: Path | str) -> dict:
    """Restaura ``clip`` desde ``video.pre_hab.mp4`` y actualiza ``metadata.json``."""
    clip = Path(clip)
    pre_hab = clip.with_name(clip.stem + PRE_HAB_SUFFIX)
    if not pre_hab.is_file():
        return {"quitado": False, "error": "No hay respaldo previo a habilidades."}
    try:
        _reemplazar_con_reintentos(pre_hab, clip)
    except Exception as exc:
        return {"quitado": False, "error": str(exc)}
    jp = clip.parent / "metadata.json"
    if jp.is_file():
        try:
            d = json.loads(jp.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d["habilidades_aplicadas"] = False
                jp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return {"quitado": True}


def aplicar_overlay_habilidades(
    clip: Path,
    video_vod: Path,
    inicio: float,
    fin: float,
    *,
    ffmpeg_bin: str = "ffmpeg",
    enc_args: list[str] | None = None,
    y_pos: int | None = None,
    config: dict | None = None,
    usar_cache: bool = True,
) -> dict:
    """Detecta casts en el VOD (con caché), guarda sidecar y los superpone sobre ``clip`` (1080x1920)."""
    clip = Path(clip)
    if cv2 is None or not clip.exists():
        return {"aplicado": False, "casts": 0}
    casts = detectar_casts(video_vod, inicio, fin, ffmpeg_bin, usar_cache=usar_cache)
    if not casts:
        return {"aplicado": False, "casts": 0}
    guardar_casts_clip(clip.parent, casts)
    return renderizar_casts_en_clip(
        clip,
        casts,
        ffmpeg_bin=ffmpeg_bin,
        enc_args=enc_args,
        y_pos=y_pos,
        config=config,
    )


if __name__ == "__main__":  # depuracion: python habilidades_hud.py <vod> <inicio> <fin>
    for c in detectar_casts(Path(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3])):
        print(f"{c['t']:6.2f}s  {c['tecla']}")
