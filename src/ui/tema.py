"""ui/tema.py — Paleta de colores y componentes reutilizables de la GUI."""

import colorsys
import re
import sys

import flet as ft

# ------------------------------------------------------------------ Paleta (Klyp — Deep Indigo)
BG = "#0A0A0F"
SURFACE = "#111118"
SURFACE_ALT = "#181821"
CONSOLA_BG = "#07070B"
BORDER = "#25252F"
ACCENT = "#5B5BD6"
ACCENT_HOVER = "#6C6CE0"
ACCENT_SOFT = "#B1A9FF"
PRIMARY_BTN_BG = "#5B5BD6"
PRIMARY_BTN_TEXT = "#FFFFFF"
GOLD = ACCENT  # Alias retrocompatible usado en todas las vistas
CYAN = "#9D9DAD"
TEXT = "#EDEDF2"
MUTED = "#9D9DAD"
GREEN = "#4CC38A"
RED = "#F2555A"
AMBER = "#E8A33D"


def _resolver_page(page=None):
    """Obtiene la instancia activa de ft.Page si no se pasó explícitamente."""
    if page is not None:
        return page
    p = globals().get("PAGE") or globals().get("_PAGE")
    if p is not None:
        return p
    for mod_name in ("gui", "__main__"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            p = getattr(mod, "PAGE", None) or getattr(mod, "_PAGE", None)
            if p is not None:
                return p
    return None


# ------------------------------------------------------------------ Componentes
def campo(label: str, **kwargs) -> ft.TextField:
    normal = ft.OutlineInputBorder(border_radius=10, side=ft.BorderSide(1, BORDER))
    enfocado = ft.OutlineInputBorder(border_radius=10, side=ft.BorderSide(1.5, GOLD))
    return ft.TextField(
        label=label,
        dense=True,
        height=40,
        filled=True,
        fill_color=SURFACE_ALT,
        border={ft.ControlState.DEFAULT: normal, ft.ControlState.FOCUSED: enfocado},
        text_size=13,
        label_style=ft.TextStyle(size=12, color=MUTED),
        content_padding=ft.Padding.symmetric(horizontal=14, vertical=8),
        **kwargs,
    )


def boton(texto: str, icono=None, primario: bool = False, **kwargs) -> ft.Button:
    icon_col = kwargs.pop("icon_color", PRIMARY_BTN_TEXT if primario else MUTED)
    return ft.Button(
        content=texto,
        icon=icono,
        icon_color=icon_col,
        bgcolor=PRIMARY_BTN_BG if primario else SURFACE_ALT,
        color=PRIMARY_BTN_TEXT if primario else TEXT,
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=10),
            side=None if primario else ft.BorderSide(1, BORDER),
            elevation=0,
            padding=ft.Padding.symmetric(horizontal=16, vertical=11),
        ),
        **kwargs,
    )


def tarjeta(*contenido: ft.Control, padding: int = 18, max_width: int | None = None) -> ft.Container:
    return ft.Container(
        bgcolor=SURFACE,
        border=ft.Border.all(1, BORDER),
        border_radius=14,
        padding=padding,
        max_width=max_width,
        content=ft.Column(list(contenido), spacing=12, tight=True),
    )


def badge_estado(texto: str, color: str, icono=None) -> ft.Container:
    items: list[ft.Control] = []
    if icono is not None:
        items.append(ft.Icon(icono, size=16, color=color))
    items.append(ft.Text(texto, size=11, weight=ft.FontWeight.W_600, color=color))
    return ft.Container(
        bgcolor=ft.Colors.with_opacity(0.14, color),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.32, color)),
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        content=ft.Row(items, spacing=5, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )


def titulo_seccion(texto: str, icono=None) -> ft.Row:
    controles: list[ft.Control] = []
    if icono is not None:
        controles.append(ft.Icon(icono, size=17, color=GOLD))
    controles.append(ft.Text(texto, size=14, weight=ft.FontWeight.BOLD, color=TEXT))
    return ft.Row(controles, spacing=8)


