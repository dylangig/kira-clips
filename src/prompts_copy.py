"""prompts_copy.py — Fuente única de verdad para prompts de copy gamer, reglas de micro-CTA y listas negras."""

from __future__ import annotations

import json
import re
from typing import Any

MAX_CHARS_GANCHO = 34
MAX_CHARS_CTA = 34
MAX_CHARS_CTA_DEBATE = 34
MAX_CHARS_TITULO_CORTO = 50
MAX_CHARS_TITULO_YT = 58

ARQUETIPOS_GAMER = ("IMPACTO", "DEBATE", "CLUTCH", "LECTURA", "REACCION")

BLOQUE_ARQUETIPOS = (
    "- IMPACTO: resultado visual en 4-6 pal (multikill, combo, ace, tiro limpio).\n"
    "- DEBATE: postura picante/choque (polémica, matchup duro, riesgo).\n"
    "- CLUTCH: tensión/remontada (poca vida, desventaja, robo, último seg).\n"
    "- LECTURA: macro, timing o castigo rival, sin pedantería.\n"
    "- REACCION: solo risa/susto/fail/tilteo/gracia en voz (kill limpia: usar otro)."
)

REGLA_MICRO_CTA = (
    "4-6 palabras, máx 34 chars: pregunta 2ª voseo al viewer variando ángulos "
    "(culpa/decisión, elo, timing, balance, mérito vs error) según estilo canal; "
    "en REACCION, identificación. "
    "No genéricos ('suscribite', 'seguime para más', 'dejá tu like', 'comentá qué pensás') ni encuestas ('1 o 2', 'A o B', 'Nota del 1 al 10')."
)

REGLA_JERGA_GANCHO = (
    "Voz streamer rioplatense (1ª jugada, 2ª voseo; kill/solokill/doble/triple/ace/teamfight/clutch/tradeo/backear/pelearla; "
    "sin 3ª deportiva ni baja/doble baja/eliminación/asesinato/intercambio/retroceder). Tensión/intriga, no plano."
)

REGLA_ANTIALUCINACION = (
    "Solo hechos reales: sin voz/datos NO inventes 1v2/1v3, vida (20 de vida/1 HP), kills, personajes, elos ni habilidades."
)

REGLA_ANTICORPORATIVO = (
    "Sin marketing ('¿Vale la pena...?', 'Descubrí cómo...', 'En este video verás...', 'El secreto para...') ni clichés ('No vas a creer', 'épico', 'bestial')."
)

CONECTORES_FINALES_PREGUNTA = frozenset({
    "o", "y", "e", "u", "de", "del", "a", "en", "que", "con",
    "por", "para", "la", "el", "si", "ni", "al",
})

FRASES_CORPORATIVAS_PROHIBIDAS = (
    "vale la pena",
    "descubrí cómo",
    "descubri como",
    "en este video verás",
    "en este video veras",
    "el secreto para",
)

CLICHES_COPY_PROHIBIDOS = (
    "no vas a creer",
    "increíble jugada",
    "increible jugada",
    "en el clip se escucha",
    "jugada destacada con",
    "ejecución limpia y sin errores",
    "asi se gana la partida",
    "así se gana la partida",
)

CTAS_ENCUESTA_PROHIBIDOS = (
    "1 o 2",
    "a o b",
    "a, b o c",
    "nota del 1 al 10",
    "votá abajo",
    "vota abajo",
    "comentá abajo",
    "comenta abajo",
    "lo peleabas o te ibas",
)

CTAS_GENERICOS_PROHIBIDOS = (
    "suscribite",
    "seguime para",
    "dejá tu like",
    "deja tu like",
    "comentá qué pensás",
    "comenta que pensas",
)

CTAS_PROHIBIDOS = (
    CTAS_ENCUESTA_PROHIBIDOS
    + CTAS_GENERICOS_PROHIBIDOS
    + FRASES_CORPORATIVAS_PROHIBIDAS
)

_MAPA_PERFILES_COPY: dict[str, dict[str, str]] = {
    "lol": {"id": "lol", "nombre": "League of Legends", "sufijo_yt": "LoL", "entidad": "campeón"},
    "valorant": {"id": "valorant", "nombre": "Valorant", "sufijo_yt": "Valorant", "entidad": "agente"},
    "tft": {"id": "tft", "nombre": "TFT", "sufijo_yt": "TFT", "entidad": "unidad"},
    "generico": {"id": "generico", "nombre": "", "sufijo_yt": "", "entidad": "personaje"},
}
_PERFIL_NEUTRO = {"id": "", "nombre": "", "sufijo_yt": "", "entidad": "personaje"}


