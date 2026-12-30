"""ui/estadisticas.py — Vista Estadísticas (dashboard Hextech de métricas YouTube y TikTok Analytics)."""

from pathlib import Path
import threading
import time

import flet as ft

try:
    import banco_estilo as _banco_estilo
except Exception:
    _banco_estilo = None

try:
    import analytics_csv as _analytics
except Exception:
    _analytics = None

from ui.tema import (
    ACCENT_SOFT,
    AMBER,
    BORDER,
    CYAN,
    GOLD,
    GREEN,
    MUTED,
    RED,
    SURFACE,
    SURFACE_ALT,
    TEXT,
    abrir_dialogo,
    boton,
    cerrar_dialogo,
    titulo_seccion,
)

TIKTOK_ANALYTICS_URL = "https://www.tiktok.com/tiktokstudio/analytics"


def construir_vista_estadisticas(
    page,
    publicador,
    cargar_registro_fn,
    dispatch_ui_fn,
    abrir_url_fn,
    analytics_base_dir=None,
    config=None,
    aplicar_cadencia_fn=None,
) -> ft.Column:
    """Construye y devuelve la vista de Estadísticas."""
    est_valores = {
        "vistas": ft.Text("--", size=26, weight=ft.FontWeight.BOLD, color=TEXT),
        "likes": ft.Text("--", size=26, weight=ft.FontWeight.BOLD, color=TEXT),
        "comentarios": ft.Text("--", size=26, weight=ft.FontWeight.BOLD, color=TEXT),
        "videos": ft.Text("--", size=26, weight=ft.FontWeight.BOLD, color=TEXT),
    }
    est_subtitulos = {
        "vistas": ft.Text("Promedio por video", size=11.5, color=MUTED),
        "likes": ft.Text("% de likes sobre vistas", size=11.5, color=MUTED),
        "comentarios": ft.Text("Promedio por video", size=11.5, color=MUTED),
        "videos": ft.Text("YouTube Shorts", size=11.5, color=MUTED),
    }
    est_estado = ft.Text(
        "Pulsá 'Actualizar métricas' para consultar YouTube.",
        size=12,
        color=MUTED,
    )
    est_lista = ft.ListView(expand=True, spacing=6, padding=0)
    estado_cache = {"data": None, "orden": "recientes"}

    def _num(n) -> str:
        try:
            return f"{int(n):,}".replace(",", ".")
        except (TypeError, ValueError):
            return "0"

    def _tarjeta_kpi(titulo: str, clave: str, icono, color_acento: str) -> ft.Container:
        chip_icono = ft.Container(
            width=36,
            height=36,
            border_radius=10,
            bgcolor=ft.Colors.with_opacity(0.14, color_acento),
            border=ft.Border.all(1, ft.Colors.with_opacity(0.32, color_acento)),
            alignment=ft.Alignment.CENTER,
            content=ft.Icon(icono, size=18, color=color_acento),
        )
        return ft.Container(
            expand=True,
            bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=14, vertical=12),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text(titulo, size=12, color=MUTED, weight=ft.FontWeight.W_500, expand=True),
                            chip_icono,
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    est_valores[clave],
                    est_subtitulos[clave],
                ],
                spacing=6,
                tight=True,
            ),
        )

    def _construir_estado_vacio(titulo_vacio: str, descripcion: str) -> ft.Container:
        return ft.Container(
            expand=True,
            bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER),
            border_radius=12,
            padding=32,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                [
                    ft.Container(
                        width=56,
                        height=56,
                        border_radius=16,
                        bgcolor=ft.Colors.with_opacity(0.12, GOLD),
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.35, GOLD)),
                        alignment=ft.Alignment.CENTER,
                        content=ft.Icon(ft.Icons.INSIGHTS, size=28, color=GOLD),
                    ),
                    ft.Text(
                        titulo_vacio,
                        size=15,
                        weight=ft.FontWeight.BOLD,
                        color=TEXT,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(
                        descripcion,
                        size=12,
                        color=MUTED,
                        text_align=ft.TextAlign.CENTER,
                        width=420,
                    ),
                    ft.Container(height=4),
                    boton(
                        "Consultar métricas ahora",
                        icono=ft.Icons.REFRESH,
                        primario=True,
                        on_click=actualizar_estadisticas,
                    ),
                ],
                spacing=8,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _ordenar_videos(videos: list[dict], criterio: str) -> list[dict]:
        lista = list(videos or [])
        if criterio == "vistas":
            lista.sort(key=lambda v: int(v.get("vistas") or 0), reverse=True)
        elif criterio == "likes":
            lista.sort(key=lambda v: int(v.get("likes") or 0), reverse=True)
        return lista

    def _fila_video(v: dict, max_vistas: int, es_top: bool) -> ft.Container:
        vistas = int(v.get("vistas") or 0)
        likes = int(v.get("likes") or 0)
        ratio = (vistas / max_vistas) if max_vistas > 0 else 0.0
        ratio = max(0.0, min(1.0, ratio))
        color_barra = GOLD if es_top else CYAN

        fila_ref = ft.Container(
            bgcolor=SURFACE,
            border=ft.Border.all(1, BORDER),
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            content=ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text(
                                v.get("titulo") or v.get("id") or "Sin título",
                                size=12.5,
                                weight=ft.FontWeight.W_600 if es_top else ft.FontWeight.W_500,
                                color=TEXT,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            ft.ProgressBar(
                                value=ratio,
                                height=4,
                                color=color_barra,
                                bgcolor=SURFACE_ALT,
                                border_radius=2,
                            ),
                        ],
                        spacing=5,
                        expand=True,
                        tight=True,
                    ),
                    ft.Text(
                        str(v.get("fecha") or "--"),
                        size=12,
                        color=MUTED,
                        width=90,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(
                        _num(vistas),
                        size=12.5,
                        weight=ft.FontWeight.BOLD if es_top else ft.FontWeight.W_600,
                        color=GOLD if es_top else TEXT,
                        width=95,
                        text_align=ft.TextAlign.RIGHT,
                    ),
                    ft.Text(
                        _num(likes),
                        size=12,
                        weight=ft.FontWeight.W_500,
                        color=CYAN,
                        width=75,
                        text_align=ft.TextAlign.RIGHT,
                    ),
                    ft.Container(
                        width=48,
                        alignment=ft.Alignment.CENTER,
                        content=ft.IconButton(
                            icon=ft.Icons.OPEN_IN_NEW,
                            icon_size=16,
                            icon_color=CYAN,
                            tooltip="Abrir Short",
                            on_click=lambda ev, u=v.get("url", ""): abrir_url_fn(u),
                        ),
                    ),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        def _on_hover(ev):
            encima = str(getattr(ev, "data", "")).lower() == "true"
            fila_ref.bgcolor = SURFACE_ALT if encima else SURFACE
            fila_ref.border = ft.Border.all(
                1,
                ft.Colors.with_opacity(0.45, GOLD) if encima else BORDER,
            )
            try:
                fila_ref.update()
            except Exception:
                pass

        fila_ref.on_hover = _on_hover
        return fila_ref

    encabezado_tabla = ft.Container(
        bgcolor=SURFACE_ALT,
        border=ft.Border.all(1, BORDER),
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        content=ft.Row(
            [
                ft.Text("Clip", size=11.5, weight=ft.FontWeight.BOLD, color=MUTED, expand=True),
                ft.Text("Fecha", size=11.5, weight=ft.FontWeight.BOLD, color=MUTED, width=90, text_align=ft.TextAlign.CENTER),
                ft.Text("Vistas", size=11.5, weight=ft.FontWeight.BOLD, color=MUTED, width=95, text_align=ft.TextAlign.RIGHT),
                ft.Text("Likes", size=11.5, weight=ft.FontWeight.BOLD, color=MUTED, width=75, text_align=ft.TextAlign.RIGHT),
                ft.Text("Abrir", size=11.5, weight=ft.FontWeight.BOLD, color=MUTED, width=48, text_align=ft.TextAlign.CENTER),
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    tabla_bloque = ft.Column(
        [encabezado_tabla, est_lista],
        spacing=8,
        expand=True,
    )
    contenido_tabla_host = ft.Container(expand=True)

    def _renderizar_tabla() -> None:
        data = estado_cache.get("data")
        if data is None:
            contenido_tabla_host.content = _construir_estado_vacio(
                "Todavía no consultaste tus métricas",
                "Conectá con YouTube para ver el rendimiento de tus Shorts, comparar vistas y detectar tus mejores jugadas.",
            )
            return

        videos = data.get("videos") or []
        if not videos:
            contenido_tabla_host.content = _construir_estado_vacio(
                "No se encontraron Shorts publicados",
                "Cuando publiques clips en YouTube desde el Publicador, sus estadísticas van a aparecer automáticamente acá.",
            )
            return

        ordenados = _ordenar_videos(videos, estado_cache.get("orden", "recientes"))
        max_vistas = max((int(v.get("vistas") or 0) for v in ordenados), default=0)
        est_lista.controls.clear()
        for v in ordenados:
            es_top = max_vistas > 0 and int(v.get("vistas") or 0) == max_vistas
            est_lista.controls.append(_fila_video(v, max_vistas, es_top))
        contenido_tabla_host.content = tabla_bloque

    def _mostrar_estadisticas(data: dict) -> None:
        estado_cache["data"] = data or {}
        tot = (data or {}).get("totales", {})
        vistas_tot = int(tot.get("vistas") or 0)
        likes_tot = int(tot.get("likes") or 0)
        comentarios_tot = int(tot.get("comentarios") or 0)
        videos_tot = int(tot.get("videos") or 0)

        for k in est_valores:
            est_valores[k].value = _num(tot.get(k, 0))

        prom_vistas = round(vistas_tot / videos_tot) if videos_tot > 0 else 0
        pct_likes = (likes_tot / vistas_tot * 100.0) if vistas_tot > 0 else 0.0
        prom_com = round(comentarios_tot / videos_tot, 1) if videos_tot > 0 else 0.0
        max_v = max((int(v.get("vistas") or 0) for v in ((data or {}).get("videos") or [])), default=0)

        est_subtitulos["vistas"].value = f"Prom. {_num(prom_vistas)} / video"
        est_subtitulos["likes"].value = f"{pct_likes:.1f}% de vistas"
        est_subtitulos["comentarios"].value = f"Prom. {prom_com:.1f} / video"
        est_subtitulos["videos"].value = f"Top: {_num(max_v)} vistas" if max_v > 0 else "YouTube Shorts"

        _renderizar_tabla()
        n_sync = 0
        if _banco_estilo is not None and hasattr(_banco_estilo, "sincronizar_top_shorts_propios"):
            try:
                top_sync = _banco_estilo.sincronizar_top_shorts_propios((data or {}).get("videos") or [])
                n_sync = len(top_sync or [])
            except Exception:
                n_sync = 0
        sufijo_sync = f" · Top {n_sync} aprendidos en Biblioteca" if n_sync else ""
        est_estado.value = f"Actualizado {time.strftime('%H:%M:%S')} · {videos_tot} videos{sufijo_sync}."
        est_estado.color = GREEN
        btn_est_actualizar.disabled = False
        try:
            page.update()
        except Exception:
            pass

    def _error_estadisticas(msg: str) -> None:
        est_estado.value = f"No se pudieron obtener las métricas: {msg}"
        est_estado.color = RED
        btn_est_actualizar.disabled = False
        try:
            page.update()
        except Exception:
            pass

    def actualizar_estadisticas(e=None) -> None:
        if publicador is None or not hasattr(publicador, "obtener_estadisticas_youtube"):
            _error_estadisticas("módulo publicador no disponible")
            return
        btn_est_actualizar.disabled = True
        est_estado.value = "Consultando YouTube..."
        est_estado.color = MUTED
        try:
            page.update()
        except Exception:
            pass

        def _worker():
            try:
                reg = cargar_registro_fn(reconciliar=False)
                data = publicador.obtener_estadisticas_youtube(reg)
                dispatch_ui_fn(lambda: _mostrar_estadisticas(data))
            except Exception as ex:
                msg = str(ex)
                dispatch_ui_fn(lambda: _error_estadisticas(msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_orden_change(e=None) -> None:
        val = None
        if e is not None:
            val = getattr(e, "data", None) or getattr(getattr(e, "control", None), "value", None)
        estado_cache["orden"] = str(val or orden_dropdown.value or "recientes")
        _renderizar_tabla()
        try:
            page.update()
        except Exception:
            pass

    orden_dropdown = ft.Dropdown(
        value="recientes",
        width=160,
        height=40,
        dense=True,
        filled=True,
        fill_color=SURFACE_ALT,
        border={
            ft.ControlState.DEFAULT: ft.OutlineInputBorder(border_radius=10, side=ft.BorderSide(1, BORDER)),
            ft.ControlState.FOCUSED: ft.OutlineInputBorder(border_radius=10, side=ft.BorderSide(1.5, GOLD)),
        },
        text_size=12,
        options=[
            ft.DropdownOption(key="recientes", text="Más recientes"),
            ft.DropdownOption(key="vistas", text="Más vistos"),
            ft.DropdownOption(key="likes", text="Más likes"),
        ],
        on_select=_on_orden_change,
    )

    def aprender_de_top_click(e=None) -> None:
        if _banco_estilo is None or not hasattr(_banco_estilo, "aprender_de_mejores_clips"):
            est_estado.value = "Módulo banco_estilo no disponible."
            est_estado.color = RED
            try:
                page.update()
            except Exception:
                pass
            return
        videos_actuales = list((estado_cache.get("data") or {}).get("videos") or [])
        if not videos_actuales:
            est_estado.value = "Primero pulsá 'Actualizar métricas' para traer tus videos de YouTube."
            est_estado.color = GOLD
            try:
                page.update()
            except Exception:
                pass
            return
        btn_est_aprender.disabled = True
        est_estado.value = "Analizando tus mejores clips para actualizar la Biblioteca de Estilo..."
        est_estado.color = GOLD
        try:
            page.update()
        except Exception:
            pass

        def _worker_aprender() -> None:
            res = None
            err = ""
            try:
                reg = cargar_registro_fn(reconciliar=False)
                res = _banco_estilo.aprender_de_mejores_clips(
                    videos_actuales,
                    registro_pub=reg,
                    base_dir=analytics_base_dir,
                    top_n=10,
                )
            except Exception as ex:
                err = str(ex)

            def _ui_fin() -> None:
                btn_est_aprender.disabled = False
                if err:
                    est_estado.value = f"No se pudo aprender de los clips: {err}"
                    est_estado.color = RED
                elif isinstance(res, dict):
                    partes = [
                        f"+{res.get('ganchos_nuevos', 0)} ganchos",
                        f"+{res.get('ctas_nuevos', 0)} CTAs",
                        f"Top {res.get('top_titulos', 0)} títulos",
                    ]
                    if res.get("campeon_top"):
                        partes.append(f"champ top: {res['campeon_top']}")
                    if res.get("duracion_prom_s"):
                        partes.append(f"dur. ganadora: {res['duracion_prom_s']}s")
                    est_estado.value = "Biblioteca actualizada ✓ (" + " · ".join(partes) + ")"
                    est_estado.color = GREEN
                try:
                    page.update()
                except Exception:
                    pass

            dispatch_ui_fn(_ui_fin)

        threading.Thread(target=_worker_aprender, daemon=True).start()

    btn_est_aprender = boton(
        "Mejorar IA con mis mejores clips",
        icono=ft.Icons.AUTO_AWESOME,
        tooltip="Analiza tus videos más vistos y guarda lo que funcionó en Tu estilo",
        on_click=aprender_de_top_click,
    )
    btn_est_actualizar = boton(
        "Actualizar métricas",
        icono=ft.Icons.REFRESH,
        primario=True,
        on_click=actualizar_estadisticas,
    )
    btn_tiktok_studio = boton(
        "TikTok Studio",
        icono=ft.Icons.INSIGHTS,
        on_click=lambda e: abrir_url_fn(TIKTOK_ANALYTICS_URL),
    )

    # ------------------------------------------------------------------ Importar datos (modal limpio)
    archivos_importar: list[str] = []
    ana_archivo_lbl = ft.Text("Ningún archivo elegido todavía.", size=12, color=MUTED, expand=True)
    ana_estado = ft.Text("", size=11.5, color=MUTED)
    ana_insights = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO, height=180)

    def _pintar_insights(update: bool = True) -> None:
        ana_insights.controls.clear()
        if _analytics is None:
            ana_insights.controls.append(ft.Text("Módulo de análisis no disponible.", size=12, color=RED))
        else:
            videos_yt = list((estado_cache.get("data") or {}).get("videos") or []) or None
            try:
                ins = _analytics.generar_insights_analytics(
                    base_dir=analytics_base_dir,
                    videos_youtube=videos_yt,
                )
            except Exception as ex:
                ins = {"hay_datos": False, "recomendaciones": [f"No se pudieron calcular recomendaciones: {ex}"]}
            r = ins.get("resumen") or {}
            if r:
                ana_insights.controls.append(
                    ft.Text(
                        f"{ins.get('n_clips', 0)} clips · {_num(r.get('vistas_total'))} vistas · "
                        f"prom. {_num(r.get('prom_vistas'))} · interacción {r.get('engagement_pct', 0)}%",
                        size=12.5, weight=ft.FontWeight.BOLD, color=TEXT,
                    )
                )
            for titulo, clave in (
                ("Duración", "por_duracion"), ("Gancho", "por_gancho"),
                ("Ritmo diario", "por_frecuencia"), ("Campeón", "por_campeon"),
            ):
                grupos = ins.get(clave) or []
                if grupos:
                    ana_insights.controls.append(
                        ft.Text(
                            f"{titulo}: " + " · ".join(f"{g['grupo']} {_num(g['prom_vistas'])} (n={g['n']})" for g in grupos[:6]),
                            size=11.5, color=MUTED,
                        )
                    )
            cad = ins.get("cadencia") or {}
            for titulo, clave in (("Espaciado", "por_espaciado"), ("Franja horaria", "por_franja")):
                grupos = cad.get(clave) or []
                if grupos:
                    ana_insights.controls.append(
                        ft.Text(
                            f"{titulo}: " + " · ".join(f"{g['grupo']} {_num(g['prom_vistas'])} (n={g['n']})" for g in grupos[:6]),
                            size=11.5, color=MUTED,
                        )
                    )
            for rec in ins.get("recomendaciones") or []:
                ana_insights.controls.append(ft.Text(f"• {rec}", size=12, color="#B1A9FF" if ins.get("hay_datos") else MUTED))
        if update:
            try:
                page.update()
            except Exception:
                pass

    def _importar_csv(e=None) -> None:
        if not archivos_importar:
            ana_estado.value = "Primero elegí un archivo descargado de TikTok Studio o YouTube Studio."
            ana_estado.color = RED
            try:
                page.update()
            except Exception:
                pass
            return
        if _analytics is None:
            ana_estado.value = "Módulo de análisis no disponible."
            ana_estado.color = RED
            try:
                page.update()
            except Exception:
                pass
            return
        nuevos = act = vinc = regs = 0
        errores: list[str] = []
        for ruta in archivos_importar:
            res = _analytics.importar_csv(ruta, base_dir=analytics_base_dir)
            nuevos += res.get("nuevos", 0)
            act += res.get("actualizados", 0)
            vinc += res.get("vinculados", 0)
            regs += res.get("registros", 0) + res.get("diarios", 0)
            errores.extend(res.get("errores") or [])
        if errores and not regs:
            ana_estado.value = "No se importó nada: " + "; ".join(errores)
            ana_estado.color = RED
        else:
            ana_estado.value = (
                f"Listo: {regs} registros analizados ({nuevos} nuevos, {act} actualizados, {vinc} vinculados a tus clips)."
            )
            ana_estado.color = GREEN
        _pintar_insights(update=False)
        try:
            page.update()
        except Exception:
            pass

    def _elegir_archivo_stats_nativo() -> list[str]:
        import os as _os
        if _os.name == "nt":
            try:
                import ctypes
                class _OFNW(ctypes.Structure):
                    _fields_ = [
                        ("lStructSize", ctypes.c_uint), ("hwndOwner", ctypes.c_void_p),
                        ("hInstance", ctypes.c_void_p), ("lpstrFilter", ctypes.c_wchar_p),
                        ("lpstrCustomFilter", ctypes.c_wchar_p), ("nMaxCustFilter", ctypes.c_uint),
                        ("nFilterIndex", ctypes.c_uint), ("lpstrFile", ctypes.c_wchar_p),
                        ("nMaxFile", ctypes.c_uint), ("lpstrFileTitle", ctypes.c_wchar_p),
                        ("nMaxFileTitle", ctypes.c_uint), ("lpstrInitialDir", ctypes.c_wchar_p),
                        ("lpstrTitle", ctypes.c_wchar_p), ("Flags", ctypes.c_uint),
                        ("nFileOffset", ctypes.c_ushort), ("nFileExtension", ctypes.c_ushort),
                        ("lpstrDefExt", ctypes.c_wchar_p), ("lCustData", ctypes.c_void_p),
                        ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", ctypes.c_wchar_p),
                        ("pvReserved", ctypes.c_void_p), ("dwReserved", ctypes.c_uint),
                        ("FlagsEx", ctypes.c_uint),
                    ]
                buf = ctypes.create_unicode_buffer(4096)
                ofn = _OFNW()
                ofn.lStructSize = ctypes.sizeof(_OFNW)
                ofn.lpstrFilter = "Exportaciones (*.csv;*.zip)\0*.csv;*.zip\0Todos (*.*)\0*.*\0"
                ofn.lpstrFile = ctypes.cast(buf, ctypes.c_wchar_p)
                ofn.nMaxFile = 4096
                ofn.lpstrTitle = "Elegí el archivo de estadísticas de TikTok o YouTube"
                ofn.Flags = 0x00080000 | 0x00001000 | 0x00000008  # OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_NOCHANGEDIR
                if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)) and buf.value:
                    return [buf.value]
                return []
            except Exception:
                pass
        try:
            import tkinter as tk
            from tkinter import filedialog

            raiz = tk.Tk()
            raiz.withdraw()
            raiz.attributes("-topmost", True)
            sel = filedialog.askopenfilenames(
                title="Elegí CSV/ZIP de TikTok o YouTube Studio",
                filetypes=[("CSV o ZIP", "*.csv *.zip"), ("Todos", "*.*")],
            )
            raiz.destroy()
            return list(sel or [])
        except Exception:
            return []

    def _examinar_csv(e=None) -> None:
        def _worker():
            sel = _elegir_archivo_stats_nativo()
            if sel:
                def _aplicar():
                    archivos_importar[:] = sel
                    nombres = ", ".join(Path(p).name for p in sel)
                    ana_archivo_lbl.value = f"Seleccionado: {nombres}"
                    ana_archivo_lbl.color = TEXT
                    try:
                        page.update()
                    except Exception:
                        pass

                dispatch_ui_fn(_aplicar)

        threading.Thread(target=_worker, daemon=True).start()

    def _abrir_modal_importar(e=None) -> None:
        _pintar_insights(update=False)
        dlg_imp = ft.AlertDialog(
            modal=False,
            bgcolor=SURFACE,
            shape=ft.RoundedRectangleBorder(radius=14),
            title=titulo_seccion("Importar estadísticas (TikTok / YouTube)", ft.Icons.UPLOAD_FILE),
            content=ft.Container(
                width=540,
                content=ft.Column(
                    [
                        ft.Container(
                            bgcolor=SURFACE_ALT,
                            border=ft.Border.all(1, BORDER),
                            border_radius=10,
                            padding=10,
                            content=ft.Text(
                                "1. En TikTok Studio o YouTube Studio, tocá Exportar datos (te descarga un .csv o .zip).\n"
                                "2. Elegí ese archivo con el botón de abajo.\n"
                                "3. Tocá «Importar y analizar» para ver qué duración, campeón y ganchos te funcionan mejor.",
                                size=11.5,
                                color=MUTED,
                            ),
                        ),
                        ft.Row(
                            [
                                boton("Elegir archivo", icono=ft.Icons.FOLDER_OPEN, on_click=_examinar_csv),
                                ana_archivo_lbl,
                            ],
                            spacing=10,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            [
                                boton("Importar y analizar", icono=ft.Icons.INSIGHTS, primario=True, on_click=_importar_csv),
                            ],
                            spacing=8,
                        ),
                        ana_estado,
                        ft.Divider(height=1, color=BORDER),
                        ft.Text("Recomendaciones según tus datos", size=12, weight=ft.FontWeight.BOLD, color=TEXT),
                        ana_insights,
                    ],
                    spacing=10,
                    tight=True,
                ),
            ),
            actions=[
                ft.TextButton("Cerrar", on_click=lambda _ev: cerrar_dialogo(dlg_imp, page)),
            ],
        )
        abrir_dialogo(dlg_imp, page)

    btn_importar_datos = boton(
        "Importar datos",
        icono=ft.Icons.UPLOAD_FILE,
        tooltip="Importar archivo exportado de TikTok Studio o YouTube Studio para ver recomendaciones",
        on_click=_abrir_modal_importar,
    )

    # ------------------------------------------------------------------ Plan de publicación (IA + local)
    plan_state: dict = {"plan": None, "insights": None, "cargando": False}
    plan_header = ft.Column(spacing=8, tight=True)
    plan_body = ft.Column(spacing=10, tight=True)
    plan_estado_lbl = ft.Text("", size=11.5, color=MUTED)
    btn_plan_analizar_ref: dict = {"btn": None}
    btn_plan_aplicar_ref: dict = {"btn": None}
    plan_checks_ref: dict = {"yt": None, "tt": None, "int": None, "propuestas": {}}

    def _chip_plan(
        etiqueta: str,
        valor: str,
        acento: str,
        *,
        expand: int = 1,
        size_valor: int = 14,
        tooltip: str | None = None,
    ) -> ft.Container:
        return ft.Container(
            expand=expand,
            tooltip=tooltip,
            bgcolor=SURFACE_ALT,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.35, acento)),
            border_radius=10,
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            content=ft.Column(
                [
                    ft.Text(etiqueta, size=10.5, color=MUTED),
                    ft.Text(
                        valor,
                        size=size_valor,
                        weight=ft.FontWeight.BOLD,
                        color=acento,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=2,
                tight=True,
            ),
        )

    def _actualizar_boton_aplicar(update: bool = True) -> None:
        btn_ap = btn_plan_aplicar_ref.get("btn")
        if btn_ap is None:
            return
        cargando = bool(plan_state.get("cargando"))
        if aplicar_cadencia_fn is None or not plan_state.get("plan"):
            btn_ap.content = "Aplicar al Publicador"
            btn_ap.disabled = True
        else:
            checks = [plan_checks_ref.get(k) for k in ("yt", "tt", "int")]
            habilitados = [c for c in checks if c is not None and not getattr(c, "disabled", False)]
            marcados = [c for c in habilitados if bool(getattr(c, "value", False))]
            n_disp = len(habilitados)
            n_sel = len(marcados)
            if n_disp == 0:
                btn_ap.content = "Sin cambios pendientes"
                btn_ap.disabled = True
            elif n_sel == 0:
                btn_ap.content = "Elegí al menos 1 cambio"
                btn_ap.disabled = True
            elif n_sel == 1:
                btn_ap.content = "Aplicar 1 cambio"
                btn_ap.disabled = cargando
            else:
                btn_ap.content = f"Aplicar {n_sel} cambios"
                btn_ap.disabled = cargando
        if update:
            try:
                page.update()
            except Exception:
                pass

    def _card_lista_plan(titulo: str, items: list[str], color_acento: str) -> ft.Container:
        return ft.Container(
            expand=True,
            bgcolor=SURFACE_ALT,
            border=ft.Border.all(1, ft.Colors.with_opacity(0.28, color_acento)),
            border_radius=10,
            padding=10,
            content=ft.Column(
                [
                    ft.Text(titulo, size=12, weight=ft.FontWeight.BOLD, color=color_acento),
                    *[ft.Text(f"• {acc}", size=11.5, color=TEXT) for acc in items],
                ],
                spacing=5,
                tight=True,
            ),
        )

    def _pintar_modal_plan(update: bool = True) -> None:
        plan_header.controls.clear()
        plan_body.controls.clear()
        plan_checks_ref["yt"] = None
        plan_checks_ref["tt"] = None
        plan_checks_ref["int"] = None
        plan_checks_ref["propuestas"] = {}
        plan = plan_state.get("plan")
        ins = plan_state.get("insights") or {}
        if not plan:
            plan_body.controls.append(ft.Text("No se pudo calcular el plan.", size=12, color=RED))
        else:
            es_ia = plan.get("origen") == "ia"
            color_badge = ACCENT_SOFT if es_ia else MUTED
            txt_badge = "Análisis IA" if es_ia else "Cálculo local"
            modelo_txt = f" · {plan['modelo']}" if es_ia and plan.get("modelo") else ""
            franja_txt = str(plan.get("franja_recomendada") or "--")
            plan_header.controls.append(
                ft.Row(
                    [
                        ft.Container(
                            bgcolor=ft.Colors.with_opacity(0.14, color_badge),
                            border=ft.Border.all(1, ft.Colors.with_opacity(0.4, color_badge)),
                            border_radius=12,
                            padding=ft.Padding.symmetric(horizontal=10, vertical=3),
                            content=ft.Text(f"{txt_badge}{modelo_txt}", size=11, weight=ft.FontWeight.W_600, color=color_badge),
                        ),
                        ft.Text(f"{plan.get('n_clips', 0)} clips analizados", size=11.5, color=MUTED),
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )
            plan_header.controls.append(
                ft.Row(
                    [
                        _chip_plan("YT / día", f"{plan.get('clips_dia_yt', 2)}", ACCENT_SOFT, expand=1),
                        _chip_plan("TikTok / día", f"{plan.get('clips_dia_tt', 2)}", CYAN, expand=1),
                        _chip_plan("Intervalo", f"c/ {plan.get('intervalo_horas', 4)}h", GREEN, expand=1),
                        _chip_plan(
                            "Mejor franja",
                            franja_txt,
                            AMBER,
                            expand=2,
                            size_valor=13,
                            tooltip=franja_txt,
                        ),
                    ],
                    spacing=8,
                )
            )
            if plan.get("diagnostico"):
                plan_body.controls.append(
                    ft.Container(
                        bgcolor=SURFACE_ALT,
                        border=ft.Border.all(1, BORDER),
                        border_radius=10,
                        padding=10,
                        content=ft.Text(str(plan["diagnostico"]), size=12, color=TEXT),
                    )
                )
            if plan.get("aviso_muestra"):
                plan_body.controls.append(
                    ft.Text(f"⚠ {plan['aviso_muestra']}", size=11.5, color=AMBER)
                )

            # Resumen legible ("Qué dicen tus datos")
            frases_cad: list[tuple[str, str]] = []
            if _analytics is not None and hasattr(_analytics, "resumir_cadencia_legible"):
                try:
                    frases_cad = _analytics.resumir_cadencia_legible(ins)
                except Exception:
                    frases_cad = []
            if frases_cad:
                plan_body.controls.append(
                    ft.Container(
                        bgcolor=SURFACE_ALT,
                        border=ft.Border.all(1, BORDER),
                        border_radius=10,
                        padding=10,
                        content=ft.Column(
                            [
                                ft.Text("Qué dicen tus datos", size=12, weight=ft.FontWeight.BOLD, color=TEXT),
                                *[
                                    ft.Row(
                                        [
                                            ft.Text(f"{titulo}:", size=11.5, weight=ft.FontWeight.BOLD, color=ACCENT_SOFT, width=128),
                                            ft.Text(frase, size=11.5, color=TEXT, expand=True),
                                        ],
                                        spacing=6,
                                        vertical_alignment=ft.CrossAxisAlignment.START,
                                    )
                                    for titulo, frase in frases_cad
                                ],
                            ],
                            spacing=5,
                            tight=True,
                        ),
                    )
                )

            # Qué repetir y Qué evitar lado a lado
            repetir = plan.get("acciones_repetir") or []
            evitar = plan.get("acciones_evitar") or []
            tarjetas_acc = []
            if repetir:
                tarjetas_acc.append(_card_lista_plan("Qué repetir", list(repetir), GREEN))
            if evitar:
                tarjetas_acc.append(_card_lista_plan("Qué evitar", list(evitar), RED))
            if tarjetas_acc:
                plan_body.controls.append(
                    ft.Row(
                        tarjetas_acc,
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    )
                )

            # Preview de cambios y aprobación selectiva para el Publicador
            if aplicar_cadencia_fn is not None:
                cfg_actual = config if isinstance(config, dict) else {}
                try:
                    act_yt = int(cfg_actual.get("max_publicaciones_dia", 2))
                except (TypeError, ValueError):
                    act_yt = 2
                try:
                    act_tt = int(cfg_actual.get("max_publicaciones_tiktok_dia", act_yt))
                except (TypeError, ValueError):
                    act_tt = act_yt
                try:
                    act_int = int(cfg_actual.get("intervalo_horas", 4))
                except (TypeError, ValueError):
                    act_int = 4

                prop_yt = int(plan.get("clips_dia_yt", act_yt))
                prop_tt = int(plan.get("clips_dia_tt", act_tt))
                prop_int = int(plan.get("intervalo_horas", act_int))
                plan_checks_ref["propuestas"] = {"yt": prop_yt, "tt": prop_tt, "int": prop_int}

                def _crear_check_cambio(clave: str, nombre: str, act_txt: str, prop_txt: str, cambia: bool) -> ft.Checkbox:
                    if cambia:
                        lbl = f"{nombre}: {act_txt} → {prop_txt}"
                        cb = ft.Checkbox(
                            label=lbl,
                            value=True,
                            disabled=False,
                            fill_color=GOLD,
                            label_style=ft.TextStyle(size=11.5, color=TEXT, weight=ft.FontWeight.W_500),
                            on_change=lambda _e: _actualizar_boton_aplicar(True),
                        )
                    else:
                        lbl = f"{nombre}: {act_txt} (ya está así)"
                        cb = ft.Checkbox(
                            label=lbl,
                            value=False,
                            disabled=True,
                            fill_color=BORDER,
                            label_style=ft.TextStyle(size=11.5, color=MUTED),
                        )
                    plan_checks_ref[clave] = cb
                    return cb

                cb_yt = _crear_check_cambio("yt", "YouTube", f"{act_yt}/día", f"{prop_yt}/día", prop_yt != act_yt)
                cb_tt = _crear_check_cambio("tt", "TikTok", f"{act_tt}/día", f"{prop_tt}/día", prop_tt != act_tt)
                cb_int = _crear_check_cambio("int", "Intervalo entre clips", f"cada {act_int}h", f"cada {prop_int}h", prop_int != act_int)

                plan_body.controls.append(
                    ft.Container(
                        bgcolor=SURFACE_ALT,
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.35, GOLD)),
                        border_radius=10,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                        content=ft.Column(
                            [
                                ft.Text("Cambios para el Publicador", size=12, weight=ft.FontWeight.BOLD, color=ACCENT_SOFT),
                                ft.Row(
                                    [cb_yt, cb_tt, cb_int],
                                    spacing=12,
                                    run_spacing=2,
                                    wrap=True,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                            ],
                            spacing=4,
                            tight=True,
                        ),
                    )
                )

        _actualizar_boton_aplicar(update=False)
        if update:
            try:
                page.update()
            except Exception:
                pass

    def _aplicar_plan_al_publicador(e=None) -> None:
        plan = plan_state.get("plan")
        if aplicar_cadencia_fn is None or not plan:
            return
        prop = plan_checks_ref.get("propuestas") or {}
        cb_yt = plan_checks_ref.get("yt")
        cb_tt = plan_checks_ref.get("tt")
        cb_int = plan_checks_ref.get("int")

        yt_val = int(prop.get("yt", plan.get("clips_dia_yt", 2))) if (cb_yt is not None and not cb_yt.disabled and cb_yt.value) else None
        tt_val = int(prop.get("tt", plan.get("clips_dia_tt", 2))) if (cb_tt is not None and not cb_tt.disabled and cb_tt.value) else None
        int_val = int(prop.get("int", plan.get("intervalo_horas", 4))) if (cb_int is not None and not cb_int.disabled and cb_int.value) else None

        if yt_val is None and tt_val is None and int_val is None:
            plan_estado_lbl.value = "Elegí al menos 1 cambio para aplicar."
            plan_estado_lbl.color = AMBER
            try:
                page.update()
            except Exception:
                pass
            return

        try:
            res = aplicar_cadencia_fn(yt_val, tt_val, int_val)
            aplicados = list(res.get("aplicados") or []) if isinstance(res, dict) else []
            if aplicados:
                plan_estado_lbl.value = "Aplicado en Publicador ✓ · " + " · ".join(aplicados)
            elif isinstance(res, dict):
                partes = []
                if yt_val is not None:
                    partes.append(f"YT {res.get('max_publicaciones_dia', yt_val)}/d")
                if tt_val is not None:
                    partes.append(f"TT {res.get('max_publicaciones_tiktok_dia', tt_val)}/d")
                if int_val is not None:
                    partes.append(f"c/ {res.get('intervalo_horas', int_val)}h")
                plan_estado_lbl.value = "Aplicado en Publicador ✓" + (" · " + " · ".join(partes) if partes else "")
            else:
                plan_estado_lbl.value = "Cadencia aplicada al Publicador ✓"
            plan_estado_lbl.color = GREEN
            _pintar_modal_plan(update=False)
        except Exception as ex:
            plan_estado_lbl.value = f"No se pudo aplicar la cadencia: {ex}"
            plan_estado_lbl.color = RED
        try:
            page.update()
        except Exception:
            pass

    def _lanzar_analisis_plan_ia(e=None) -> None:
        if _analytics is None or plan_state.get("cargando"):
            return
        ins_actual = plan_state.get("insights")
        plan_state["cargando"] = True
        btn_an = btn_plan_analizar_ref.get("btn")
        if btn_an is not None:
            btn_an.disabled = True
        btn_ap = btn_plan_aplicar_ref.get("btn")
        if btn_ap is not None:
            btn_ap.disabled = True
        plan_estado_lbl.value = "Consultando IA con el resumen de tus métricas..."
        plan_estado_lbl.color = AMBER
        try:
            page.update()
        except Exception:
            pass

        def _worker_plan() -> None:
            nuevo_plan = None
            err = ""
            try:
                nuevo_plan = _analytics.generar_plan_estrategia_ia(
                    insights=ins_actual,
                    config_publicador=config,
                    base_dir=analytics_base_dir,
                )
            except Exception as ex:
                err = str(ex)

            def _ui_plan_fin() -> None:
                plan_state["cargando"] = False
                if btn_an is not None:
                    btn_an.disabled = False
                if err:
                    plan_estado_lbl.value = f"No se pudo consultar la IA: {err}"
                    plan_estado_lbl.color = RED
                elif isinstance(nuevo_plan, dict):
                    plan_state["plan"] = nuevo_plan
                    if nuevo_plan.get("origen") == "ia":
                        plan_estado_lbl.value = "Plan actualizado con IA ✓"
                        plan_estado_lbl.color = GREEN
                    else:
                        plan_estado_lbl.value = nuevo_plan.get("nota_ia") or "Plan local listo."
                        plan_estado_lbl.color = AMBER
                _pintar_modal_plan(update=True)

            dispatch_ui_fn(_ui_plan_fin)

        threading.Thread(target=_worker_plan, daemon=True).start()

    def _abrir_modal_plan_ia(e=None) -> None:
        if _analytics is None:
            est_estado.value = "Módulo analytics_csv no disponible."
            est_estado.color = RED
            try:
                page.update()
            except Exception:
                pass
            return
        videos_yt = list((estado_cache.get("data") or {}).get("videos") or []) or None
        try:
            ins = _analytics.generar_insights_analytics(
                base_dir=analytics_base_dir,
                videos_youtube=videos_yt,
            )
        except Exception as ex:
            ins = {
                "hay_datos": False,
                "n_clips": 0,
                "cadencia": {"habito": {"muestra_nivel": "sin_datos"}},
                "recomendaciones": [str(ex)],
            }
        plan_state["insights"] = ins
        prev = plan_state.get("plan")
        if not (isinstance(prev, dict) and prev.get("origen") == "ia" and int(prev.get("n_clips") or 0) == int(ins.get("n_clips") or 0)):
            plan_state["plan"] = _analytics._plan_estrategia_local(ins, config)
        plan_estado_lbl.value = ""
        plan_estado_lbl.color = MUTED

        btn_an = boton(
            "Analizar con IA",
            icono=ft.Icons.AUTO_AWESOME,
            primario=True,
            disabled=bool(plan_state.get("cargando")),
            on_click=_lanzar_analisis_plan_ia,
        )
        btn_ap = boton(
            "Aplicar al Publicador",
            icono=ft.Icons.SCHEDULE_SEND,
            disabled=(aplicar_cadencia_fn is None or not plan_state.get("plan")),
            tooltip="Aplica los cambios tildados en la configuración del Publicador",
            on_click=_aplicar_plan_al_publicador,
        )
        btn_plan_analizar_ref["btn"] = btn_an
        btn_plan_aplicar_ref["btn"] = btn_ap
        _pintar_modal_plan(update=False)

        dlg_plan = ft.AlertDialog(
            modal=False,
            scrollable=True,
            bgcolor=SURFACE,
            shape=ft.RoundedRectangleBorder(radius=14),
            title=titulo_seccion("Plan de publicación (IA)", ft.Icons.AUTO_GRAPH),
            content=ft.Container(
                width=740,
                content=ft.Column(
                    [
                        plan_header,
                        ft.Divider(height=1, color=BORDER),
                        plan_body,
                        plan_estado_lbl,
                    ],
                    spacing=8,
                    tight=True,
                ),
            ),
            actions=[
                btn_ap,
                btn_an,
                ft.TextButton("Cerrar", on_click=lambda _ev: cerrar_dialogo(dlg_plan, page)),
            ],
        )
        abrir_dialogo(dlg_plan, page)

    btn_plan_ia = boton(
        "Plan con IA",
        icono=ft.Icons.AUTO_GRAPH,
        tooltip="Calcula cadencia ideal (clips/día, intervalo y horarios) con tus métricas e IA",
        on_click=_abrir_modal_plan_ia,
    )

    # Inicializar estado vacío
    _renderizar_tabla()

    cabecera = ft.Row(
        [
            ft.Column(
                [
                    titulo_seccion("Métricas del canal", ft.Icons.BAR_CHART),
                    est_estado,
                ],
                spacing=3,
                tight=True,
            ),
            ft.Row(
                [
                    orden_dropdown,
                    btn_est_aprender,
                    btn_importar_datos,
                    btn_plan_ia,
                    btn_tiktok_studio,
                    btn_est_actualizar,
                ],
                spacing=8,
                wrap=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        wrap=True,
    )

    fila_kpis = ft.Row(
        [
            _tarjeta_kpi("Vistas totales", "vistas", ft.Icons.VISIBILITY, GOLD),
            _tarjeta_kpi("Me gusta", "likes", ft.Icons.THUMB_UP, CYAN),
            _tarjeta_kpi("Comentarios", "comentarios", ft.Icons.CHAT_BUBBLE_OUTLINE, GREEN),
            _tarjeta_kpi("Videos publicados", "videos", ft.Icons.SMART_DISPLAY, GOLD),
        ],
        spacing=10,
    )

    vista_estadisticas = ft.Column(
        [
            cabecera,
            fila_kpis,
            contenido_tabla_host,
        ],
        spacing=14,
        expand=True,
    )
    return vista_estadisticas


__all__ = ["TIKTOK_ANALYTICS_URL", "construir_vista_estadisticas"]