def subtitulo(texto: str) -> ft.Text:
    return ft.Text(texto, size=11.5, color=MUTED)


def abrir_dialogo(dlg, page=None) -> None:
    """Abre un AlertDialog o SnackBar compatible con Flet 0.80+."""
    page = _resolver_page(page)
    if page is None or dlg is None:
        return
    # 1) Flet 0.80+: page.show_dialog(dlg)
    show_fn = getattr(page, "show_dialog", None)
    if callable(show_fn):
        try:
            show_fn(dlg)
            try:
                page.update()
            except Exception:
                pass
            return
        except Exception:
            pass
    # 2) Fallback universal vía page.overlay
    try:
        if hasattr(page, "overlay") and dlg not in page.overlay:
            page.overlay.append(dlg)
        dlg.open = True
        page.update()
    except Exception:
        pass


def cerrar_dialogo(dlg=None, page=None) -> None:
    """Cierra un AlertDialog compatible con Flet 0.80+."""
    page = _resolver_page(page)
    if dlg is not None:
        try:
            dlg.open = False
        except Exception:
            pass
    if page is None:
        return
    for fn_name in ("pop_dialog", "close_dialog"):
        fn = getattr(page, fn_name, None)
        if callable(fn):
            try:
                fn()
                break
            except Exception:
                pass
    else:
        close_fn = getattr(page, "close", None)
        if callable(close_fn) and dlg is not None:
            try:
                close_fn(dlg)
            except Exception:
                pass
    try:
        if dlg is not None and hasattr(page, "overlay") and dlg in page.overlay:
            page.overlay.remove(dlg)
    except Exception:
        pass
    try:
        page.update()
    except Exception:
        pass


def mostrar_toast(mensaje, tipo="ok", page=None) -> None:
    """Muestra un SnackBar global (3 s). Verde/dorado para éxito, rojo para error."""
    page = _resolver_page(page)
    if page is None:
        return None
    tipo_norm = str(tipo or "ok").strip().lower()
    es_error = tipo_norm in ("error", "err", "danger", "fail", "fallo")
    bgcolor = RED if es_error else GREEN
    try:
        snack = ft.SnackBar(
            ft.Text(str(mensaje)),
            bgcolor=bgcolor,
            duration=3000,
        )
        abrir_dialogo(snack, page)
        return snack
    except Exception:
        return None


_RE_HEX_COLOR = re.compile(r"^#?([0-9A-Fa-f]{6})$")

_MATRIZ_PALETA_TONOS = (
    # 10 matices base (grados H en HSV): rojo, naranja, ambar, amarillo, lima, verde, cian, azul, violeta, magenta
    0, 26, 44, 56, 86, 136, 186, 214, 268, 318,
)
_NIVELES_PALETA_SV = (
    (0.32, 1.00),  # pastel claro
    (0.62, 1.00),  # vivo claro
    (0.92, 1.00),  # vibrante
    (0.95, 0.78),  # medio profundo
    (0.92, 0.50),  # oscuro intenso
)
_NEUTROS_PALETA = (
    "#FFFFFF", "#E5E7EB", "#CBD5E1", "#94A3B8", "#64748B",
    "#475569", "#334155", "#1E293B", "#0F172A", "#000000",
)


def _normalizar_hex_color(raw: str | None, fallback: str = "#FFD400") -> str:
    txt = str(raw or "").strip()
    m = _RE_HEX_COLOR.match(txt)
    if m:
        return f"#{m.group(1).upper()}"
    return fallback.upper()


def _hsv_a_hex(h_deg: float, s_pct: float, v_pct: float) -> str:
    r, g, b = colorsys.hsv_to_rgb(
        (float(h_deg) % 360.0) / 360.0,
        min(max(float(s_pct) / 100.0, 0.0), 1.0),
        min(max(float(v_pct) / 100.0, 0.0), 1.0),
    )
    return f"#{int(round(r * 255)):02X}{int(round(g * 255)):02X}{int(round(b * 255)):02X}"