def es_frase_prohibida_copy(texto: Any) -> bool:
    low = str(texto or "").lower()
    if not low:
        return False
    return any(p in low for p in CLICHES_COPY_PROHIBIDOS) or any(p in low for p in FRASES_CORPORATIVAS_PROHIBIDAS)


def es_cta_prohibido(texto: Any) -> bool:
    low = str(texto or "").lower()
    if not low:
        return False
    return any(p in low for p in CTAS_PROHIBIDOS)


def recortar_overlay(texto: Any, max_len: int = MAX_CHARS_GANCHO) -> str:
    """Limpia hashtags, comillas, numeración y emojis; recorta por palabra a <= max_len.

    Para preguntas (empiezan con '¿' o terminan en '?'), evita dejar conectores/preposiciones
    colgantes al final, cierra con '?' dentro de max_len y devuelve '' si queda truncada
    (< 10 chars totales o < 3 palabras).
    """
    s = re.sub(r"#\S+", "", str(texto or ""))
    s = s.replace("\r", " ").replace("\n", " ").strip().strip("\"'«»“”‘’")
    s = re.sub(r"^\s*(?:\d+[\.\)\-:]\s+|[-*•]\s+)", "", s)
    s = "".join(ch for ch in s if ord(ch) < 0x1F000 and not (0x2300 <= ord(ch) <= 0x2BFF))
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""

    es_pregunta = s.startswith("¿") or s.endswith("?")
    if es_pregunta:
        if len(s) <= max_len and s.endswith("?"):
            return s
        s_orig = s
        fue_truncada = len(s) > max_len
        if fue_truncada:
            limite = max(1, max_len - 1)
            corte = s[:limite]
            idx = corte.rfind(" ")
            s = corte[:idx] if idx >= 6 else corte
        s = s.rstrip(" ,;:-?!.¿¡").strip()
        if fue_truncada:
            idx_o_s = s.lower().rfind(" o ")
            idx_o_orig = s_orig.lower().rfind(" o ")
            if idx_o_s != -1 and idx_o_orig != -1:
                rama_s = s[idx_o_s + 3 :].strip()
                rama_orig = s_orig[idx_o_orig + 3 :].rstrip("?!. ").strip()
                if len(rama_s) < len(rama_orig):
                    s = s[:idx_o_s].rstrip(" ,;:-").strip()
        palabras = s.split()
        while palabras:
            ult = palabras[-1].lower().strip("¿¡?!.,;:-")
            if ult in CONECTORES_FINALES_PREGUNTA:
                palabras.pop()
            else:
                break
        s = " ".join(palabras).rstrip(" ,;:-").strip()
        cuerpo_limpio = s.lstrip("¿¡ ").strip()
        if len(cuerpo_limpio) < 8 or len(cuerpo_limpio.split()) < 3:
            return ""
        if not s.startswith("¿") and len(s) + 2 <= max_len:
            res = f"¿{s}?"
        else:
            res = f"{s}?"
        if len(res) > max_len:
            return ""
        if len(res.strip("¿? ")) < 10 or len(res.strip("¿? ").split()) < 3:
            return ""
        return res

    if len(s) > max_len:
        corte = s[:max_len]
        idx = corte.rfind(" ")
        s = corte[:idx].rstrip(" ,;:-") if idx >= 10 else corte.rstrip(" ,;:-")
    return s


def _normalizar_pid(raw: Any) -> str:
    if isinstance(raw, dict):
        raw = raw.get("id") or raw.get("perfil_juego") or ""
    try:
        import perfiles_juego as _pj
        return _pj.normalizar_perfil_juego(raw)
    except Exception:
        s = str(raw or "").strip().lower()
        if s in ("valorant", "val"):
            return "valorant"
        if s in ("tft", "teamfight", "teamfight tactics", "teamfight_tactics"):
            return "tft"
        if s in ("generico", "genérico", "otro", "other", "general", "fps", "cualquiera"):
            return "generico"
        return "lol"


def resolver_etiqueta_perfil(perfil_juego: Any = None, config: dict | None = None) -> dict[str, str]:
    """Devuelve metadatos de perfil para prompts. Si ambos son None, retorna neutro/agnóstico."""
    raw = perfil_juego
    if raw is None and isinstance(config, dict):
        raw = config.get("perfil_juego")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return dict(_PERFIL_NEUTRO)
    pid = _normalizar_pid(raw)
    return dict(_MAPA_PERFILES_COPY.get(pid, _PERFIL_NEUTRO))


