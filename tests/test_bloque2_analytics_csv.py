"""Tests del Bloque 2: importador de CSV de analytics + motor de insights."""
import io
import json
import zipfile
from pathlib import Path

import pytest

import analytics_csv as ac

TIKTOK_CONTENT = (
    "Video title,Video link,Post time,Total likes,Total comments,Total shares,Total views\n"
    "Total,,,100,10,5,10000\n"
    "Se le fue de las manos. #lol,https://www.tiktok.com/@user/video/7300000000000000001,2026-12-04 10:00,1.2K,30,12,4.4K\n"
    "¿Flash o te quedabas?,https://www.tiktok.com/@user/video/7300000000000000002,2026-12-04 18:00,300,5,2,1.6K\n"
)
YT_TABLA = (
    "Contenido,Título del video,Hora de publicación del video,Duración,Vistas,Vistas interesadas,"
    "Suscriptores,Impresiones,Porcentaje de clics de las impresiones (%)\n"
    "Total,,,,6200,5000,12,0,\n"
    "6OKQ0wcJOa8,Aurora Double Kill: doble impacto | LoL,\"4 dic 2026\",0:00:20,\"2,1 K\",1800,5,9000,\"4,5\"\n"
)


def _preparar(tmp_path: Path) -> Path:
    base = tmp_path / "App"
    (base / "logs").mkdir(parents=True)
    pub = {
        "clips": {
            "Aurora 02-12/Clip_15_Double_Kill_con_Aurora_doble_impacto": {
                "youtube": {"estado": "publicado", "video_id": "6OKQ0wcJOa8", "fecha": "2026-12-04T08:00:00+00:00"},
                "tiktok": {"estado": "publicado", "url": "https://www.tiktok.com/@user/video/7300000000000000001",
                           "fecha": "2026-12-04T10:00:00+00:00"},
            }
        }
    }
    (base / "publicaciones.json").write_text(json.dumps(pub), encoding="utf-8")
    ev = {
        "tipo": "generado",
        "clip_archivo": str(base / "Clips_Listos" / "Aurora 02-12" / "Clip_15_Double_Kill_con_Aurora_doble_impacto" / "video.mp4"),
        "campeon": "Aurora", "duracion_s": 19.5, "gancho_overlay": "Se le fue de las manos.",
        "cta_overlay": "¿Flash o te quedabas?", "titulo_yt": "Aurora Double Kill: doble impacto | LoL",
        "fecha": "2026-12-04T07:00:00", "metricas": {},
    }
    (base / "logs" / "metricas_clips.jsonl").write_text(json.dumps(ev, ensure_ascii=False) + "\n", encoding="utf-8")
    return base


# ---------------------------------------------------------------- a) parseo
def test_parse_valores():
    assert ac.parse_numero("1.6K") == 1600
    assert ac.parse_numero("4,4 K") == 4400
    assert ac.parse_numero("1.234") == 1234
    assert ac.parse_numero("1,234.5") == 1234.5
    assert ac.parse_numero("-") is None
    assert ac.parse_porcentaje("12,5%") == 12.5
    assert ac.parse_duracion("0:00:20") == 20
    assert ac.parse_duracion("1:05") == 65
    assert ac.parse_fecha("4 dic 2026") == "2026-12-04"
    assert ac.parse_fecha("Dec 4, 2026") == "2026-12-04"
    assert ac.parse_fecha("04/12/2026") == "2026-12-04"


def test_parse_tiktok_content_excluye_total():
    r = ac.parsear_csv_texto(TIKTOK_CONTENT, "Content.csv")
    assert r["fuente"] == "tiktok"
    assert len(r["clips"]) == 2
    c = r["clips"][0]
    assert c["vistas"] == 4400 and c["likes"] == 1200 and c["compartidos"] == 12
    assert c["fecha_publicacion"] == "2026-12-04"


def test_parse_youtube_tabla():
    r = ac.parsear_csv_texto(YT_TABLA, "Datos de la tabla.csv")
    assert r["fuente"] == "youtube"
    assert len(r["clips"]) == 1
    c = r["clips"][0]
    assert c["video_id"] == "6OKQ0wcJOa8" and c["vistas"] == 2100 and c["duracion_s"] == 20
    assert c["vistas_interesadas"] == 1800 and c["ctr_pct"] == 4.5 and c["suscriptores"] == 5


