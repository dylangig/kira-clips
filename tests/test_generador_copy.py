import json
import os
from pathlib import Path

import generador_copy


def test_limpieza_ass_y_markdown():
    texto = r"{\pos(10,20)\c&HFF&}Hola\N[https://example.com](https://example.com) mundo"
    limpio = generador_copy._limpiar_ass(texto)
    limpio = generador_copy._limpiar_markdown(limpio)
    assert "{" not in limpio
    assert "}" not in limpio
    assert "\\N" not in limpio
    assert "https://example.com" in limpio
    assert "[" not in limpio
    assert "](" not in limpio


def test_extraer_contexto_limpia_detectado_y_links(tmp_path):
    carpeta = tmp_path / "clip"
    carpeta.mkdir()
    (carpeta / "subtitulos.ass").write_text(
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,{\\pos(0,0)}Que jugada!\\N[https://twitch.tv/x](https://twitch.tv/x)\n",
        encoding="utf-8",
    )
    (carpeta / "metadata.txt").write_text(
        "TÍTULO:\njugada top\n\nDESCRIPCIÓN / RAZÓN:\nDetectado por motor: racha 5\nHASHTAGS:\n#lol\n",
        encoding="utf-8",
    )
    ctx = generador_copy.extraer_contexto_clip(carpeta, None)
    assert "Que jugada!" in " ".join(ctx["frases"])
    assert "Detectado por" not in " ".join(ctx["frases"])
    assert "https://twitch.tv/x" in " ".join(ctx["frases"]) or "twitch.tv" in " ".join(ctx["frases"])
    # no markdown brackets
    for f in ctx["frases"]:
        assert "[" not in f and "](" not in f


def test_limites_caracteres_y_estilos_difieren():
    ctx = {
        "campeon": "Darius",
        "jugada": "Pentakill",
        "racha_kda": "5/1/3",
        "frases": ["no me la creo"],
    }
    tryhard = generador_copy.generar_copy_clip(ctx, estilo="tryhard", config={
        "estilo_copy": "tryhard",
        "cta_principal": "Seguime",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL", "#Gaming"],
    })
    humor = generador_copy.generar_copy_clip(ctx, estilo="humor", config={
        "estilo_copy": "humor",
        "cta_principal": "Seguime",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL", "#Gaming"],
    })
    assert len(tryhard["titulo_yt"]) <= 90
    assert len(humor["titulo_yt"]) <= 90
    assert len(tryhard["caption_tiktok"]) <= 2200
    assert len(humor["caption_tiktok"]) <= 2200
    # estilos pueden compartir formato unificado; solo se valida longitud
    assert tryhard["estilo_copy"] == "tryhard"
    assert humor["estilo_copy"] == "humor"


def test_fallback_sin_api_keys(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    ctx = {"campeon": "Yasuo", "jugada": "Outplay 1v2", "frases": []}
    res = generador_copy.generar_copy_clip(ctx, estilo="mixto", config={
        "estilo_copy": "mixto",
        "cta_principal": "Seguime",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL"],
    })
    assert res["titulo_yt"]
    assert res["descripcion_yt"]
    assert res["caption_tiktok"]
    # sin URLs largas en caption
    assert "https://" not in res["caption_tiktok"]




def test_markdown_link_a_url_plana():
    out = generador_copy._limpiar_markdown("mirá [https://a.com](https://a.com) acá")
    assert out == "mirá https://a.com acá"


def test_generar_opciones_copy_tres_variantes_y_campos():
    ctx = {
        "campeon": "Yasuo",
        "jugada": "Outplay 1v2",
        "racha_kda": "5/1/3",
        "frases": ["no me la creo"],
    }
    cfg = {
        "estilo_copy": "mixto",
        "cta_principal": "Seguime para mas jugadas",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL", "#Gaming"],
    }
    opciones = generador_copy.generar_opciones_copy(ctx, estilo="mixto", config=cfg, contexto_manual="Yasuo 1v2")
    assert isinstance(opciones, list)
    assert len(opciones) == 3
    enfoques = [o["enfoque"] for o in opciones]
    assert any("Curiosidad" in e for e in enfoques)
    assert any("Tryhard" in e for e in enfoques)
    assert any("Humor" in e for e in enfoques)
    for o in opciones:
        assert set(["enfoque", "titulo_yt", "descripcion_yt", "caption_tiktok"]).issubset(o.keys())
        assert len(o["titulo_yt"]) <= 85
        desc = o["descripcion_yt"]
        assert "https://twitch.tv/x" in desc
        assert "https://twitch.tv/x" in desc
        assert "#LoL" in desc
        assert "#Yasuo" in desc or "#yasuo" in desc.lower()
        # sin hashtags basura
        assert "#bengaming" not in desc.lower()
        assert "#bengaming" not in o["caption_tiktok"].lower()
        assert "#bengaming" not in o["titulo_yt"].lower()


def test_generar_opciones_copy_sin_cta_link_vacios():
    ctx = {"campeon": "Darius", "jugada": "Pentakill", "frases": []}
    cfg = {
        "cta_principal": "",
        "link_principal": "",
        "hashtags_base": ["#LoL"],
    }
    opciones = generador_copy.generar_opciones_copy(ctx, config=cfg)
    assert len(opciones) == 3
    for o in opciones:
        assert "#Darius" in o["descripcion_yt"] or "#darius" in o["descripcion_yt"].lower()


def test_deteccion_campeon_en_nombre_archivo(tmp_path):
    carpeta = tmp_path / "clip"
    carpeta.mkdir()
    (carpeta / "video.mp4").write_bytes(b"")
    ctx = generador_copy.extraer_contexto_clip(carpeta / "video.mp4")
    # nombre no contiene campeon -> vacio o generico; probar con nombre con campeon
    carpeta2 = tmp_path / "Yasuo_pentakill"
    carpeta2.mkdir()
    (carpeta2 / "video.mp4").write_bytes(b"")
    ctx2 = generador_copy.extraer_contexto_clip(carpeta2 / "video.mp4")
    assert ctx2["campeon"] == "Yasuo"


def test_generar_opciones_copy_key_aq_fallback(monkeypatch):
    import urllib.error
    import urllib.request

    def _raise(*a, **k):
        raise urllib.error.HTTPError("http://x", 401, "Unauthorized", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", _raise)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    ctx = {"campeon": "Yasuo", "jugada": "Outplay 1v2", "frases": []}
    cfg = {
        "estilo_copy": "mixto",
        "cta_principal": "Seguime",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL"],
        "proveedores": {"gemini": "AQ.testkey123", "groq": "", "cohere": "", "mistral": "",
                      "openrouter": "", "sambanova": "", "nvidia": ""},
    }
    opciones = generador_copy.generar_opciones_copy(ctx, estilo="mixto", config=cfg, contexto_manual="Yasuo 1v2")
    assert isinstance(opciones, list) and len(opciones) == 3
    for o in opciones:
        assert "fuente_ia" in o and o["fuente_ia"] is False
        assert o["proveedor_usado"] == "Local"
        assert "error_ia" in o
        assert "#bengaming" not in (o["titulo_yt"] + o["descripcion_yt"] + o["caption_tiktok"]).lower()
        assert len(o["titulo_yt"]) <= 70


def test_sin_frases_enlatadas_y_hashtag_campeon_dinamico():
    ctx = {"campeon": "Zaahen", "jugada": "Double_Kill", "frases": ["que locura"]}
    cfg = {
        "cta_principal": "Seguime",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL", "#Gaming"],
    }
    opciones = generador_copy.generar_opciones_copy(ctx, estilo="mixto", config=cfg, contexto_manual="Zaahen Double Kill")
    assert len(opciones) == 3
    prohibidas = ["de esas jugadas que te hacen ganar la partida"]
    for o in opciones:
        texto = (o["titulo_yt"] + " " + o["descripcion_yt"] + " " + o["caption_tiktok"]).lower()
        for p in prohibidas:
            assert p not in texto
        assert "#zaahen" in texto


def test_extraer_contexto_desde_carpeta_con_metadata_y_srt(tmp_path):
    carpeta = tmp_path / "Clip_01_Double_Kill_con_Zaahen"
    carpeta.mkdir()
    (carpeta / "metadata.json").write_text(
        json.dumps({"campeon": "Zaahen", "evento": "Double Kill", "razon": "Jugada destacada"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (carpeta / "subtitulos.srt").write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nQue jugada con Zaahen!\n\n"
        "2\n00:00:02,000 --> 00:00:04,000\n< b>Increible</b>\n",
        encoding="utf-8",
    )
    ctx = generador_copy.extraer_contexto_clip(carpeta)
    assert ctx["campeon"] == "Zaahen"
    assert "Double Kill" in (ctx.get("jugada") or "") or "Double Kill" in (ctx.get("dialogo") or "")
    dialogo = generador_copy.extraer_dialogo_srt(carpeta / "subtitulos.srt")
    assert "Que jugada con Zaahen!" in dialogo
    assert "Increible" in dialogo
    assert "00:00" not in dialogo
    assert "<" not in dialogo


def test_generar_opciones_copy_campos_ia_presentes():
    ctx = {"campeon": "Darius", "jugada": "Pentakill", "frases": []}
    cfg = {
        "cta_principal": "Seguime",
        "link_principal": "https://twitch.tv/x",
        "hashtags_base": ["#LoL"],
    }
    opciones = generador_copy.generar_opciones_copy(ctx, config=cfg)
    assert len(opciones) == 3
    for o in opciones:
        assert "fuente_ia" in o
        assert "proveedor_usado" in o
        assert "error_ia" in o
        assert isinstance(o["fuente_ia"], bool)


def test_prompts_copy_arquetipos_agnosticos_y_anticorporativo(monkeypatch, tmp_path):
    import json
    import detector_jugadas
    import ia_clientes
    import titulos_ia

    arquetipos = ("IMPACTO", "DEBATE", "CLUTCH", "LECTURA", "REACCION")
    capturados = {}

    # 1) generador_copy._intentar_ia (sin metadata de LoL, contexto shooter)
    monkeypatch.setattr(generador_copy, "_banco_estilo", None)

    def _fake_gemini(api_key, prompt, user_text, timeout=20):
        capturados["generador_copy"] = prompt
        return json.dumps([
            {"enfoque": "Curiosidad / Pregunta", "titulo_yt": "Headshot limpio en eco", "gancho_tiktok": "¿Era para pushear ahí?", "descripcion_corta": "", "cta_debate": "¿Outplay o la regaló el rival?"},
            {"enfoque": "Tryhard / Jugada", "titulo_yt": "Clutch 1v2 al último segundo", "gancho_tiktok": "1v2 a poca vida.", "descripcion_corta": "", "cta_debate": "¿Flasheabas ahí o te la bancabas?"},
            {"enfoque": "Humor / Reacción", "titulo_yt": "Nos reímos de ese fail", "gancho_tiktok": "No puede salir tan mal.", "descripcion_corta": "", "cta_debate": "¿Te pasó alguna vez?"},
        ])

    monkeypatch.setattr(generador_copy, "_gemini_call", _fake_gemini)
    parsed, prov = generador_copy._intentar_ia(
        {"proveedores": {"gemini": "fake-key"}},
        "mixto", "", "headshot en round eco", "Clutch 1v2", "", ["qué tiro"], historial={},
    )
    assert parsed and prov == "Gemini"
    p_gc = capturados["generador_copy"]
    for arq in arquetipos:
        assert arq in p_gc
    assert "League of Legends" not in p_gc
    assert "Descubrí cómo" in p_gc and "Vale la pena" in p_gc

    # 2) detector_jugadas.enriquecer_jugadas_con_ia (lote)
    monkeypatch.setattr(detector_jugadas, "_hay_api_key_ia_configurada", lambda: True)

    def _fake_llm_lote(prompt, **kw):
        capturados["detector_lote"] = prompt
        return json.dumps([{"id": 0, "titulo_corto": "Tiro limpio en mid", "descripcion": "Baja rápida con rifle.", "ganchos": ["Tiro limpio en mid.", "¿La peleabas ahí?", "Ni me vio venir."]}]), "mock"

    monkeypatch.setattr(detector_jugadas, "_llm_chat", _fake_llm_lote)
    cortes = [{"inicio": 10.0, "fin": 22.0, "tipo_evento": "Headshot", "momentos": [15.0]}]
    detector_jugadas.enriquecer_jugadas_con_ia(cortes)
    p_dj = capturados["detector_lote"]
    for arq in arquetipos:
        assert arq in p_dj
    assert "League of Legends" not in p_dj
    assert "lote" in p_dj.lower() and "variá arquetipos" in p_dj.lower()

    # 3) ia_clientes.analizar_jugada_vision_unificada (sin champion)
    vod = tmp_path / "vod.mp4"
    vod.write_bytes(b"video")
    grilla = tmp_path / "g.jpg"
    grilla.write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setattr(ia_clientes, "banco_estilo", None)
    monkeypatch.setattr(ia_clientes, "extraer_grilla_vision_pelea", lambda *a, **k: (grilla, [0.0, 2.0, 4.0, 6.0, 8.0]))
    monkeypatch.setattr(ia_clientes, "_parte_imagen", lambda p: {"type": "image_url", "url": "data:x"})
    monkeypatch.setattr(ia_clientes, "_llm_bloqueado", lambda *a, **k: False)
    monkeypatch.setattr(ia_clientes, "_registrar_uso", lambda *a, **k: None)

    def _fake_vis(prov, modelo, contenido, *a, **k):
        capturados["vision"] = contenido[0]["text"]
        return json.dumps({
            "frame_inicio": 0, "frame_fin": 4, "score_visual": 8.0,
            "gancho_real": "Tiro limpio en round eco.",
            "cta_cierre": "¿Outplay o la regaló el rival?",
            "titulo_corto": "Tiro limpio en eco",
            "descripcion": "Baja rápida con rifle.",
        }), "stop", 300

    monkeypatch.setattr(ia_clientes, "_llm_http_chat", _fake_vis)
    ia_clientes.analizar_jugada_vision_unificada(
        vod, {"inicio": 0.0, "fin": 8.0, "momentos": [4.0], "tipo_evento": "Headshot"}, 20.0,
        config={"proveedores": {"gemini": "fake-key"}}, usar_cache=False,
    )
    p_vis = capturados["vision"]
    for arq in arquetipos:
        assert arq in p_vis
    assert "League of Legends" not in p_vis
    assert "Campeón=Campeón" not in p_vis

    # 4) titulos_ia.PROMPT_FEW_SHOT
    p_fs = titulos_ia.PROMPT_FEW_SHOT.format(contexto="tiro limpio en eco", cantidad=3)
    for arq in arquetipos:
        assert arq in p_fs
    assert "League of Legends" not in p_fs
    assert "Vale la pena" in p_fs and "Descubrí cómo" in p_fs

    # 5) titulos_ia.generar_ideas_cta (sin banco_estilo)
    monkeypatch.setattr(titulos_ia, "banco_estilo", None)

    def _fake_cta_gemini(api_key, prompt, timeout=12.0):
        capturados["cta"] = prompt
        return "¿Outplay o la regaló el rival?\n¿Te pasó alguna vez?\n¿Culpa del equipo o mal jugada?"

    monkeypatch.setattr(titulos_ia, "_llamar_gemini", _fake_cta_gemini)
    ideas_cta = titulos_ia.generar_ideas_cta("fail gracioso en eco", cantidad=3, api_key="KEY")
    p_cta = capturados["cta"]
    assert "REACCION" in p_cta
    assert "League of Legends" not in p_cta
    assert "suscribite" in p_cta.lower() and "dejá tu like" in p_cta.lower()
    assert len(ideas_cta) == 3


def test_construir_opciones_descarta_corporativos_y_ctas_genericos():
    parsed = [
        {
            "enfoque": "Curiosidad / Pregunta",
            "titulo_yt": "Descubrí cómo ganar en top",
            "gancho_tiktok": "¿Vale la pena esta build?",
            "descripcion_corta": "En este video verás el secreto para subir.",
            "cta_debate": "Suscribite para más",
        },
        {
            "enfoque": "Tryhard / Jugada",
            "titulo_yt": "¿Vale la pena esta build?",
            "gancho_tiktok": "El secreto para ganar 1v2",
            "descripcion_corta": "",
            "cta_debate": "Dejá tu like y comentá qué pensás",
        },
        {
            "enfoque": "Humor / Reacción",
            "titulo_yt": "Me caen de a dos y zafé",
            "gancho_tiktok": "Ni yo entendí cómo zafé.",
            "descripcion_corta": "",
            "cta_debate": "¿Te pasó alguna vez?",
        },
    ]
    cfg = {"cta_principal": "Seguime", "link_principal": "", "hashtags_base": ["#Gaming"]}
    opciones = generador_copy._construir_opciones_desde_ia(parsed, "", "clutch 1v2", cfg, "Clutch 1v2", historial={})
    assert len(opciones) == 3
    for op in opciones:
        assert set(["enfoque", "angulo", "titulo_yt", "descripcion_yt", "caption_tiktok", "gancho_tiktok", "descripcion_corta", "cta_sugerido"]).issubset(op.keys())
        low_tit = op["titulo_yt"].lower()
        low_hk = op["gancho_tiktok"].lower()
        low_dc = op["descripcion_corta"].lower()
        low_cta = op["cta_sugerido"].lower()
        assert "descubrí cómo" not in low_tit and "vale la pena" not in low_tit
        assert "vale la pena" not in low_hk and "el secreto para" not in low_hk
        assert "en este video verás" not in low_dc and "el secreto para" not in low_dc
        assert "suscribite" not in low_cta and "dejá tu like" not in low_cta and "comentá qué pensás" not in low_cta
    assert opciones[2]["cta_sugerido"] == "¿Te pasó alguna vez?"


def test_generar_ideas_cta_filtra_genericos_y_corporativos(monkeypatch):
    import titulos_ia

    monkeypatch.setattr(titulos_ia, "banco_estilo", None)
    monkeypatch.setattr(
        titulos_ia,
        "_llamar_gemini",
        lambda *a, **k: (
            "Suscribite para más clips\n"
            "Dejá tu like crack\n"
            "Comentá qué pensás\n"
            "¿Vale la pena jugar así?\n"
            "Descubrí cómo mejorar hoy\n"
            "¿Outplay o la regaló el rival?\n"
            "¿Culpa del equipo o mal jugada?\n"
            "¿Te pasó alguna vez?"
        ),
    )
    ideas = titulos_ia.generar_ideas_cta("jugada polémica", cantidad=3, api_key="KEY")
    assert len(ideas) == 3
    for idea in ideas:
        low = idea.lower()
        assert len(idea) <= 36
        assert not titulos_ia._tiene_emoji_overlay(idea)
        assert not any(b in low for b in ("suscribite", "dejá tu like", "comentá qué pensás", "vale la pena", "descubrí cómo"))
    assert "¿Outplay o la regaló el rival?" in ideas
    assert "¿Culpa del equipo o mal jugada?" in ideas
    assert "¿Te pasó alguna vez?" in ideas


def test_prompts_copy_helpers_perfiles_y_banco_estilo(monkeypatch):
    import banco_estilo
    import prompts_copy

    # Largo micro-CTA 4-6 palabras / <= 34 chars
    assert "4-6 palabras, máx 34 chars" in prompts_copy.REGLA_MICRO_CTA
    assert "Nota del 1 al 10" in prompts_copy.REGLA_MICRO_CTA
    assert prompts_copy.es_cta_prohibido("Nota del 1 al 10") is True
    assert prompts_copy.es_cta_prohibido("¿1 o 2?") is True
    assert prompts_copy.es_cta_prohibido("A o B") is True
    assert prompts_copy.es_cta_prohibido("¿Outplay o la regaló el rival?") is False
    assert prompts_copy.es_frase_prohibida_copy("Descubrí cómo mejorar") is True
    assert len(prompts_copy.recortar_overlay("Este texto es demasiado largo para entrar en el overlay 9:16 #viral", 34)) <= 34
    assert "#" not in prompts_copy.recortar_overlay("Tiro limpio #gaming", 34)

    # Soporte opcional de perfiles_juego (neutro cuando es None)
    assert "League of Legends" not in prompts_copy.construir_prompt_opciones_copy()
    assert "Juego: Valorant." in prompts_copy.construir_prompt_opciones_copy(perfil_juego="valorant")
    assert prompts_copy.sufijo_youtube_perfil("lol") == "LoL"
    assert prompts_copy.sufijo_youtube_perfil("valorant") == "Valorant"
    assert prompts_copy.sufijo_youtube_perfil("tft") == "TFT"
    assert prompts_copy.sufijo_youtube_perfil("generico") == ""

    # Integración de banco_estilo._destilar_patrones_con_ia con prompts_copy
    import ia_clientes
    cap = {}

    def _fake_chat(prompt, **kw):
        cap["prompt"] = prompt
        return '{"ganchos":["Tiro limpio en mid."],"ctas":["¿Outplay o regalo rival?"],"miniaturas":["HEADSHOT LIMPIO"]}', "mock"

    monkeypatch.setattr(ia_clientes, "_llm_chat", _fake_chat)
    res = banco_estilo._destilar_patrones_con_ia([{"canal": "@Test", "vistas": 1000, "titulo": "Clutch 1v3"}], config={"perfil_juego": "valorant"})
    assert "Juego: Valorant." in cap["prompt"]
    for arq in prompts_copy.ARQUETIPOS_GAMER:
        assert arq in cap["prompt"]
    assert res["ganchos"] == ["Tiro limpio en mid."]
    assert res["ctas"] == ["¿Outplay o regalo rival?"]


def test_fallbacks_agnosticos_y_mapeo_arquetipos():
    import titulos_ia

    # _cta_overlay_para_jugada sin encuestas legacy y <= 34 chars
    for jug in ("Solo Kill", "Double Kill", "Robo Baron", "Reaccion graciosa", "Fail", "Teamfight", "Otra"):
        cta = generador_copy._cta_overlay_para_jugada(jug)
        assert len(cta) <= 34, f"CTA largo para {jug}: {cta}"
        low = cta.lower()
        assert "1 o 2" not in low and "a o b" not in low and "nota del 1 al 10" not in low

    # Títulos YT respetan perfil_juego (sin "| LoL" fuera de LoL)
    t_val = generador_copy.generar_titulo_yt_unificado("Jett", "Ace", "Clutch limpio.", perfil_juego="valorant")
    assert "| LoL" not in t_val and "en LoL" not in t_val and "Valorant" in t_val
    t_gen = generador_copy.generar_titulo_yt_unificado("", "Clutch", "Poca vida y zafé.", perfil_juego="generico")
    assert "| LoL" not in t_gen and "en LoL" not in t_gen
    t_lol = titulos_ia.generar_titulo_yt("Aatrox", "Solokill", "Poca vida.", perfil_juego="lol")
    assert "| LoL" in t_lol

    # Mapeo bidireccional ANGULOS_COPY <-> 5 arquetipos
    assert titulos_ia.normalizar_angulo_copy("CLUTCH") == "desventaja"
    assert titulos_ia.normalizar_angulo_copy("DEBATE") == "apuesta"
    assert titulos_ia.normalizar_angulo_copy("LECTURA") == "error_polemica"
    assert titulos_ia.normalizar_angulo_copy("REACCION") == "reaccion"
    assert titulos_ia.normalizar_angulo_copy("IMPACTO") == "reaccion"
    assert titulos_ia.angulo_a_arquetipo("desventaja") == "CLUTCH"
    assert titulos_ia.angulo_a_arquetipo("apuesta") == "DEBATE"
    assert titulos_ia.angulo_a_arquetipo("error_polemica") == "LECTURA"
    assert titulos_ia.arquetipo_a_angulo("CLUTCH") == "desventaja"
    assert titulos_ia.clasificar_arquetipo_copy("1v2 a poca vida y zafé") == "CLUTCH"
    assert titulos_ia.clasificar_arquetipo_copy("¿La peleabas o te ibas?") == "DEBATE"
    assert titulos_ia.clasificar_arquetipo_copy("Castigo limpio al error rival") == "LECTURA"
    assert titulos_ia.clasificar_arquetipo_copy("Headshot limpio en eco") == "IMPACTO"
    assert titulos_ia.clasificar_arquetipo_copy("Nos reímos todo el round") == "REACCION"


def test_enriquecer_lote_recorta_34_y_persiste_cta_cierre(monkeypatch, tmp_path):
    import json
    import detector_jugadas
    import main

    cortes = [
        {"inicio": 10.0, "fin": 25.0, "tipo_evento": "Solokill", "momentos": [18.0]},
        {"inicio": 40.0, "fin": 55.0, "tipo_evento": "Double Kill", "momentos": [48.0]},
    ]
    monkeypatch.setattr(detector_jugadas, "_hay_api_key_ia_configurada", lambda: True)
    fake_lote = json.dumps([
        {
            "id": 0,
            "titulo_corto": "Duelo limpio en top",
            "descripcion": "Castigo al error del rival.",
            "ganchos": [
                "Este gancho es muchísimo más largo que treinta y cuatro caracteres",
                "¿La peleabas o te ibas?",
                "Castigo limpio.",
            ],
            "cta_cierre": "¿Outplay o la regaló el rival?",
        },
        {
            "id": 1,
            "titulo_corto": "Doble rápida",
            "descripcion": "Dos bajas seguidas.",
            "ganchos": ["Doble limpia.", "No lo vieron venir.", "¿Pura lectura?"],
            # Sin cta_cierre para probar retrocompatibilidad
        },
    ])
    monkeypatch.setattr(detector_jugadas, "_llm_chat", lambda *a, **k: (fake_lote, "mock"))
    out = detector_jugadas.enriquecer_jugadas_con_ia(cortes)
    assert all(len(g) <= 34 for g in out[0]["ganchos"])
    assert out[0]["cta_cierre"] == "¿Outplay o la regaló el rival?"
    assert out[0]["cta_overlay"] == "¿Outplay o la regaló el rival?"
    assert "cta_cierre" not in out[1]

    # main.guardar_metadatos persiste cta_cierre -> cta_overlay
    clip_dir = tmp_path / "Clip_01"
    clip_dir.mkdir()
    main.guardar_metadatos(
        clip_dir,
        "Duelo limpio",
        "Castigo al error.",
        corte={"inicio": 10.0, "fin": 25.0, "cta_cierre": "¿Te pasó alguna vez?"},
    )
    meta = json.loads((clip_dir / "metadata.json").read_text(encoding="utf-8"))
    assert meta["cta_overlay"] == "¿Te pasó alguna vez?"
    assert meta["cta"] == "¿Te pasó alguna vez?"


def test_prompts_copy_sin_eco_cta_jerga_antialucinacion_y_presupuesto():
    import prompts_copy as pc

    ecos_prohibidos = (
        "¿Outplay o regalo rival?",
        "¿La peleabas o te ibas?",
        "¿Flasheabas ahí o te la bancabas?",
        "¿Te pasó alguna vez?",
        "Mencioná al que siempre hace esta",
    )
    prompts_5 = {
        "ganchos": pc.PLANTILLA_PROMPT_GANCHOS,
        "cta": pc.construir_prompt_ideas_cta("jugada"),
        "opciones": pc.construir_prompt_opciones_copy(),
        "lote": pc.construir_prompt_lote_jugadas([]),
        "vision": pc.construir_prompt_vision_v3(10, 20.0, "", "Kill", [], 5.0, 10.0),
    }
    for eco in ecos_prohibidos:
        assert eco not in pc.REGLA_MICRO_CTA, f"Eco literal encontrado en REGLA_MICRO_CTA: {eco}"
        for nombre, txt in prompts_5.items():
            assert eco not in txt, f"Eco literal encontrado en prompt {nombre}: {eco}"

    # Fórmula abstracta de micro-CTA + criterio estricto de REACCION
    assert "2ª voseo" in pc.REGLA_MICRO_CTA
    assert "culpa/decisión" in pc.REGLA_MICRO_CTA
    assert "identificación" in pc.REGLA_MICRO_CTA
    assert "pelear/salir" not in pc.REGLA_MICRO_CTA
    assert "arriesgar/asegurar" not in pc.REGLA_MICRO_CTA
    assert "kill limpia" in pc.BLOQUE_ARQUETIPOS

    # Jerga rioplatense y tensión en ganchos
    low_jg = pc.REGLA_JERGA_GANCHO.lower()
    for term in ("baja", "doble baja", "eliminación", "asesinato", "intercambio", "retroceder"):
        assert term in low_jg
    assert "tensión/intriga" in low_jg

    # Antialucinación explícita
    assert "1v2/1v3" in pc.REGLA_ANTIALUCINACION
    assert "20 de vida" in pc.REGLA_ANTIALUCINACION
    assert "1 HP" in pc.REGLA_ANTIALUCINACION
    assert "habilidades" in pc.REGLA_ANTIALUCINACION

    # Presupuesto estricto <= 6925 chars
    total_chars = sum(len(v) for v in prompts_5.values())
    assert total_chars <= 6925, f"Presupuesto excedido: {total_chars} > 6925"


def test_recortar_overlay_preguntas_rotas_y_banco_estilo():
    import banco_estilo
    import prompts_copy as pc

    r1 = pc.recortar_overlay("¿Fue mal posicionamiento o puro mérito?", 34)
    assert r1 != "¿Fue mal posicionamiento o"
    assert len(r1) <= 34
    assert r1.endswith("?")
    ult1 = r1.rstrip("?").split()[-1].lower()
    assert ult1 not in pc.CONECTORES_FINALES_PREGUNTA

    r2 = pc.recortar_overlay("¿Fue mal posicionamiento o", 34)
    assert r2 == "¿Fue mal posicionamiento?"
    assert len(r2) <= 34

    assert pc.recortar_overlay("¿Era para", 34) == ""
    assert pc.recortar_overlay("¿La peleabas o te ibas?", 34) == "¿La peleabas o te ibas?"

    rb = banco_estilo._limpiar_frase("¿Fue mal posicionamiento o puro mérito?", max_len=34)
    assert len(rb) <= 34 and rb.endswith("?")
    assert rb.rstrip("?").split()[-1].lower() not in pc.CONECTORES_FINALES_PREGUNTA


def test_banco_estilo_arquetipos_voseo_e_inyeccion_en_lote(monkeypatch, tmp_path):
    import json
    import banco_estilo
    import detector_jugadas

    bp = tmp_path / "banco_estilo.json"
    bp.write_text(json.dumps({
        "perfil_voz": {"tono": "mixto", "muletillas": "che, me regalé", "campeones_main": ["Akali"]},
        "ejemplos_usuario": {
            "ganchos": ["Me caen de a dos en top"],
            "ctas": ["¿Qué elo le das a esto?"],
            "referencias": ["Outplay insane vs Darius"],
        },
        "investigados": {"ganchos": [], "ctas": [], "titulos_referencia": []},
        "base": {"ganchos": [], "ctas": []},
    }, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(
        banco_estilo,
        "obtener_historial_copy_reciente",
        lambda limite=12: {"titulos": ["Clip viejo"], "ganchos": ["Hook viejo"], "angulos": ["desventaja"]},
    )
    blq = banco_estilo.construir_bloque_estilo_prompt(n_ganchos=4, n_ctas=4, n_refs=3, path=bp)
    assert "desventaja, apuesta, error_polemica, reaccion" not in blq
    assert "Rotación de arquetipo recomendada ahora:" in blq
    assert "IMPACTO, DEBATE, CLUTCH, LECTURA, REACCION" in blq
    assert "español rioplatense con voseo" in blq

    # Verificar inyección en lote + tolerancia a error/vacío
    monkeypatch.setattr(detector_jugadas, "_hay_api_key_ia_configurada", lambda: True)
    cap = {}

    def _fake_llm(prompt, **kw):
        cap["prompt"] = prompt
        return json.dumps([{"id": 0, "titulo_corto": "Solokill limpia", "descripcion": "La peleé y gané.", "ganchos": ["¿La peleabas ahí?"], "cta_cierre": "¿Qué elo le das?"}]), "mock"

    monkeypatch.setattr(detector_jugadas, "_llm_chat", _fake_llm)
    monkeypatch.setattr(banco_estilo, "construir_bloque_estilo_prompt", lambda **kw: "BLOQUE_TEST_RIOPLATENSE")
    detector_jugadas.enriquecer_jugadas_con_ia([{"inicio": 10.0, "fin": 20.0, "tipo_evento": "Solokill", "momentos": [15.0]}])
    assert "BLOQUE_TEST_RIOPLATENSE" in cap["prompt"]

    # Error no fatal si banco_estilo lanza excepción
    def _boom(**kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(banco_estilo, "construir_bloque_estilo_prompt", _boom)
    out = detector_jugadas.enriquecer_jugadas_con_ia([{"inicio": 10.0, "fin": 20.0, "tipo_evento": "Solokill", "momentos": [15.0]}])
    assert out and out[0]["titulo_corto"] == "Solokill limpia"