def sufijo_youtube_perfil(perfil_juego: Any = None, config: dict | None = None) -> str:
    """Devuelve sufijo YT ('LoL', 'Valorant', 'TFT' o ''). Si no se pasa perfil, lee perfil activo."""
    raw = perfil_juego
    if raw is None and isinstance(config, dict):
        raw = config.get("perfil_juego")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        try:
            import perfiles_juego as _pj
            raw = _pj.obtener_perfil_juego(config).get("id")
        except Exception:
            raw = "lol"
    pid = _normalizar_pid(raw)
    return _MAPA_PERFILES_COPY.get(pid, _PERFIL_NEUTRO)["sufijo_yt"]


def _linea_juego(perfil_juego: Any = None) -> str:
    etq = resolver_etiqueta_perfil(perfil_juego)
    return f"Juego: {etq['nombre']}.\n" if etq["nombre"] else ""


def construir_prompt_opciones_copy(
    historial_bloque: str = "",
    estilo_bloque: str = "",
    perfil_juego: Any = None,
) -> str:
    """Prompt para generar 3 opciones en JSON (enfoque, titulo_yt, gancho_tiktok, descripcion_corta, cta_debate)."""
    prompt = (
        "Streamer gamer (TikTok/Shorts). "
        + _linea_juego(perfil_juego)
        + "SOLO JSON array (3 obj): enfoque, titulo_yt, gancho_tiktok, descripcion_corta, cta_debate.\n"
        'Enfoques: "Curiosidad / Pregunta", "Tryhard / Jugada", "Humor / Reacción". Variá arquetipo:\n'
        + BLOQUE_ARQUETIPOS
        + "\n"
        "titulo_yt<=58 (personaje máx 1x); gancho_tiktok!=titulo_yt (4-6 pal, <=34); descripcion_corta<=60 en 1ª o \"\"; "
        f"cta_debate: {REGLA_MICRO_CTA}\n"
        f"{REGLA_JERGA_GANCHO} {REGLA_ANTIALUCINACION} {REGLA_ANTICORPORATIVO} Sin emojis/hashtags/URLs."
    )
    if historial_bloque:
        prompt += "\n" + historial_bloque.lstrip("\n")
    if estilo_bloque:
        prompt += "\n\n" + estilo_bloque.lstrip("\n")
    return prompt


def construir_prompt_lote_jugadas(
    resumen_jugadas: list[dict[str, Any]],
    perfil_juego: Any = None,
    estilo_bloque: str = "",
) -> str:
    """Prompt en lote para enriquecer múltiples jugadas (incluye cta_cierre opcional y estilo del canal)."""
    bloque_est = (
        f"\nEstilo del canal (adoptar tono y voseo, NO copiar literal):\n{estilo_bloque.strip()}\n"
        if estilo_bloque and str(estilo_bloque).strip()
        else ""
    )
    return (
        "Sos streamer gamer (TikTok/Shorts). "
        + _linea_juego(perfil_juego)
        + "Variá arquetipos y aperturas en el lote:\n"
        + BLOQUE_ARQUETIPOS
        + "\n"
        "Por clip: titulo_corto<=50, descripcion (1 oración 1ª, nunca 'Detectado por...'), "
        "ganchos (3x 4-6 pal, <=34, tildes/¿/¡), "
        f"cta_cierre ({REGLA_MICRO_CTA}).\n"
        f"{REGLA_JERGA_GANCHO} {REGLA_ANTIALUCINACION} {REGLA_ANTICORPORATIVO} Sin emojis/hashtags.\n"
        'JSON array: [{"id":0,"titulo_corto":"...","descripcion":"...","ganchos":["...","...","..."],"cta_cierre":"..."}]\n'
        + bloque_est
        + f"Jugadas:\n{json.dumps(resumen_jugadas, ensure_ascii=False)}"
    )