def test_parse_overview_diario():
    txt = "Date,Video Views,Profile Views,Likes,Comments,Shares\nTotal,10,5,1,1,1\n2026-12-04,10,5,1,1,1\n"
    r = ac.parsear_csv_texto(txt, "Overview.csv")
    assert r["clips"] == [] and len(r["diario"]) == 1 and r["diario"][0]["vistas"] == 10


# ---------------------------------------------------------------- b) cruce + idempotencia
def test_importar_cruza_e_idempotente(tmp_path):
    base = _preparar(tmp_path)
    zpath = tmp_path / "export.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("Content.csv", TIKTOK_CONTENT)
        zf.writestr("Datos de la tabla.csv", YT_TABLA)
    r1 = ac.importar_csv(zpath, base_dir=base)
    assert r1["ok"] and r1["registros"] == 3 and r1["nuevos"] == 3
    assert r1["vinculados"] >= 2
    por_clave = {d["clave"]: d for d in r1["detalle"]}
    yt = por_clave["youtube:6OKQ0wcJOa8"]
    assert yt["vinculo"] == "video_id" and yt["campeon"] == "Aurora"
    assert yt["gancho_overlay"] == "Se le fue de las manos."
    tk = por_clave["tiktok:7300000000000000001"]
    assert tk["vinculo"] == "url" and tk["duracion_s"] == 19.5
    destino = base / "logs" / ac.ARCHIVO_IMPORTADO
    n_lineas = len(destino.read_text(encoding="utf-8").splitlines())
    r2 = ac.importar_csv(zpath, base_dir=base)
    assert r2["nuevos"] == 0 and r2["actualizados"] == 0 and r2["sin_cambios"] == 3
    assert len(destino.read_text(encoding="utf-8").splitlines()) == n_lineas == 3
    # La ruta real de métricas nunca se toca
    assert len((base / "logs" / "metricas_clips.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_importar_ruta_inexistente(tmp_path):
    r = ac.importar_csv(tmp_path / "nada.csv", base_dir=tmp_path)
    assert not r["ok"] and r["errores"]


# ---------------------------------------------------------------- c) insights
def _reg(vistas, dur, gancho, dia, campeon="Ahri", fuente="tiktok", n=[0]):
    n[0] += 1
    return {"tipo": ac.TIPO_CLIP, "fuente": fuente, "clave": f"{fuente}:{n[0]}", "vistas": vistas,
            "likes": vistas // 10, "comentarios": vistas // 100, "compartidos": vistas // 50,
            "duracion_s": dur, "gancho_overlay": gancho, "fecha_publicacion": dia, "campeon": campeon}


def test_insights_duracion_pregunta_y_ritmo():
    regs = [
        _reg(5000, 20, "¿La peleabas?", "2026-12-01"),
        _reg(4800, 21, "¿Flash o no?", "2026-12-02"),
        _reg(1000, 33, "Se definió rápido.", "2026-12-03", "Zed"),
        _reg(1200, 35, "Todo se descontroló.", "2026-12-04", "Zed"),
        _reg(900, 31, "Pelea enorme.", "2026-12-05", "Zed"),
        _reg(700, 30, "Jugada limpia.", "2026-12-06", "Zed"),
    ]
    # Tres clips el mismo día con peores resultados
    regs += [_reg(300, 30, "Otra más.", "2026-12-10", "Zed") for _ in range(3)]
    ins = ac.generar_insights_analytics(registros=regs)
    assert ins["hay_datos"] and ins["n_clips"] == len(regs)
    grupos_dur = {g["grupo"]: g for g in ins["por_duracion"]}
    assert grupos_dur["<=20s"]["n"] == 1 and grupos_dur["21-29s"]["n"] == 1
    grupos_gancho = {g["grupo"]: g for g in ins["por_gancho"]}
    assert grupos_gancho["pregunta"]["prom_vistas"] > grupos_gancho["descriptivo"]["prom_vistas"]
    frec = {g["grupo"]: g for g in ins["por_frecuencia"]}
    assert frec["3+/día"]["prom_vistas"] < frec["1-2/día"]["prom_vistas"]
    texto = " ".join(ins["recomendaciones"])
    assert "≤22 s" in texto and "pregunta" in texto and "3+ clips" in texto
    assert ins["resumen"]["engagement_pct"] > 0


def test_insights_sin_datos_fallback(tmp_path):
    ins = ac.generar_insights_analytics(base_dir=tmp_path)
    assert ins["hay_datos"] is False
    assert ins["recomendaciones"] and "importá" in ins["recomendaciones"][0].lower()
    pesos = ac.obtener_pesos_analytics(base_dir=tmp_path)
    assert pesos["hay_datos"] is False
    assert all(v == 1.0 for v in pesos["pesos_angulo"].values())


def test_pesos_y_conexion_con_estilo(tmp_path):
    regs = [_reg(5000, 20, "¿La peleabas?", "2026-12-01"), _reg(4000, 21, "¿Flash?", "2026-12-02"),
            _reg(500, 33, "Se definió.", "2026-12-03"), _reg(600, 34, "Se acabó.", "2026-12-04")]
    pesos = ac.obtener_pesos_analytics(registros=regs)
    assert pesos["hay_datos"] and pesos["pesos_gancho"]["pregunta"] > 1.0 > pesos["pesos_gancho"]["descriptivo"]
    import banco_estilo
    import titulos_ia
    assert banco_estilo.obtener_pesos_analytics(tmp_path)["hay_datos"] is False
    base = titulos_ia.puntuar_candidato_copy("¿La peleabas?", {}, angulo_objetivo="reaccion")
    con = titulos_ia.puntuar_candidato_copy("¿La peleabas?", {}, angulo_objetivo="reaccion", pesos_analytics=pesos)
    assert con > base
    assert titulos_ia.puntuar_candidato_copy("¿La peleabas?", {}, angulo_objetivo="reaccion",
                                              pesos_analytics=ac.pesos_neutros()) == base


# ---------------------------------------------------------------- d) cadencia + asesor IA
def test_parse_fecha_hora():
    dt_iso = ac.parse_fecha_hora("2026-12-04T18:30:00+00:00")
    assert dt_iso is not None and dt_iso.tzinfo is None
    dt_sp = ac.parse_fecha_hora("2026-12-04 19:15")
    assert dt_sp is not None and dt_sp.hour == 19 and dt_sp.minute == 15
    dt_ar = ac.parse_fecha_hora("04/12/2026 21:05:10")
    assert dt_ar is not None and dt_ar.day == 4 and dt_ar.month == 12 and dt_ar.hour == 21
    # Fechas sin hora deben devolver None (no inventar 00:00)
    assert ac.parse_fecha_hora("2026-12-04") is None
    assert ac.parse_fecha_hora("4 dic 2026") is None
    assert ac.parse_fecha_hora("-") is None


def test_insights_cadencia_y_fusion_youtube_sin_duplicar(tmp_path):
    base = _preparar(tmp_path)
    regs_csv = [
        {
            "tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "youtube:6OKQ0wcJOa8",
            "video_id": "6OKQ0wcJOa8", "titulo": "Aurora Double Kill",
            "vistas": 2000, "likes": 150, "comentarios": 10,
            "fecha_publicacion": "2026-12-04", "fecha_hora_publicacion": "2026-12-04T14:00",
        },
        {
            "tipo": ac.TIPO_CLIP, "fuente": "youtube", "clave": "youtube:BBBBBBBBBBB",
            "video_id": "BBBBBBBBBBB", "titulo": "Zed outplay",
            "vistas": 1200, "likes": 80, "comentarios": 5,
            "fecha_publicacion": "2026-12-04", "fecha_hora_publicacion": "2026-12-04T19:00",
        },
    ]
    videos_yt = [
        # Ya existe -> actualiza vistas sin duplicar
        {"id": "6OKQ0wcJOa8", "titulo": "Aurora Double Kill", "fecha": "2026-12-04",
         "published_at": "2026-12-04T14:00:00", "vistas": 2600, "likes": 200, "comentarios": 15,
         "url": "https://www.youtube.com/shorts/6OKQ0wcJOa8"},
        # Nuevo desde YT API
        {"id": "CCCCCCCCCCC", "titulo": "Ahri clutch", "fecha": "2026-12-05",
         "published_at": "2026-12-05T20:00:00", "vistas": 4000, "likes": 400, "comentarios": 25,
         "url": "https://www.youtube.com/shorts/CCCCCCCCCCC"},
        {"id": "DDDDDDDDDDD", "titulo": "Jinx pentakill", "fecha": "2026-12-06",
         "published_at": "2026-12-06T21:00:00", "vistas": 3800, "likes": 320, "comentarios": 18,
         "url": "https://www.youtube.com/shorts/DDDDDDDDDDD"},
    ]
    ins = ac.generar_insights_analytics(
        registros=regs_csv,
        videos_youtube=videos_yt,
        publicaciones_path=base / "publicaciones.json",
        metricas_path=base / "logs" / "metricas_clips.jsonl",
    )
    assert ins["hay_datos"] is True
    assert ins["n_clips"] == 4  # no duplicó 6OKQ0wcJOa8
    cad = ins["cadencia"]
    assert {g["grupo"] for g in cad["por_volumen_dia"]} == {"1/día", "2/día"}
    assert {g["grupo"] for g in cad["por_espaciado"]} == {"3-6h", "12h+ / otro día"}
    assert {g["grupo"] for g in cad["por_franja"]} == {"Tarde (12-18)", "Noche (18-24)"}
    assert len(cad["por_dia_semana"]) == 3
    hab = cad["habito"]
    assert hab["dias_activos"] == 3
    assert hab["n_con_hora"] == 4
    assert hab["intervalo_mediano_h"] == 5.0
    assert hab["muestra_nivel"] == "baja"


def test_generar_plan_estrategia_ia_y_fallbacks():
    # 1) Sin datos -> no llama al LLM
    llamado = []
    ins_vacio = ac.generar_insights_analytics(registros=[])
    p_vacio = ac.generar_plan_estrategia_ia(
        insights=ins_vacio,
        config_publicador={"max_publicaciones_dia": 2, "intervalo_horas": 4},
        llm_fn=lambda pr: llamado.append(pr) or "{}",
    )
    assert llamado == []
    assert p_vacio["origen"] == "local"
    assert p_vacio["aviso_muestra"]

    # 2) Con datos + LLM mock (verifica prompt < 3500 chars y clamping de enteros)
    regs = [
        _reg(5000, 20, "¿La peleabas?", "2026-12-01"),
        _reg(4200, 21, "¿Flash?", "2026-12-02"),
        _reg(1500, 32, "Se definió.", "2026-12-03"),
        _reg(1100, 34, "Pelea.", "2026-12-04"),
    ]
    ins = ac.generar_insights_analytics(registros=regs)
    prompt = ac.construir_prompt_estrategia_ia(ins, {"max_publicaciones_dia": 2, "intervalo_horas": 4})
    assert len(prompt) < 3500

    respuesta_mock = json.dumps({
        "diagnostico": "Tus clips cortos con pregunta tiran el doble de vistas.",
        "clips_dia_yt": 99,
        "clips_dia_tt": 0,
        "intervalo_horas": 1,
        "franja_recomendada": "Noche (19-23)",
        "dias_fuertes": ["Lun", "Mar", "Mié", "Jue"],
        "acciones_repetir": ["A", "B", "C", "D"],
        "acciones_evitar": ["X", "Y", "Z"],
        "aviso_muestra": "Solo 4 clips, tomalo como guía.",
    })
    p_ia = ac.generar_plan_estrategia_ia(
        insights=ins,
        config_publicador={"max_publicaciones_dia": 2, "intervalo_horas": 4},
        llm_fn=lambda _pr: (respuesta_mock, "mock/flash"),
    )
    assert p_ia["origen"] == "ia"
    assert p_ia["modelo"] == "mock/flash"
    assert p_ia["clips_dia_yt"] == 6
    assert p_ia["clips_dia_tt"] == 1
    assert p_ia["intervalo_horas"] == 2
    assert len(p_ia["dias_fuertes"]) == 3
    assert len(p_ia["acciones_repetir"]) == 3
    assert len(p_ia["acciones_evitar"]) == 2

    # 3) Fallback local si el LLM falla o devuelve None
    p_fb = ac.generar_plan_estrategia_ia(
        insights=ins,
        config_publicador={"max_publicaciones_dia": 2, "intervalo_horas": 4},
        llm_fn=lambda _pr: None,
    )
    assert p_fb["origen"] == "local"
    assert p_fb.get("nota_ia")

    def _boom(_pr):
        raise RuntimeError("offline")

    p_err = ac.generar_plan_estrategia_ia(
        insights=ins,
        config_publicador={"max_publicaciones_dia": 2, "intervalo_horas": 4},
        llm_fn=_boom,
    )
    assert p_err["origen"] == "local"
    assert p_err.get("nota_ia")


def test_generar_plan_estrategia_ia_reintenta_json_truncado_con_thinking_budget_0(monkeypatch):
    import ia_clientes

    llamadas = []

    def _fake_llm_chat(prompt, **kwargs):
        llamadas.append((prompt, dict(kwargs), set(kwargs.get("excluir") or ())))
        if len(llamadas) == 1:
            return '{"diagnostico": "truncado', "gemini/gemini-3.6-flash"
        return (
            json.dumps({
                "diagnostico": "Con 4 clips rinde mejor el formato corto con pregunta.",
                "clips_dia_yt": 2,
                "clips_dia_tt": 2,
                "intervalo_horas": 4,
                "franja_recomendada": "Noche (18-24)",
                "dias_fuertes": ["Lun"],
                "acciones_repetir": ["Usar pregunta"],
                "acciones_evitar": ["Evitar 3+/día"],
                "aviso_muestra": "Muestra chica.",
            }),
            "gemini/gemini-3.5-flash-lite",
        )

    monkeypatch.setattr(ia_clientes, "_llm_chat", _fake_llm_chat)

    regs = [
        _reg(5000, 20, "¿La peleabas?", "2026-12-01"),
        _reg(4200, 21, "¿Flash?", "2026-12-02"),
        _reg(1500, 32, "Se definió.", "2026-12-03"),
        _reg(1100, 34, "Pelea.", "2026-12-04"),
    ]
    ins = ac.generar_insights_analytics(registros=regs)
    plan = ac.generar_plan_estrategia_ia(
        insights=ins,
        config_publicador={"max_publicaciones_dia": 2, "intervalo_horas": 4},
    )

    assert len(llamadas) == 2
    assert llamadas[0][1]["thinking_budget"] == 0
    assert llamadas[0][1]["preferir_flash"] is True
    assert llamadas[0][1]["max_tokens"] >= 2048
    assert "gemini/gemini-3.6-flash" in llamadas[1][2]
    assert plan["origen"] == "ia"
    assert plan["modelo"] == "gemini/gemini-3.5-flash-lite"


def test_resumir_cadencia_legible():
    # Sin datos -> lista vacía
    assert ac.resumir_cadencia_legible(ac.generar_insights_analytics(registros=[])) == []

    # Con datos incluyendo bucket aislado n=1 -> prioriza n>=2 y no expone 'n='
    ins = {
        "hay_datos": True,
        "n_clips": 25,
        "resumen": {"prom_vistas": 700.0},
        "cadencia": {
            "por_volumen_dia": [
                {"grupo": "1/día", "n": 10, "prom_vistas": 300.0},
                {"grupo": "2/día", "n": 12, "prom_vistas": 800.0},
            ],
            "por_espaciado": [
                {"grupo": "<3h", "n": 6, "prom_vistas": 1400.0},
                {"grupo": "3-6h", "n": 1, "prom_vistas": 9999.0},  # aislado, debe ignorarse
                {"grupo": "12h+ / otro día", "n": 9, "prom_vistas": 700.0},
            ],
            "por_franja": [
                {"grupo": "Madrugada (00-06)", "n": 6, "prom_vistas": 1463.0},
                {"grupo": "Tarde (12-18)", "n": 3, "prom_vistas": 250.0},
            ],
            "por_dia_semana": [
                {"grupo": "Sáb", "n": 4, "prom_vistas": 1200.0},
                {"grupo": "Lun", "n": 5, "prom_vistas": 900.0},
                {"grupo": "Mar", "n": 4, "prom_vistas": 200.0},
            ],
        },
    }
    res = ac.resumir_cadencia_legible(ins)
    assert len(res) == 3
    por_tit = dict(res)
    assert "Ritmo diario" in por_tit and "vistas" in por_tit["Ritmo diario"]
    assert "2/día" in por_tit["Ritmo diario"] and "800" in por_tit["Ritmo diario"]
    assert "Tiempo entre clips" in por_tit
    assert "menos de 3 horas" in por_tit["Tiempo entre clips"]
    assert "9.999" not in por_tit["Tiempo entre clips"]  # ignoró bucket aislado n=1
    assert "Horario y días" in por_tit and "Madrugada (00-06)" in por_tit["Horario y días"]
    assert "Sáb" in por_tit["Horario y días"] and "Lun" in por_tit["Horario y días"]
    for _, frase in res:
        assert "n=" not in frase