def _hex_a_hsv(hex_col: str) -> tuple[float, float, float]:
    hx = _normalizar_hex_color(hex_col, "#FFD400").lstrip("#")
    r = int(hx[0:2], 16) / 255.0
    g = int(hx[2:4], 16) / 255.0
    b = int(hx[4:6], 16) / 255.0
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return round(h * 360.0, 1), round(s * 100.0, 1), round(v * 100.0, 1)


def abrir_selector_color_completo(
    page,
    color_inicial: str,
    on_seleccionar,
    *,
    titulo: str = "Elegir color",
    permitir_auto: bool = False,
) -> None:
    """Abre un dialogo con paleta completa (~60 tonos), sliders HSV y campo #HEX editable."""
    page = _resolver_page(page)
    hex_ini = _normalizar_hex_color(
        None if str(color_inicial or "").strip().lower() == "auto" else color_inicial,
        fallback="#FFD400",
    )
    h0, s0, v0 = _hex_a_hsv(hex_ini)
    estado_sel = {"hex": hex_ini}

    preview_box = ft.Container(
        width=64,
        height=40,
        bgcolor=hex_ini,
        border_radius=8,
        border=ft.Border.all(1.5, BORDER),
    )
    txt_hex = ft.TextField(
        label="Código #HEX",
        value=hex_ini,
        max_length=7,
        width=130,
        dense=True,
        filled=True,
        fill_color=SURFACE_ALT,
        border_color=BORDER,
        focused_border_color=GOLD,
        text_size=13,
        label_style=ft.TextStyle(size=11, color=MUTED),
    )
    lbl_hsv = ft.Text(f"H {int(round(h0))}° · S {int(round(s0))}% · V {int(round(v0))}%", size=11, color=MUTED)

    sl_h = ft.Slider(min=0, max=360, divisions=360, value=h0, label="{value}°", active_color=GOLD, inactive_color=BORDER, thumb_color=GOLD, expand=True)
    sl_s = ft.Slider(min=0, max=100, divisions=100, value=s0, label="{value}%", active_color=GOLD, inactive_color=BORDER, thumb_color=GOLD, expand=True)
    sl_v = ft.Slider(min=0, max=100, divisions=100, value=v0, label="{value}%", active_color=GOLD, inactive_color=BORDER, thumb_color=GOLD, expand=True)

    swatches_ref: dict[str, ft.Container] = {}

    def _refrescar_ui_color(hx: str, actualizar_sliders: bool = False, actualizar_txt: bool = True) -> None:
        hx_ok = _normalizar_hex_color(hx, estado_sel["hex"])
        estado_sel["hex"] = hx_ok
        preview_box.bgcolor = hx_ok
        if actualizar_txt:
            txt_hex.value = hx_ok
        h_v, s_v, v_v = _hex_a_hsv(hx_ok)
        if actualizar_sliders:
            sl_h.value = h_v
            sl_s.value = s_v
            sl_v.value = v_v
        lbl_hsv.value = f"H {int(round(h_v))}° · S {int(round(s_v))}% · V {int(round(v_v))}%"
        for k_hx, cont in swatches_ref.items():
            sel = k_hx == hx_ok
            cont.border = ft.Border.all(2.5 if sel else 1, TEXT if sel else BORDER)
        if page is not None:
            try:
                page.update()
            except Exception:
                pass

    def _on_slider(_e=None) -> None:
        hx_n = _hsv_a_hex(sl_h.value or 0.0, sl_s.value or 0.0, sl_v.value or 0.0)
        _refrescar_ui_color(hx_n, actualizar_sliders=False, actualizar_txt=True)

    def _on_hex_change(_e=None) -> None:
        raw_t = str(txt_hex.value or "").strip()
        if _RE_HEX_COLOR.match(raw_t):
            hx_n = _normalizar_hex_color(raw_t)
            _refrescar_ui_color(hx_n, actualizar_sliders=True, actualizar_txt=False)

    sl_h.on_change = _on_slider
    sl_s.on_change = _on_slider
    sl_v.on_change = _on_slider
    txt_hex.on_change = _on_hex_change

    def _crear_swatch(hx_sw: str) -> ft.Container:
        hx_u = hx_sw.upper()
        c = ft.Container(
            width=26,
            height=22,
            bgcolor=hx_u,
            border_radius=5,
            border=ft.Border.all(2.5 if hx_u == hex_ini else 1, TEXT if hx_u == hex_ini else BORDER),
            ink=True,
            tooltip=hx_u,
            on_click=lambda _e, val=hx_u: _refrescar_ui_color(val, actualizar_sliders=True, actualizar_txt=True),
        )
        swatches_ref[hx_u] = c
        return c

    filas_grilla: list[ft.Control] = []
    for s_f, v_f in _NIVELES_PALETA_SV:
        filas_grilla.append(
            ft.Row(
                [_crear_swatch(_hsv_a_hex(h_deg, s_f * 100.0, v_f * 100.0)) for h_deg in _MATRIZ_PALETA_TONOS],
                spacing=5,
                tight=True,
            )
        )
    filas_grilla.append(ft.Container(height=2))
    filas_grilla.append(ft.Row([_crear_swatch(hx_n) for hx_n in _NEUTROS_PALETA], spacing=5, tight=True))

    dlg_ref: dict[str, object] = {}

    def _aplicar(_e=None) -> None:
        raw_t = str(txt_hex.value or "").strip()
        hx_fin = _normalizar_hex_color(raw_t) if _RE_HEX_COLOR.match(raw_t) else estado_sel["hex"]
        cerrar_dialogo(dlg_ref.get("dlg"), page=page)
        if callable(on_seleccionar):
            on_seleccionar(hx_fin)

    def _elegir_auto(_e=None) -> None:
        cerrar_dialogo(dlg_ref.get("dlg"), page=page)
        if callable(on_seleccionar):
            on_seleccionar("auto")

    acciones: list[ft.Control] = []
    if permitir_auto:
        acciones.append(ft.TextButton(content="Automático", on_click=_elegir_auto))
    acciones.append(ft.TextButton(content="Cancelar", on_click=lambda _e: cerrar_dialogo(dlg_ref.get("dlg"), page=page)))
    acciones.append(boton("Aplicar", icono=ft.Icons.CHECK, primario=True, on_click=_aplicar))

    dlg = ft.AlertDialog(
        modal=False,
        bgcolor=SURFACE,
        title=ft.Row(
            [ft.Icon(ft.Icons.PALETTE_OUTLINED, size=18, color=GOLD), ft.Text(titulo, size=15, weight=ft.FontWeight.BOLD, color=TEXT)],
            spacing=8,
            tight=True,
        ),
        content=ft.Container(
            width=336,
            content=ft.Column(
                [
                    ft.Row(
                        [preview_box, txt_hex, ft.Container(content=lbl_hsv, expand=True, alignment=ft.Alignment.CENTER_RIGHT)],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Column(filas_grilla, spacing=5, tight=True),
                    ft.Divider(height=6, color=BORDER),
                    ft.Row([ft.Text("Matiz", size=11, color=MUTED, width=64), sl_h], spacing=4),
                    ft.Row([ft.Text("Saturación", size=11, color=MUTED, width=64), sl_s], spacing=4),
                    ft.Row([ft.Text("Brillo", size=11, color=MUTED, width=64), sl_v], spacing=4),
                ],
                spacing=8,
                tight=True,
            ),
        ),
        actions=acciones,
        actions_alignment=ft.MainAxisAlignment.END,
    )
    dlg_ref["dlg"] = dlg
    abrir_dialogo(dlg, page=page)


__all__ = [
    "BG",
    "SURFACE",
    "SURFACE_ALT",
    "CONSOLA_BG",
    "BORDER",
    "GOLD",
    "CYAN",
    "TEXT",
    "MUTED",
    "GREEN",
    "RED",
    "AMBER",
    "campo",
    "boton",
    "tarjeta",
    "badge_estado",
    "titulo_seccion",
    "subtitulo",
    "abrir_dialogo",
    "cerrar_dialogo",
    "abrir_selector_color_completo",
    "mostrar_toast",
]