def construir_prompt_vision_v3(
    n_cuadros: int,
    dur_win_s: float,
    ctx_entidad: str,
    tipo_ev: str,
    victimas: list[str] | None,
    rel_ini_ev: float,
    rel_fin_ev: float,
    dialogo_txt: str = "",
    estilo_canal_txt: str = "",
    perfil_juego: Any = None,
) -> str:
    """Prompt Vision V3 manteniendo exactamente las 7 claves JSON."""
    riv = f" | Rivales={', '.join(victimas[:3])}" if victimas else ""
    voz = f"\nVoz: {dialogo_txt}" if dialogo_txt else ""
    return (
        "Streamer gamer (TikTok/Shorts). "
        + _linea_juego(perfil_juego)
        + f"Grilla: {n_cuadros} cuadros #0..#{n_cuadros - 1} cada 2s (+0s..+{dur_win_s:.0f}s).\n"
        + f"Ctx: {ctx_entidad}Evento={tipo_ev}{riv} | Acción +{rel_ini_ev}s..+{rel_fin_ev}s."
        + voz
        + estilo_canal_txt
        + " Elegí 1 arquetipo:\n"
        + BLOQUE_ARQUETIPOS
        + "\nSOLO JSON: frame_inicio (int, engage), frame_fin (int, cierre), "
        "score_visual (1-10: 8.5-10 clutch/multi/robo, 6.5-8.4 buena, 1-6 rutinaria), "
        f"gancho_real (4-6 pal, <=34, ¿/¡), cta_cierre ({REGLA_MICRO_CTA}), titulo_corto<=50, descripcion (1 oración).\n"
        f"{REGLA_JERGA_GANCHO} {REGLA_ANTIALUCINACION} {REGLA_ANTICORPORATIVO} Sin emojis/hashtags.\n"
        'JSON: {"frame_inicio":0,"frame_fin":'
        + str(n_cuadros - 1)
        + ',"score_visual":7.5,"gancho_real":"...","cta_cierre":"...","titulo_corto":"...","descripcion":"..."}'
    )


PLANTILLA_PROMPT_GANCHOS = (
    "Streamer gamer (TikTok/Shorts).\n"
    'Ctx: "{contexto}". ' + REGLA_ANTIALUCINACION + "\n"
    "Variá arquetipos ({cantidad} opc):\n"
    + BLOQUE_ARQUETIPOS
    + "\n"
    + REGLA_JERGA_GANCHO
    + " "
    + REGLA_ANTICORPORATIVO
    + "\n4-6 pal, <=34 chars, cierre .!?, tildes/¿/¡. Sin emojis/hashtags/comillas/números. 1/línea.\n"
)


def construir_prompt_ganchos(contexto: str, cantidad: int = 3, perfil_juego: Any = None) -> str:
    return _linea_juego(perfil_juego) + PLANTILLA_PROMPT_GANCHOS.format(
        contexto=contexto or "jugada de gaming",
        cantidad=max(1, int(cantidad or 1)),
    )


def construir_prompt_ideas_cta(
    contexto: str,
    cantidad: int = 3,
    campeon: str = "",
    evento: str = "",
    ejemplos_cta_ref: str = "",
    bloque_estilo_cta: str = "",
    semilla: int = 0,
    perfil_juego: Any = None,
) -> str:
    etq = resolver_etiqueta_perfil(perfil_juego)
    lbl_ent = etq["entidad"].capitalize() if etq["nombre"] else "Personaje"
    return (
        "Streamer gamer (TikTok/Shorts). "
        + _linea_juego(perfil_juego)
        + f"Generá {cantidad} micro-CTAs (9:16). Ctx: {contexto or 'jugada'}"
        + (f" | {lbl_ent}: {campeon}" if campeon else "")
        + (f" | Ev: {evento}" if evento else "")
        + f"\nCTA: {REGLA_MICRO_CTA}\n"
        + (f"Ref (no copiar): {ejemplos_cta_ref}.\n" if ejemplos_cta_ref else "")
        + (f"Estilo:\n{bloque_estilo_cta}\n" if bloque_estilo_cta else "")
        + f"Variá. {REGLA_ANTIALUCINACION} {REGLA_ANTICORPORATIVO} Tildes/¿/¡; sin emojis/hashtags/comillas/números. 1/línea. Semilla: {semilla}\nOpciones:"
    )


def construir_prompt_destilar_estilo(
    resumen_titulos: list[str],
    perfil_juego: Any = None,
) -> str:
    """Prompt para destilar ganchos, CTAs y textos de miniatura desde referentes."""
    return (
        "Estratega gamer (TikTok/Shorts/YT), español LATAM. "
        + _linea_juego(perfil_juego)
        + "Títulos de referencia (ignorá IRL/drama/no-gaming):\n"
        + "\n".join(resumen_titulos[:60])
        + "\n\nVariedad entre los 5 arquetipos:\n"
        + BLOQUE_ARQUETIPOS
        + "\n"
        "1. `ganchos`: 30 (4-6 pal, <=34 chars, tildes/¿/¡, sin emojis).\n"
        f"2. `ctas`: 30 ({REGLA_MICRO_CTA}).\n"
        "3. `miniaturas`: 20 portada YT en MAYÚSCULAS (2-3 pal, <=22 chars, sin emojis).\n"
        f"{REGLA_JERGA_GANCHO} {REGLA_ANTICORPORATIVO}\n"
        'SOLO JSON: {"ganchos":["..."],"ctas":["..."],"miniaturas":["..."]}'
    )
