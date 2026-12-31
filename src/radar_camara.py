"""
radar_camara.py — Radar de acción y cámara dirigida (fase 1: herramienta de depuración)
========================================================================================

Dado un clip de video original (recorte de juego 1920x1080), analiza cuadro por cuadro:
  - detecta barras de vida (yo / aliado / enemigo) por color en HSV,
  - detecta eventos de daño sobre enemigos y saltos de cámara (barra espaciadora),
  - propone una trayectoria de ventana visible (820 px) sin zoom,
  - genera detecciones.json, camino_camara.json, radar_debug.mp4 y resumen.txt.

Uso:
    python radar_camara.py corte.mp4 --salida radar_out/corte1
    python radar_camara.py corte.mp4 --salida radar_out/corte1 --fps 15 --calibrar
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np

# --- Reutilizar constantes de config_utils.py (sin ciclo de importación con main.py) ---
try:
    from config_utils import (
        FFMPEG, GAME_CROP, GAME_H, GAME_W, GAME_Y, SUBPROCESS_CREATIONFLAGS, RADAR_SEGUIR_DANO,
    )
except Exception:  # pragma: no cover - fallback para ejecución aislada
    FFMPEG = os.environ.get("FFMPEG_BIN") or "ffmpeg"
    GAME_W, GAME_H = 1728, 944
    GAME_X = (1920 - GAME_W) // 2
    GAME_Y = 20
    GAME_CROP = f"{GAME_W}:{GAME_H}:{GAME_X}:{GAME_Y}"
    SUBPROCESS_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
    RADAR_SEGUIR_DANO = os.environ.get("RADAR_SEGUIR_DANO", "1") == "1"

# ------------------------------------------------------------------ Constantes (calibrables)
# Escala de análisis: el cuadro original se reduce a la mitad para ir rápido.
ESCALA_ANALISIS = 0.5
ANCHO_ANALISIS = int(GAME_W * ESCALA_ANALISIS)   # 864
ALTO_ANALISIS = int(GAME_H * ESCALA_ANALISIS)    # 486

FPS_ANALISIS_DEF = 15

# Ventana visible del clip final (píxeles del recorte original).
ANCHO_VENTANA = 820
MAX_IZQUIERDA = 760                              # borde derecho evita widget de overlay
X_REPOSO = 454                                   # ancla fija de reposo (centro del rango)

# Umbrales HSV (OpenCV: H 0-179). A calibrar con --calibrar.
# Enemigo (rojo)
H_ENEMIGO_1 = 10
H_ENEMIGO_2 = 168
S_ENEMIGO_MIN = 110
V_ENEMIGO_MIN = 100
# Aliado (azul/cian)
H_ALIADO_MIN = 85
H_ALIADO_MAX = 105
S_ALIADO_MIN = 120
V_ALIADO_MIN = 120
# Yo (amarillo)
H_YO_MIN = 18
H_YO_MAX = 32
S_YO_MIN = 140
V_YO_MIN = 150

# Filtros de tamaño de barra (a escala de análisis).
ANCHO_BAR_MIN = 30
ANCHO_BAR_MAX = 90
ALTO_BAR_MIN = 3
ALTO_BAR_MAX = 10
ASPECTO_MIN = 4.0
AREA_MIN = 60
# Ancho mínimo por tipo (escala de análisis). Enemigo más permisivo por partículas.
ANCHO_BAR_MIN_POR_TIPO = {"yo": 30, "aliado": 30, "enemigo": 18}
# Cierre morfológico horizontal por tipo (px a escala de análisis).
KERNEL_CIERRE_POR_TIPO = {"yo": 5, "aliado": 5, "enemigo": 11}
# Descartar barras en el HUD inferior (fracción de alto del cuadro).
HUD_FRACCION_INFERIOR = 0.85

# Seguimiento / daño.
UMBRAL_DANO = 0.03          # caída sostenida del ancho coloreado
SMOOTHING_ALFA = 0.4        # EMA para suavizar salud
DIST_ASOC_PX = 55           # distancia máxima para asociar barras (px originales)
SALTOS_UMBRAL_PX = 180      # desplazamiento global que marca un salto (px originales)

# Cámara dirigida.
ANTICIPACION_S = 0.75
DURACION_MOVIMIENTO_S = 0.35
MANTENER_S = 1.8
DURACION_VUELTA_S = 0.8
UMBRAL_TRANSICION_S = 0.45                       # duración mínima de una transición
UMBRAL_MICRO_PX = 60                             # descartar micro-ajustes menores a este
MARGEN_FUERA_VENTANA = 40   # px originales
UMBRAL_FUSION_S = 1.5       # eventos separados por menos que esto se fusionan

# Banda muerta en REPOSO: si yo se mueve menos de esto, la cámara no se mueve.
BANDA_MUERTA_YO_PX = 45

# Daño real (ventana deslizante): detecta tanto burst como daño en el tiempo (DoT / ulti de Rumble).
DANO_REAL_MIN_CUADROS = 2     # cuadros consecutivos con baja de vida (compatibilidad)
DANO_REAL_CAIDA_MIN = 0.05    # caída acumulada mínima en ventana (5%)
DANO_REAL_CAIDA_FRAME_MIN = 0.01  # caída mínima por cuadro para contar
DANO_VENTANA_S = 1.2          # ventana temporal para comparar contra el pico reciente
DANO_COOLDOWN_BARRA_S = 0.45  # separación mínima entre eventos de una misma barra
ANCHO_BARRA_YO_TIPICO = 124   # ancho típico en px originales de la barra de vida propia

# Ventanas de prioridad por momento (kill/jugada) en segundos relativos.
# Casteo: [m - CASTEO_INICIO_S, m - CASTEO_FIN_S] → ventana centrada en yo
# Movimiento a destino: arranca en m - CASTEO_FIN_S, dura DURACION_MOVIMIENTO_S
# → llega al destino en m - CASTEO_FIN_S + DURACION_MOVIMIENTO_S ≈ m - 0.3s
CASTEO_INICIO_S = 1.3   # m - 1.3  (inicio de ventana de casteo)
CASTEO_FIN_S = 0.65     # m - 0.65 (fin de casteo / inicio de smoothstep a destino)
IMPACTO_FIN_S = 1.5     # m + 1.5  (fin de impacto)

TIPOS = ("yo", "aliado", "enemigo")

# --- Zonas de interfaz fija dentro de GAME_CROP (px originales) a enmascarar ---
ZONA_SUPERIOR_Y = int(90 * ESCALA_ANALISIS)
ZONA_INFERIOR_Y = int(822 * ESCALA_ANALISIS)
ZONA_II_X = int(520 * ESCALA_ANALISIS)
ZONA_II_Y = int(720 * ESCALA_ANALISIS)
ZONA_ID_X = int(1350 * ESCALA_ANALISIS)
ZONA_ID_Y = int(680 * ESCALA_ANALISIS)


_REGION_MASK_CACHE: dict[tuple[int, int], np.ndarray] = {}
_KERNEL_CACHE: dict[int, np.ndarray] = {}


def _mascara_regiones_validas(shape):
    """Máscara bool (True = zona válida) sobre el cuadro a escala de análisis (cacheada por tamaño)."""
    alto, ancho = int(shape[0]), int(shape[1])
    clave = (alto, ancho)
    m = _REGION_MASK_CACHE.get(clave)
    if m is not None:
        return m
    m = np.ones((alto, ancho), dtype=bool)
    m[:ZONA_SUPERIOR_Y, :] = False
    m[ZONA_INFERIOR_Y:, :] = False
    m[ZONA_II_Y:, :ZONA_II_X] = False
    m[ZONA_ID_Y:, ZONA_ID_X:] = False
    _REGION_MASK_CACHE[clave] = m
    return m


def _obtener_kernel_barra(kw: int):
    k = _KERNEL_CACHE.get(kw)
    if k is None:
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (kw, 1))
        _KERNEL_CACHE[kw] = k
    return k


def es_scoreboard(frame_rgb, hsv=None):
    """Detecta el scoreboard (Tab): gran bloque oscuro centrado."""
    if hsv is None:
        hsv = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2HSV)
    v = hsv[:, :, 2]
    alto, ancho = frame_rgb.shape[:2]
    x0, x1 = ancho // 4, 3 * ancho // 4
    y0, y1 = alto // 4, 3 * alto // 4
    region = v[y0:y1, x0:x1]
    if region.size == 0:
        return False
    oscuros = int((region < 50).sum())
    return (oscuros / float(region.size)) > 0.5


# ------------------------------------------------------------------ Lectura de frames vía ffmpeg
def duracion_video(video_path: Path) -> float:
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            capture_output=True, text=True, check=True,
            creationflags=SUBPROCESS_CREATIONFLAGS,
        )
        return float(r.stdout.strip())
    except (subprocess.SubprocessError, ValueError):
        return 0.0


def leer_frames(video_path: Path, fps: int, inicio: float | None = None, duracion: float | None = None):
    """Genera (t, frame_rgb) a escala de análisis, recortados con GAME_CROP, a `fps` fps."""
    input_opts: list[str] = []
    output_opts: list[str] = []
    if inicio is not None:
        input_opts.extend(["-ss", f"{max(0.0, float(inicio)):.3f}"])
    if duracion is not None:
        dur_str = f"{max(0.1, float(duracion)):.3f}"
        input_opts.extend(["-t", dur_str])
        output_opts.extend(["-t", dur_str])
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "error",
        *input_opts,
        "-i", str(video_path),
        "-vf", f"scale=1920:1080:flags=bilinear,setsar=1,crop={GAME_CROP},scale={ANCHO_ANALISIS}:{ALTO_ANALISIS}:flags=bilinear,fps={fps}",
        *output_opts,
        "-an",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=SUBPROCESS_CREATIONFLAGS,
    )
    frame_bytes = ANCHO_ANALISIS * ALTO_ANALISIS * 3
    idx = 0
    try:
        while True:
            data = proc.stdout.read(frame_bytes) if proc.stdout is not None else b""
            if len(data) < frame_bytes:
                break
            arr = np.frombuffer(data, dtype=np.uint8).reshape(ALTO_ANALISIS, ANCHO_ANALISIS, 3)
            t = idx / float(fps)
            yield t, arr.copy()
            idx += 1
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass


# ------------------------------------------------------------------ Detección de barras
def _mascaras_color(hsv, region_mask=None):
    h = hsv[:, :, 0]
    s = hsv[:, :, 1]
    v = hsv[:, :, 2]
    if region_mask is None:
        region_mask = np.ones(h.shape, dtype=bool)
    return {
        "enemigo": (((h <= H_ENEMIGO_1) | (h >= H_ENEMIGO_2)) & (s > S_ENEMIGO_MIN) & (v > V_ENEMIGO_MIN)) & region_mask,
        "aliado": ((h >= H_ALIADO_MIN) & (h <= H_ALIADO_MAX) & (s > S_ALIADO_MIN) & (v > V_ALIADO_MIN)) & region_mask,
        "yo": ((h >= H_YO_MIN) & (h <= H_YO_MAX) & (s > S_YO_MIN) & (v > V_YO_MIN)) & region_mask,
    }


def detectar_barras(frame_rgb):
    """Devuelve lista de barras detectadas en el cuadro (coords a escala del cuadro)."""
    hsv = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2HSV)
    if es_scoreboard(frame_rgb, hsv=hsv):
        return []
    region_mask = _mascara_regiones_validas(frame_rgb.shape)
    mascaras = _mascaras_color(hsv, region_mask)
    alto, ancho = frame_rgb.shape[:2]
    resultado = []
    for tipo, mask in mascaras.items():
        mask_u8 = (mask.astype(np.uint8)) * 255
        kw = KERNEL_CIERRE_POR_TIPO.get(tipo, 5)
        kernel = _obtener_kernel_barra(kw)
        closed = cv2.morphologyEx(mask_u8, cv2.MORPH_CLOSE, kernel, iterations=1)
        num, _labels, stats, _cent = cv2.connectedComponentsWithStats(closed, connectivity=8)
        ancho_min = ANCHO_BAR_MIN_POR_TIPO.get(tipo, ANCHO_BAR_MIN)
        for i in range(1, num):
            x, y, w, h, area = stats[i]
            if w < ancho_min or w > ANCHO_BAR_MAX:
                continue
            if h < ALTO_BAR_MIN or h > ALTO_BAR_MAX:
                continue
            if (w / max(1, h)) < ASPECTO_MIN:
                continue
            if area < AREA_MIN:
                continue
            if y + h > alto * HUD_FRACCION_INFERIOR:
                continue
            roi = mask[y:y + h, x:x + w]
            fill_ratio = float(roi.mean())
            col_counts = roi.sum(axis=0)
            colored_cols = col_counts > 0
            if not colored_cols.any():
                continue
            col_fill = float(colored_cols.mean())
            # Las barras de vida reales son rectángulos sólidos; descartar texto fragmentado (chat/HUD) unido por cierre morfológico.
            if fill_ratio < 0.35 or col_fill < 0.60:
                continue
            left = int(np.argmax(colored_cols))
            right = int(len(colored_cols) - 1 - np.argmax(colored_cols[::-1]))
            colored_w = right - left + 1
            # Ancho total de la barra (incluye marco oscuro): expansión vectorizada sobre la fila central.
            row = min(alto - 1, y + h // 2)
            fila_px = frame_rgb[row].astype(np.int16)
            es_barra_fila = (
                np.abs(fila_px[:, 0] - 30)
                + np.abs(fila_px[:, 1] - 30)
                + np.abs(fila_px[:, 2] - 50)
            ) > 40
            li = int(x)
            if li > 0:
                no_izq = np.flatnonzero(~es_barra_fila[:li])
                li = int(no_izq[-1] + 1) if no_izq.size > 0 else 0
            ri = int(x + w)
            if ri < ancho - 1:
                no_der = np.flatnonzero(~es_barra_fila[ri + 1:])
                ri = int(ri + no_der[0]) if no_der.size > 0 else (ancho - 1)
            total_w = max(colored_w, ri - li + 1)
            salud = colored_w / float(total_w) if total_w > 0 else 0.0
            salud = min(1.0, max(0.0, salud))
            resultado.append({
                "tipo": tipo,
                "x": int(x + w // 2),
                "y": int(y + h // 2),
                "w": int(w),
                "h": int(h),
                "salud": float(salud),
                "colored_w": int(colored_w),
                "bbox": (int(x), int(y), int(w), int(h)),
            })
    # Deduplicar solapamientos muy cercanos del mismo tipo (quedarse con el mayor).
    filtradas = []
    for b in sorted(resultado, key=lambda r: r["w"], reverse=True):
        solapa = False
        for f in filtradas:
            if f["tipo"] == b["tipo"] and abs(f["x"] - b["x"]) < 8 and abs(f["y"] - b["y"]) < 8:
                solapa = True
                break
        if not solapa:
            filtradas.append(b)
    return filtradas


# ------------------------------------------------------------------ Calibración
def calibrar(video_path: Path, fps: int, salida: Path):
    salida.mkdir(parents=True, exist_ok=True)
    hist_h = np.zeros(180, dtype=np.int64)
    hist_s = np.zeros(256, dtype=np.int64)
    n_frames = 0
    for t, frame in leer_frames(video_path, fps):
        if n_frames >= 30:
            break
        hsv = cv2.cvtColor(frame, cv2.COLOR_RGB2HSV)
        h = hsv[:, :, 0]
        s = hsv[:, :, 1]
        # Píxeles que caen en alguna de las máscaras de color de barra.
        mascaras = _mascaras_color(hsv, _mascara_regiones_validas(frame.shape))
        mask = mascaras["enemigo"] | mascaras["aliado"] | mascaras["yo"]
        hist_h += np.bincount(h[mask].ravel(), minlength=180)[:180]
        hist_s += np.bincount(s[mask].ravel(), minlength=256)[:256]
        n_frames += 1
    datos = {
        "frames_analizados": n_frames,
        "histograma_H": [int(x) for x in hist_h],
        "histograma_S": [int(x) for x in hist_s],
    }
    (salida / "calibracion.json").write_text(json.dumps(datos, indent=1), encoding="utf-8")
    # Resumen textual.
    top_h = sorted(range(180), key=lambda i: hist_h[i], reverse=True)[:10]
    top_s = sorted(range(256), key=lambda i: hist_s[i], reverse=True)[:10]
    print(f"Calibración sobre {n_frames} cuadros.")
    print("Top H:", [(int(i), int(hist_h[i])) for i in top_h])
    print("Top S:", [(int(i), int(hist_s[i])) for i in top_s])
    print(f"Guardado en {salida / 'calibracion.json'}")


# ------------------------------------------------------------------ Seguimiento y daño
def a_escala_original(v):
    return int(round(v / ESCALA_ANALISIS))


def analizar(video_path: Path, salida: Path | None, fps: int, momentos_rel=None,
             generar_debug: bool = True, seguir_dano=None, *,
             inicio: float | None = None, duracion: float | None = None,
             silencioso: bool = False):
    if salida is not None:
        salida.mkdir(parents=True, exist_ok=True)
    dur = float(duracion) if duracion is not None else duracion_video(video_path)
    t0 = time.time()

    # Estado de seguimiento.
    tracked = {}          # id -> dict con tipo, x, y, salud_suave, colored_w, ultimo_t, perdido
    siguiente_id = 0
    historial_barras = [] # por cuadro: lista de barras (coords originales) + meta
    dano_eventos = []     # lista de dict {t, x, y, barra_id}
    saltos = []           # tiempos
    posiciones_yo = []    # por cuadro: x original o None
    my_smoothed = None    # x original suavizado (para ancla)

    frames_info = []      # lista de dict por cuadro analizado
    idx_frame = 0
    prev_global = None    # (dx_med, dy_med) del cuadro anterior
    prev_bg = None        # frame gris reducido para desambiguar dashes vs saltos reales de cámara
    franja_baja_y = int(GAME_H * 0.66)

    for t, frame in leer_frames(video_path, fps, inicio=inicio, duracion=duracion):
        bg_small = cv2.resize(
            cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY), (108, 60), interpolation=cv2.INTER_AREA
        ).astype(np.float32)
        barras = detectar_barras(frame)
        # Convertir coords a escala original.
        for b in barras:
            b["x"] = a_escala_original(b["x"])
            b["y"] = a_escala_original(b["y"])
            b["w"] = a_escala_original(b["w"])
            b["h"] = a_escala_original(b["h"])
            b["colored_w"] = a_escala_original(b["colored_w"])
            bx, by, bw, bh = b["bbox"]
            b["bbox"] = (a_escala_original(bx), a_escala_original(by),
                         a_escala_original(bw), a_escala_original(bh))

        # Posición de "yo" en este cuadro: evitar que partículas amarillas (ej. fuego/calor)
        # reemplacen la barra real (~124 px de ancho en 1080p) cuando hay múltiples detecciones.
        mis_barras = [b for b in barras if b["tipo"] == "yo"]
        yo_prev_ref = None
        for _tid, _tb in tracked.items():
            if _tb.get("tipo") == "yo":
                yo_prev_ref = _tb
                break
        if len(mis_barras) == 1:
            yo_actual_sel = mis_barras[0]
        elif len(mis_barras) > 1:
            def _score_yo(b):
                pen_w = abs(b["w"] - ANCHO_BARRA_YO_TIPICO) * 2.0
                if yo_prev_ref is not None:
                    dist = ((b["x"] - yo_prev_ref["x"]) ** 2 + (b["y"] - yo_prev_ref["y"]) ** 2) ** 0.5
                    return dist + pen_w
                return pen_w
            yo_actual_sel = min(mis_barras, key=_score_yo)
            mis_barras = [yo_actual_sel] + [b for b in mis_barras if b is not yo_actual_sel]
        else:
            yo_actual_sel = None
        yo_x = yo_actual_sel["x"] if yo_actual_sel is not None else None
        posiciones_yo.append(yo_x)

        if not barras:
            # Mantener estado anterior; no saltar.
            frames_info.append({"t": t, "barras": [], "dano": [], "salto": False, "yo_x": yo_x})
            historial_barras.append([])
            idx_frame += 1
            prev_global = None
            prev_bg = bg_small
            continue

        # --- Paso A: detección de salto (desambiguando dashes rápidos de `yo` vs saltos reales de cámara) ---
        dano_cuadro = []
        salto = False
        # Posición de yo previo.
        yo_prev = None
        for tid, tb in tracked.items():
            if tb["tipo"] == "yo":
                yo_prev = tb
                break
        yo_actual = mis_barras[0] if mis_barras else None
        desp_salto = None
        salto_por_yo = False
        # Prioridad: barra "yo" presente en ambos cuadros consecutivos.
        if yo_prev is not None and yo_prev.get("perdido", 0) == 0 and yo_actual is not None:
            desp_salto = ((yo_actual["x"] - yo_prev["x"]) ** 2 +
                          (yo_actual["y"] - yo_prev["y"]) ** 2) ** 0.5
            salto_por_yo = True
        elif (tracked and barras and len(tracked) >= 3 and len(barras) >= 3
              and abs(len(tracked) - len(barras)) <= 1):
            cx_act = float(np.mean([b["x"] for b in barras]))
            cy_act = float(np.mean([b["y"] for b in barras]))
            cx_prev = float(np.mean([tb["x"] for tb in tracked.values()]))
            cy_prev = float(np.mean([tb["y"] for tb in tracked.values()]))
            desp_salto = ((cx_act - cx_prev) ** 2 + (cy_act - cy_prev) ** 2) ** 0.5
        if desp_salto is not None and desp_salto > SALTOS_UMBRAL_PX:
            if not salto_por_yo or prev_bg is None:
                salto = True
            else:
                # Comprobar si el fondo global (o varias barras no-yo) saltaron realmente en bloque.
                bg_salto = False
                try:
                    (sx_bg, sy_bg), resp_bg = cv2.phaseCorrelate(
                        prev_bg[8:52, 12:96], bg_small[8:52, 12:96]
                    )
                    shift_orig = (
                        (sx_bg * (GAME_W / 108.0)) ** 2 + (sy_bg * (GAME_H / 60.0)) ** 2
                    ) ** 0.5
                    if shift_orig > 90.0 and resp_bg > 0.12:
                        bg_salto = True
                except Exception:
                    bg_salto = False
                if not bg_salto:
                    # Respaldo: al menos 2 barras no-yo se movieron coherentemente > 110 px en dirección similar
                    dx_yo = float(yo_actual["x"] - yo_prev["x"])
                    dy_yo = float(yo_actual["y"] - yo_prev["y"])
                    norm_yo = max(1e-6, (dx_yo ** 2 + dy_yo ** 2) ** 0.5)
                    no_yo_prev = [tb for tb in tracked.values() if tb["tipo"] != "yo" and tb.get("perdido", 0) == 0]
                    no_yo_act = [b for b in barras if b["tipo"] != "yo"]
                    coherentes = 0
                    usados_ny = set()
                    for tb in no_yo_prev:
                        for bi_ny, bn in enumerate(no_yo_act):
                            if bi_ny in usados_ny or bn["tipo"] != tb["tipo"]:
                                continue
                            vx = float(bn["x"] - tb["x"])
                            vy = float(bn["y"] - tb["y"])
                            dist_ny = (vx ** 2 + vy ** 2) ** 0.5
                            if dist_ny > 110.0:
                                cos_ang = (vx * dx_yo + vy * dy_yo) / (dist_ny * norm_yo)
                                if cos_ang > 0.65:
                                    coherentes += 1
                                    usados_ny.add(bi_ny)
                                    break
                    if coherentes >= 2:
                        bg_salto = True
                salto = bg_salto

        if salto:
            saltos.append(t)
            tracked.clear()
            siguiente_id = 0
            prev_global = None
            barras_out_salto = []
            for b in barras:
                barras_out_salto.append({
                    "tipo": b["tipo"],
                    "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"],
                    "salud": round(b["salud"], 3),
                })
            frames_info.append({"t": round(t, 4), "barras": barras_out_salto,
                                "dano": [], "salto": True, "yo_x": yo_x})
            historial_barras.append(barras_out_salto)
            idx_frame += 1
            prev_global = None
            prev_bg = bg_small
            continue

        # --- Paso B: seguimiento normal (asociación con DIST_ASOC_PX) ---
        ids_prev = list(tracked.keys())
        candidatos_desp = []
        if ids_prev:
            for b in barras:
                mejor = None
                mejor_d = 1e9
                for tid, tb in tracked.items():
                    d = (b["x"] - tb["x"]) ** 2 + (b["y"] - tb["y"]) ** 2
                    if d < mejor_d:
                        mejor_d = d
                        mejor = tb
                if mejor is not None and mejor_d ** 0.5 < DIST_ASOC_PX * 3:
                    candidatos_desp.append((b["x"] - mejor["x"], b["y"] - mejor["y"]))
        if candidatos_desp:
            dxs = sorted(d[0] for d in candidatos_desp)
            dys = sorted(d[1] for d in candidatos_desp)
            med_dx = dxs[len(dxs) // 2]
            med_dy = dys[len(dys) // 2]
        else:
            med_dx, med_dy = 0, 0

        # asociar
        asignaciones = {}
        usados = set()
        pares = []
        for bi, b in enumerate(barras):
            for tid, tb in tracked.items():
                d = ((b["x"] - (tb["x"] + med_dx)) ** 2 +
                     (b["y"] - (tb["y"] + med_dy)) ** 2) ** 0.5
                pares.append((d, bi, tid))
        pares.sort()
        for d, bi, tid in pares:
            if bi in asignaciones or tid in usados:
                continue
            if d > DIST_ASOC_PX:
                continue
            asignaciones[bi] = tid
            usados.add(tid)

        # Asociación directa para "yo" tras un dash/blink rápido (evita perder el track cuando d > DIST_ASOC_PX)
        if yo_actual_sel is not None:
            bi_yo = barras.index(yo_actual_sel)
            if bi_yo not in asignaciones:
                for tid, tb in tracked.items():
                    if tb["tipo"] == "yo" and tid not in usados:
                        asignaciones[bi_yo] = tid
                        usados.add(tid)
                        break

        nuevos_tracked = {}
        estaticas_frame = set()
        for bi, b in enumerate(barras):
            if bi in asignaciones:
                tid = asignaciones[bi]
                tb = tracked[tid]
                dx_t = abs(b["x"] - tb["x"])
                dy_t = abs(b["y"] - tb["y"])
                tb["x"] = b["x"]
                tb["y"] = b["y"]
                tb["w"] = b["w"]
                tb["h"] = b["h"]
                tb["colored_w"] = b["colored_w"]
                tb["ultimo_t"] = t
                tb["perdido"] = 0
                tb.setdefault("racha_dano", 0)
                tb.setdefault("caida_acum", 0.0)
                if tb["tipo"] == "enemigo" and b["y"] > franja_baja_y:
                    if (dx_t + dy_t) <= 6:
                        tb["frames_estatico"] = int(tb.get("frames_estatico", 0)) + 1
                    elif (dx_t + dy_t) > 10:
                        tb["frames_estatico"] = 0
                    if int(tb.get("frames_estatico", 0)) >= 8:
                        tb["es_estatico_hud"] = True
                if tb.get("es_estatico_hud"):
                    estaticas_frame.add(bi)
                # Salud relativa basada en ventana deslizante de colored_w:
                # inmune al fuego/partículas de fondo y capaz de detectar DoT (ulti de Rumble,
                # quemaduras, etc.) donde la barra baja escalonadamente cada varios frames.
                cw = max(0, int(b["colored_w"]))
                max_cw = max(int(tb.get("max_colored_w", cw)), cw, 1)
                tb["max_colored_w"] = max_cw
                salud_estable = min(1.0, max(0.0, cw / float(max_cw)))
                prev_s = tb.get("salud_suave", salud_estable)
                nuevo_s = SMOOTHING_ALFA * salud_estable + (1 - SMOOTHING_ALFA) * prev_s
                tb["salud_suave"] = nuevo_s
                tb["salud"] = salud_estable

                hist_cw = [p for p in tb.get("hist_cw", []) if (t - p[0]) <= DANO_VENTANA_S]
                hist_cw.append((t, float(cw)))
                tb["hist_cw"] = hist_cw

                if tb["tipo"] == "enemigo" and not tb.get("es_estatico_hud") and len(hist_cw) >= 3:
                    anteriores = [pw for pt, pw in hist_cw if (t - pt) >= 0.12]
                    if anteriores:
                        ref_cw = max(anteriores)
                        cur_cw = sum(pw for _, pw in hist_cw[-2:]) / 2.0
                        caida_rel = (ref_cw - cur_cw) / max(ref_cw, 1.0)
                        ultimo_ev = float(tb.get("ultimo_dano_t", -10.0))
                        if caida_rel >= DANO_REAL_CAIDA_MIN and (t - ultimo_ev) >= DANO_COOLDOWN_BARRA_S:
                            dano_eventos.append({
                                "t": t, "x": b["x"], "y": b["y"], "barra_id": tid,
                                "magnitud": float(caida_rel),
                            })
                            dano_cuadro.append({"x": b["x"], "y": b["y"]})
                            tb["ultimo_dano_t"] = t
                            # Reanclar ventana al nivel actual para seguir detectando si sigue bajando.
                            tb["hist_cw"] = [(t, cur_cw)]
                nuevos_tracked[tid] = tb
            else:
                cw_ini = max(1, int(b["colored_w"]))
                tb = {
                    "id": siguiente_id,
                    "tipo": b["tipo"],
                    "x": b["x"],
                    "y": b["y"],
                    "w": b["w"],
                    "h": b["h"],
                    "colored_w": b["colored_w"],
                    "max_colored_w": cw_ini,
                    "hist_cw": [(t, float(cw_ini))],
                    "ultimo_dano_t": -10.0,
                    "salud": 1.0,
                    "salud_suave": 1.0,
                    "ultimo_t": t,
                    "perdido": 0,
                    "racha_dano": 0,
                    "caida_acum": 0.0,
                    "frames_estatico": 0,
                    "es_estatico_hud": False,
                }
                siguiente_id += 1
                nuevos_tracked[tb["id"]] = tb
        for tid, tb in tracked.items():
            if tid not in nuevos_tracked:
                tb["perdido"] = tb.get("perdido", 0) + 1
                if tb["perdido"] <= 3:
                    nuevos_tracked[tid] = tb
        tracked = nuevos_tracked

        # Guardar barras con coords originales para detecciones.
        barras_out = []
        for bi, b in enumerate(barras):
            b_entry = {
                "tipo": b["tipo"],
                "x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"],
                "salud": round(b["salud"], 3),
            }
            if bi in estaticas_frame:
                b_entry["estatico"] = True
            barras_out.append(b_entry)
        frames_info.append({
            "t": round(t, 4),
            "barras": barras_out,
            "dano": dano_cuadro,
            "salto": bool(salto),
            "yo_x": yo_x,
        })
        historial_barras.append(barras_out)
        idx_frame += 1
        prev_global = (med_dx, med_dy) if not salto else None
        prev_bg = bg_small

    # Ancla suavizada de "yo" por cuadro (para trayectoria).
    # Construir serie de x de yo (interpolando huecos con último valor).
    yo_series = []
    ultimo_yo = None
    for fi in frames_info:
        if fi["yo_x"] is not None:
            ultimo_yo = fi["yo_x"]
        yo_series.append(ultimo_yo)
    # Si nunca se detectó, usar centro.
    if all(v is None for v in yo_series):
        yo_series = [GAME_W // 2] * len(frames_info)

    # ------------------------------------------------------------------ Trayectoria
    trayectoria = calcular_trayectoria(frames_info, yo_series, dano_eventos, saltos, fps, momentos_rel, seguir_dano=seguir_dano)

    # ------------------------------------------------------------------ Guardar detecciones.json
    camino = {
        "fps_analisis": fps,
        "ancho_ventana": ANCHO_VENTANA,
        "max_izquierda": MAX_IZQUIERDA,
        "trayectoria": [{"t": round(frames_info[i]["t"], 4), "x": int(trayectoria[i])}
                        for i in range(len(frames_info))],
        "eventos_dano": dano_eventos,
        "saltos": [round(s, 4) for s in saltos],
    }
    if salida is None:
        return camino

    detecciones = {
        "video": str(video_path),
        "fps_analisis": fps,
        "duracion_s": round(dur, 3),
        "n_cuadros": len(frames_info),
        "frames": frames_info,
    }
    (salida / "detecciones.json").write_text(
        json.dumps(detecciones, ensure_ascii=False, indent=1), encoding="utf-8")

    # camino_camara.json
    (salida / "camino_camara.json").write_text(
        json.dumps(camino, ensure_ascii=False, indent=1), encoding="utf-8")

    # ------------------------------------------------------------------ Video de depuración
    if generar_debug:
        generar_debug_video(video_path, salida, frames_info, trayectoria, fps, dur)

    # ------------------------------------------------------------------ Resumen
    n_barras_tipo = {"yo": 0, "aliado": 0, "enemigo": 0}
    for fi in frames_info:
        for b in fi["barras"]:
            n_barras_tipo[b["tipo"]] = n_barras_tipo.get(b["tipo"], 0) + 1
    # Porcentaje del tiempo con acción fuera de la ventana visible.
    tiempo_fuera = 0
    for i, fi in enumerate(frames_info):
        for d in fi["dano"]:
            # si el daño cae fuera de la ventana propuesta en ese cuadro
            xw = trayectoria[i]
            if d["x"] < xw + MARGEN_FUERA_VENTANA or d["x"] > xw + ANCHO_VENTANA - MARGEN_FUERA_VENTANA:
                tiempo_fuera += 1
                break
    pct_fuera = (tiempo_fuera / max(1, len(frames_info))) * 100.0
    resumen = []
    resumen.append("=== Radar de cámara — resumen ===")
    resumen.append(f"Video: {video_path}")
    resumen.append(f"Duración: {dur:.2f} s")
    resumen.append(f"FPS análisis: {fps}")
    resumen.append(f"Cuadros analizados: {len(frames_info)}")
    resumen.append(f"Barras detectadas (acumulado por cuadro): yo={n_barras_tipo['yo']}, "
                  f"aliado={n_barras_tipo['aliado']}, enemigo={n_barras_tipo['enemigo']}")
    resumen.append(f"Eventos de daño: {len(dano_eventos)}")
    resumen.append(f"Saltos de cámara: {len(saltos)}")
    resumen.append(f"Cuadros con acción fuera de ventana visible: {tiempo_fuera} "
                  f"({pct_fuera:.1f}%)")
    resumen.append(f"Tiempo de análisis: {time.time() - t0:.2f} s")
    resumen.append("")
    resumen.append("Parámetros usados:")
    for k in ("ESCALA_ANALISIS", "ANCHO_VENTANA", "UMBRAL_DANO", "SALTOS_UMBRAL_PX",
              "ANTICIPACION_S", "DURACION_MOVIMIENTO_S", "MANTENER_S", "DURACION_VUELTA_S"):
        resumen.append(f"  {k} = {globals()[k]}")
    (salida / "resumen.txt").write_text("\n".join(resumen), encoding="utf-8")
    if not silencioso:
        print("\n".join(resumen))
    return camino


# ------------------------------------------------------------------ Trayectoria
def calcular_trayectoria(frames_info, yo_series, dano_eventos, saltos, fps, momentos_rel=None, seguir_dano=None):
    """Devuelve lista x[i] (posición izquierda de la ventana) por cuadro analizado.

    Arquitectura "Foco en Yo + Desvío a Ulti/Daño":
    ───────────────────────────────────────────────
    REPOSO:   sigue a `yo` con fluidez (banda muerta chica 45 px, EMA 0.28).
              Si `yo` sale de pantalla (el jugador movió la cámara para apuntar una ulti),
              usa el centroide de los enemigos visibles en ese cuadro.
    ACCION:   cuando hay daño real sobre enemigos (si `seguir_dano=True`) o un `momento_rel`,
              hace smoothstep suave hacia el enemigo/punto medio, sostiene `MANTENER_S` (1.8 s)
              y vuelve suave al `yo` actual.
    PRIORIDAD: `tramos_ep` (episodios de daño) se aplican primero y `tramos_mom` (momentos
              clave) siempre encima, sin mezclar índices.
    """
    n = len(frames_info)
    if n == 0:
        return []

    if seguir_dano is None:
        seguir_dano = bool(RADAR_SEGUIR_DANO)

    tiempos = [fi["t"] for fi in frames_info]

    def clamp(v, lo=0.0, hi=float(MAX_IZQUIERDA)):
        return max(lo, min(hi, v))

    def smoothstep(s):
        s = min(1.0, max(0.0, s))
        return s * s * (3.0 - 2.0 * s)

    def idx_de_tiempo(t):
        for i in range(n):
            if tiempos[i] >= t - 1e-9:
                return i
        return n - 1

    # ── Serie base `yo_interp` (interpola huecos cortos <= 1.4 s antes de caer a enemigos) ──
    if yo_series is None or len(yo_series) != n:
        yo_series = [None] * n

    yo_raw: list[float | None] = []
    for i in range(n):
        fi = frames_info[i]
        tiene_clave_yo = "yo_x" in fi
        raw_yo = fi.get("yo_x") if tiene_clave_yo else yo_series[i]
        if raw_yo is not None:
            yo_raw.append(max(0.0, min(float(GAME_W), float(raw_yo))))
        elif (not tiene_clave_yo) and yo_series[i] is not None:
            yo_raw.append(max(0.0, min(float(GAME_W), float(yo_series[i]))))
        else:
            yo_raw.append(None)

    yo_interp: list[float | None] = list(yo_raw)
    i_scan = 0
    while i_scan < n:
        if yo_raw[i_scan] is not None:
            i_scan += 1
            continue
        j_scan = i_scan
        while j_scan < n and yo_raw[j_scan] is None:
            j_scan += 1
        if i_scan > 0 and j_scan < n:
            t_prev = float(tiempos[i_scan - 1])
            t_next = float(tiempos[j_scan])
            gap_s = t_next - t_prev
            if 0.0 < gap_s <= 1.4:
                y0 = yo_raw[i_scan - 1]
                y1 = yo_raw[j_scan]
                if y0 is not None and y1 is not None:
                    for k_gap in range(i_scan, j_scan):
                        s_gap = (float(tiempos[k_gap]) - t_prev) / gap_s
                        yo_interp[k_gap] = y0 + (y1 - y0) * smoothstep(s_gap)
        i_scan = j_scan

    yo_left = []
    ultimo_yo_x = None
    for i in range(n):
        fi = frames_info[i]
        val_y = yo_interp[i]
        if val_y is not None:
            ultimo_yo_x = val_y
            target_x = val_y
        else:
            # Solo cuando el hueco excede 1.4 s (o al borde del clip): seguir enemigos visibles no estáticos.
            enemigos_x = [
                max(0.0, min(float(GAME_W), float(b["x"])))
                for b in (fi.get("barras") or [])
                if isinstance(b, dict)
                and b.get("tipo") == "enemigo"
                and not b.get("estatico")
                and b.get("x") is not None
            ]
            if enemigos_x:
                target_x = float(np.mean(enemigos_x))
            elif ultimo_yo_x is not None:
                target_x = ultimo_yo_x
            else:
                target_x = float(GAME_W) / 2.0

        yo_left.append(clamp(target_x - ANCHO_VENTANA / 2.0))

    ancla_inicial = yo_left[0] if yo_left else float(X_REPOSO)

    def centroide_eventos(evs):
        if not evs:
            return None
        xs = [float(e["x"]) for e in evs]
        mags = [float(e.get("magnitud", 1.0)) for e in evs]
        s = sum(mags)
        return sum(xv * m for xv, m in zip(xs, mags)) / s if s > 0 else float(np.mean(xs))

    def calcular_destino(target_x, yo_x_actual, *, permitir_abandonar_yo: bool = True):
        """Punto medio si yo y enemigo caben juntos con margen; fuera de momentos clave, mantiene a `yo` dentro."""
        MARGEN_CABEN = 80
        MARGEN_YO_SEGURO = 140
        if yo_x_actual is not None:
            span = abs(target_x - yo_x_actual)
            if span <= ANCHO_VENTANA - 2 * MARGEN_CABEN:
                mid = (target_x + yo_x_actual) / 2.0
                return int(round(clamp(mid - ANCHO_VENTANA / 2.0)))
            if not permitir_abandonar_yo:
                if span > 850.0:
                    return None
                dest_e = clamp(target_x - ANCHO_VENTANA / 2.0)
                lo_yo = yo_x_actual - (ANCHO_VENTANA - MARGEN_YO_SEGURO)
                hi_yo = yo_x_actual - MARGEN_YO_SEGURO
                return int(round(clamp(max(lo_yo, min(hi_yo, dest_e)))))
        return int(round(clamp(target_x - ANCHO_VENTANA / 2.0)))

    # ── Fusionar eventos de daño en episodios (sin cruzar saltos de cámara) ──
    eventos_ord = sorted(dano_eventos or [], key=lambda e: e["t"])
    episodios = []
    for ev in eventos_ord:
        fusionar = False
        if episodios:
            gap_ok = ev["t"] - episodios[-1]["ultimo_t"] <= UMBRAL_FUSION_S
            hubo_salto = any(
                episodios[-1]["ultimo_t"] < s <= ev["t"]
                for s in (saltos or [])
            )
            fusionar = gap_ok and not hubo_salto
        if fusionar:
            episodios[-1]["eventos"].append(ev)
            episodios[-1]["ultimo_t"] = ev["t"]
            episodios[-1]["t_fin"] = ev["t"]
        else:
            episodios.append({"eventos": [ev], "t_ini": ev["t"], "t_fin": ev["t"],
                              "ultimo_t": ev["t"]})

    tramos_mom = []
    tramos_ep = []

    def _agregar_tramo_completo(lista_destino, t_move_start, origen_x, dest_x,
                                t_mantener_fin, t_return_fin, yo_left_retorno):
        t_arrive = t_move_start + DURACION_MOVIMIENTO_S

        def fn_mover(t, _ts=t_move_start, _ta=t_arrive, _ox=origen_x, _dx=dest_x):
            dur = max(1e-9, _ta - _ts)
            return _ox + (_dx - _ox) * smoothstep((t - _ts) / dur)

        def fn_mantener(_t, _dx=dest_x):
            return float(_dx)

        def fn_retornar(t, _tm=t_mantener_fin, _tr=t_return_fin, _dx=dest_x, _ylr=yo_left_retorno):
            dur = max(1e-9, _tr - _tm)
            return _dx + (_ylr - _dx) * smoothstep((t - _tm) / dur)

        lista_destino.append((t_move_start, t_arrive, fn_mover))
        lista_destino.append((t_arrive, t_mantener_fin, fn_mantener))
        lista_destino.append((t_mantener_fin, t_return_fin, fn_retornar))

    # 1. Momentos clave (prioridad máxima, fusionando momentos cercanos/solapados para evitar latigazos)
    momentos_ord = []
    for m_raw in (momentos_rel or []):
        try:
            momentos_ord.append(float(m_raw))
        except (TypeError, ValueError):
            continue
    momentos_ord.sort()
    grupos_mom: list[list[float]] = []
    for m_val in momentos_ord:
        if not grupos_mom or (m_val - grupos_mom[-1][-1]) > 3.0:
            grupos_mom.append([m_val])
        else:
            grupos_mom[-1].append(m_val)

    momentos_intervals = []
    for grp in grupos_mom:
        m_ini = grp[0]
        m_fin = grp[-1]
        t_cast_start = m_ini - CASTEO_INICIO_S
        t_cast_end = m_ini - CASTEO_FIN_S
        t_imp_end = m_fin + IMPACTO_FIN_S
        t_return_end = t_imp_end + DURACION_VUELTA_S

        momentos_intervals.append((t_cast_start, t_return_end))

        evs_imp = [e for e in (dano_eventos or [])
                   if (t_cast_end - 0.5) <= float(e.get("t", 0)) <= (t_imp_end + 0.5)]

        i_cast = max(0, min(n - 1, idx_de_tiempo(t_cast_start)))
        yo_x_cast = yo_interp[i_cast] if yo_interp[i_cast] is not None else (
            ultimo_yo_x if ultimo_yo_x is not None else float(GAME_W) / 2.0
        )
        yo_left_cast = clamp(yo_x_cast - ANCHO_VENTANA / 2.0)

        def _make_fn_casteo(ylc):
            def fn(_t):
                return float(ylc)
            return fn
        tramos_mom.append((t_cast_start, t_cast_end, _make_fn_casteo(yo_left_cast)))

        if evs_imp:
            if len(grp) == 1:
                # Momento único: mantener comportamiento limpio (incluso para ultis globales lejanas)
                centroid = centroide_eventos(evs_imp)
                dest = calcular_destino(centroid, yo_x_cast, permitir_abandonar_yo=True)
                i_ret = max(0, min(n - 1, idx_de_tiempo(t_imp_end)))
                yo_left_ret = yo_left[i_ret]
                _agregar_tramo_completo(tramos_mom, t_cast_end, yo_left_cast, dest,
                                        t_imp_end, t_return_end, yo_left_ret)
            else:
                # Múltiples kills/momentos fusionados: curva continua dinámica que sigue yo + daño local
                def _make_fn_grupo(evs_g, ts, ta, tm, tr, yl_cast, t_imp_last):
                    def _target_en(t_q):
                        evs_loc = [e for e in evs_g if abs(float(e.get("t", 0.0)) - t_q) <= 1.25]
                        ii = idx_de_tiempo(t_q)
                        yo_q = yo_interp[ii]
                        if evs_loc:
                            c_loc = centroide_eventos(evs_loc)
                            if c_loc is not None:
                                d_loc = calcular_destino(c_loc, yo_q, permitir_abandonar_yo=True)
                                if d_loc is not None:
                                    # Si yo está visible, evitar dejarlo fuera del encuadre durante el grupo multi-kill
                                    if yo_q is not None and abs(c_loc - yo_q) <= 780.0:
                                        lo_y = yo_q - (ANCHO_VENTANA - 110)
                                        hi_y = yo_q - 110
                                        return float(clamp(max(lo_y, min(hi_y, float(d_loc)))))
                                    return float(d_loc)
                        return float(yo_left[ii])

                    def fn_grp(t):
                        if t < ta:
                            dur = max(1e-9, ta - ts)
                            return yl_cast + (_target_en(t) - yl_cast) * smoothstep((t - ts) / dur)
                        if t < tm:
                            return _target_en(t)
                        dur = max(1e-9, tr - tm)
                        ii_r = idx_de_tiempo(tm)
                        return _target_en(tm) + (yo_left[ii_r] - _target_en(tm)) * smoothstep((t - tm) / dur)
                    return fn_grp

                t_arr = t_cast_end + DURACION_MOVIMIENTO_S
                tramos_mom.append((
                    t_cast_end,
                    t_return_end,
                    _make_fn_grupo(evs_imp, t_cast_end, t_arr, t_imp_end, t_return_end, yo_left_cast, t_imp_end),
                ))
        else:
            def _fn_yo_momento(t):
                ii = idx_de_tiempo(t)
                return float(yo_left[ii])
            tramos_mom.append((t_cast_end, t_return_end, _fn_yo_momento))

    def _cubierto_por_momento(t):
        for a, b in momentos_intervals:
            if a <= t <= b:
                return True
        return False

    # 2. Episodios de daño (solo si seguir_dano=True, no cubiertos por momento, política "Yo primero")
    if seguir_dano:
        ultimo_t_ret_ep = -1e9
        for ep in episodios:
            t0 = ep["t_ini"]
            t_ult = ep["t_fin"]
            if _cubierto_por_momento(t0) or _cubierto_por_momento(t_ult):
                continue
            target_x = centroide_eventos(ep["eventos"])
            if target_x is None:
                continue

            i0 = max(0, min(n - 1, idx_de_tiempo(t0)))
            yo_x_ep = None
            for ii in range(i0, min(i0 + 5, n)):
                if yo_interp[ii] is not None:
                    yo_x_ep = float(yo_interp[ii])
                    break
            if yo_x_ep is None:
                yo_x_ep = yo_left[i0] + ANCHO_VENTANA / 2.0

            # Ignorar eventos aislados en extremos laterales irrelevantes cuando yo está lejos
            if (target_x < 70.0 or target_x > GAME_W - 70.0) and abs(target_x - yo_x_ep) > 660.0:
                continue

            dest = calcular_destino(target_x, yo_x_ep, permitir_abandonar_yo=False)
            if dest is None:
                continue
            yo_left_ep = clamp(yo_x_ep - ANCHO_VENTANA / 2.0)
            if abs(dest - yo_left_ep) < 40:
                continue

            t_move_start = max(t0 - ANTICIPACION_S, ultimo_t_ret_ep)
            t_mantener_fin = t_ult + MANTENER_S
            t_return_fin = t_mantener_fin + DURACION_VUELTA_S
            ultimo_t_ret_ep = t_return_fin

            t_arr_ep = t_move_start + DURACION_MOVIMIENTO_S

            def _make_fn_ep(ts, ta, tm, tr, ox, t_dest_x, yl_ep):
                def _dest_dinamico(t_q):
                    ii_q = idx_de_tiempo(t_q)
                    yo_q = yo_interp[ii_q]
                    if yo_q is not None:
                        d_dyn = calcular_destino(t_dest_x, yo_q, permitir_abandonar_yo=False)
                        if d_dyn is not None:
                            return float(d_dyn)
                        return float(clamp(yo_q - ANCHO_VENTANA / 2.0))
                    return float(clamp(t_dest_x - ANCHO_VENTANA / 2.0))

                def fn_ep(t):
                    if t < ta:
                        dur = max(1e-9, ta - ts)
                        return ox + (_dest_dinamico(t) - ox) * smoothstep((t - ts) / dur)
                    if t < tm:
                        return _dest_dinamico(t)
                    dur = max(1e-9, tr - tm)
                    ii_r = idx_de_tiempo(tm)
                    d_end = _dest_dinamico(tm)
                    return d_end + (yo_left[ii_r] - d_end) * smoothstep((t - tm) / dur)
                return fn_ep

            tramos_ep.append((
                t_move_start,
                t_return_fin,
                _make_fn_ep(t_move_start, t_arr_ep, t_mantener_fin, t_return_fin, yo_left_ep, target_x, yo_left_ep),
            ))

    # ── Base en REPOSO: seguimiento ágil con ganancia adaptativa (banda muerta 45 px) ──
    x = [0.0] * n
    x_reposo = ancla_inicial
    for i in range(n):
        yl = yo_left[i]
        diff = abs(yl - x_reposo)
        if diff > BANDA_MUERTA_YO_PX:
            alpha = 0.28 if diff <= 140.0 else min(0.65, 0.28 + (diff - 140.0) / 360.0)
            x_reposo = x_reposo + alpha * (yl - x_reposo)
        x[i] = x_reposo

    # ── Aplicar primero episodios y luego momentos encima (prioridad garantizada) ──
    for lista_tramos in (sorted(tramos_ep, key=lambda tr: tr[0]),
                         sorted(tramos_mom, key=lambda tr: tr[0])):
        for t_ini, t_fin, fn_val in lista_tramos:
            if t_fin <= t_ini:
                continue
            for i in range(n):
                t = tiempos[i]
                if t < t_ini:
                    continue
                if t >= t_fin:
                    break
                x[i] = clamp(fn_val(t))

    # ── Congelar brevemente durante saltos REALES y salir con rampa suave ──
    saltos_frames = set()
    for s in (saltos or []):
        ii = idx_de_tiempo(s)
        for jj in range(max(0, ii - 1), min(n, ii + 3)):
            saltos_frames.add(jj)

    for i in sorted(saltos_frames):
        if 0 < i < n:
            x[i] = x[i - 1]
    for i in sorted(saltos_frames):
        if i + 1 < n and (i + 1) not in saltos_frames:
            x_hold = x[i]
            for off, frac in ((1, 0.25), (2, 0.50), (3, 0.75)):
                k = i + off
                if k < n and k not in saltos_frames:
                    x[k] = x_hold + frac * (x[k] - x_hold)

    # ── Suavizado offline cero-fase ligero (ventana triangular radio 2 = ±0.13 s) ──
    if n >= 5:
        pesos = (1.0, 2.0, 3.0, 2.0, 1.0)
        x_suave = list(x)
        for i in range(n):
            suma = 0.0
            p_tot = 0.0
            for off, w in zip((-2, -1, 0, 1, 2), pesos):
                k = i + off
                if 0 <= k < n:
                    suma += x[k] * w
                    p_tot += w
            if p_tot > 0:
                x_suave[i] = clamp(suma / p_tot)
        x = x_suave

    return [max(0, min(MAX_IZQUIERDA, int(round(v)))) for v in x]


def _es_momento_valido(m_raw):
    try:
        float(m_raw)
        return True
    except (TypeError, ValueError):
        return False


# ------------------------------------------------------------------ Video de depuración
def generar_debug_video(video_path, salida, frames_info, trayectoria, fps, dur):
    salida.mkdir(parents=True, exist_ok=True)
    debug_path = salida / "radar_debug.mp4"
    # Escala de visualización: 960x540.
    disp_w, disp_h = 960, 540
    scale_x = disp_w / GAME_W
    scale_y = disp_h / GAME_H

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(debug_path), fourcc, fps, (disp_w, disp_h))
    if not writer.isOpened():
        # Fallback a ffmpeg pipe.
        writer = None

    # Re-leer frames a escala de display.
    cmd = [
        FFMPEG, "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vf", f"crop={GAME_CROP},scale={disp_w}:{disp_h},fps={fps}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=SUBPROCESS_CREATIONFLAGS,
    )
    frame_bytes = disp_w * disp_h * 3
    i = 0
    n = len(frames_info)
    try:
        while True:
            if proc.stdout is None:
                break
            data = proc.stdout.read(frame_bytes)
            if len(data) < frame_bytes:
                break
            if i >= n:
                break
            frame = np.frombuffer(data, dtype=np.uint8).reshape(disp_h, disp_w, 3)
            bgr = cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
            fi = frames_info[i]
            xw = trayectoria[i] if i < len(trayectoria) else 0
            # Barras.
            for b in fi["barras"]:
                bx = int(b["x"] * scale_x)
                by = int(b["y"] * scale_y)
                bw = int(b["w"] * scale_x)
                bh = int(b["h"] * scale_y)
                color = {"yo": (0, 255, 255), "aliado": (255, 200, 0), "enemigo": (0, 0, 255)}[b["tipo"]]
                x0 = bx - bw // 2
                y0 = by - bh // 2
                cv2.rectangle(bgr, (x0, y0), (x0 + bw, y0 + bh), color, 2)
            # Ventana visible.
            wx = int(xw * scale_x)
            ww = int(ANCHO_VENTANA * scale_x)
            cv2.rectangle(bgr, (wx, 0), (wx + ww, disp_h), (255, 255, 255), 2)
            # Daño: destello.
            if fi["dano"]:
                for d in fi["dano"]:
                    dx = int(d["x"] * scale_x)
                    dy = int(d["y"] * scale_y)
                    cv2.circle(bgr, (dx, dy), 12, (0, 255, 255), -1)
            # Texto.
            estado = "centrado"
            if fi["salto"]:
                estado = "salto"
            elif fi["dano"]:
                estado = "en la accion"
            cv2.putText(bgr, f"t={fi['t']:.2f}s  {estado}", (10, 24),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
            if writer is not None:
                writer.write(bgr)
            i += 1
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        if writer is not None:
            writer.release()


# ------------------------------------------------------------------ Fase 2: helper de trayectoria para render
def _simplificar_rdp_trayectoria(puntos: list[tuple[float, float]], tol_px: float = 18.0) -> list[tuple[float, float]]:
    """Simplifica una trayectoria [(t, x), ...] con Ramer-Douglas-Peucker usando error en píxeles (x).

    Conserva caminatas continuas y paneos suaves sin exigir frames congelados.
    """
    if len(puntos) <= 2:
        return list(puntos)
    t0, x0 = puntos[0]
    t1, x1 = puntos[-1]
    dt = t1 - t0
    max_err = -1.0
    max_idx = -1
    for i in range(1, len(puntos) - 1):
        ti, xi = puntos[i]
        frac = (ti - t0) / dt if dt > 1e-9 else 0.0
        x_interp = x0 + frac * (x1 - x0)
        err = abs(xi - x_interp)
        if err > max_err:
            max_err = err
            max_idx = i
    if max_err > tol_px and max_idx > 0:
        izq = _simplificar_rdp_trayectoria(puntos[:max_idx + 1], tol_px)
        der = _simplificar_rdp_trayectoria(puntos[max_idx:], tol_px)
        return izq[:-1] + der
    return [puntos[0], puntos[-1]]


def obtener_trayectoria_clip(video_path: Path, inicio: float, fin: float, fps: int = 15,
                             momentos_rel=None, seguir_dano=None, usar_cache: bool = True):
    """Analiza el segmento [inicio, fin] del video original leyendo directo por pipe
    (sin recodificar un MP4 intermedio) y devuelve puntos clave [(t_rel, x_izq), ...]
    con t_rel en segundos relativos al inicio del clip."""
    ini = max(0.0, float(inicio))
    dur = max(float(fin) - ini, 0.1)
    sd_eff = bool(RADAR_SEGUIR_DANO if seguir_dano is None else seguir_dano)
    moms_norm = [round(float(m), 2) for m in (momentos_rel or [])]

    try:
        import cache_analisis as _cache_analisis
    except Exception:
        _cache_analisis = None

    clave_rc = None
    if usar_cache and _cache_analisis is not None:
        clave_rc = _cache_analisis.clave_analisis(
            "radar_camara",
            video_path,
            ini,
            ini + dur,
            extra={"fps": int(fps), "seguir_dano": sd_eff, "momentos_rel": moms_norm},
            version=2,
        )
        hit = _cache_analisis.cargar_cache_analisis(clave_rc)
        if isinstance(hit, dict) and isinstance(hit.get("puntos"), list):
            try:
                pts_cache = [
                    (float(item[0]), float(item[1]))
                    for item in hit["puntos"]
                    if isinstance(item, (list, tuple)) and len(item) >= 2
                ]
                return pts_cache
            except (TypeError, ValueError):
                pass

    camino = analizar(
        video_path,
        None,
        int(fps),
        momentos_rel=momentos_rel,
        generar_debug=False,
        seguir_dano=seguir_dano,
        inicio=ini,
        duracion=dur,
        silencioso=True,
    ) or {}
    puntos = []
    for item in camino.get("trayectoria", []):
        t_rel = float(item["t"])
        x = max(0.0, min(float(MAX_IZQUIERDA), float(item["x"])))
        puntos.append((t_rel, x))

    if not puntos:
        if usar_cache and _cache_analisis is not None and clave_rc is not None:
            _cache_analisis.guardar_cache_analisis(clave_rc, {"puntos": []})
        return []
    puntos.sort(key=lambda p: p[0])

    # Simplificar con RDP (tolerancia inicial 14 px, tope de 36 puntos para FFmpeg)
    MAX_PUNTOS = 36
    tol = 14.0
    clave = _simplificar_rdp_trayectoria(puntos, tol_px=tol)
    while len(clave) > MAX_PUNTOS and tol < 120.0:
        tol += 8.0
        clave = _simplificar_rdp_trayectoria(puntos, tol_px=tol)
    if len(clave) > MAX_PUNTOS:
        paso = max(1, (len(clave) - 1) // (MAX_PUNTOS - 1))
        reducida = [clave[0]]
        i = paso
        while i < len(clave) - 1:
            reducida.append(clave[i])
            i += paso
        if reducida[-1] != clave[-1]:
            reducida.append(clave[-1])
        clave = reducida
    if usar_cache and _cache_analisis is not None and clave_rc is not None:
        _cache_analisis.guardar_cache_analisis(
            clave_rc,
            {"puntos": [[round(float(t), 3), round(float(x), 2)] for t, x in clave]},
        )
    return clave


def trayectoria_a_expresion_ffmpeg(puntos):
    """Convierte puntos clave [(t, x), ...] en expresión FFmpeg para crop x."""
    if not puntos or len(puntos) < 2:
        return "454"
    pts = sorted((float(t), float(x)) for t, x in puntos)
    # deduplicar tiempos
    dedup = []
    for t, x in pts:
        if dedup and abs(t - dedup[-1][0]) < 1e-9:
            dedup[-1] = (t, x)
        else:
            dedup.append((t, x))
    pts = dedup
    if len(pts) < 2:
        return "454"
    def r3(v):
        return f"{round(float(v), 3):.3f}"
    def r1(v):
        return f"{round(float(v), 1):.1f}"
    expr = r1(pts[-1][1])
    for i in range(len(pts) - 2, -1, -1):
        t0, x0 = pts[i]
        t1, x1 = pts[i + 1]
        dt = t1 - t0
        if dt < 0.05:
            # transición demasiado corta: paso directo (sin rampa)
            seg = r1(x1)
        else:
            uexpr = f"min(1,max(0,(t-{r3(t0)})/{r3(dt)}))"
            ease = f"({uexpr})*({uexpr})*(3-2*({uexpr}))"
            seg = f"{r1(x0)}+({r1(x1)}-{r1(x0)})*{ease}"
        expr = f"if(lt(t,{r3(t1)}),{seg},{expr})"
    expr = f"min({MAX_IZQUIERDA},max(0,{expr}))"
    return expr


# ------------------------------------------------------------------ CLI
def main():
    parser = argparse.ArgumentParser(description="Radar de cámara para clips de LoL")
    parser.add_argument("video", help="Clip de video original")
    parser.add_argument("--salida", required=True, help="Carpeta de salida")
    parser.add_argument("--fps", type=int, default=FPS_ANALISIS_DEF, help="FPS de análisis")
    parser.add_argument("--calibrar", action="store_true", help="Modo calibración (histogramas)")
    args = parser.parse_args()

    video_path = Path(args.video)
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)

    if args.calibrar:
        calibrar(video_path, args.fps, salida)
        return

    analizar(video_path, salida, args.fps)


if __name__ == "__main__":
    main()
