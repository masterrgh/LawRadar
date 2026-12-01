import hashlib
import html
import json
import os
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

API_KEY = os.environ.get("GEMINI_API_KEY", "")
DATA_FILE = "noticias.json"
DIAS_VENTANA = 7
MAX_NOTICIAS_POR_EJECUCION = 25
ZONA_MADRID = ZoneInfo("Europe/Madrid")

# Fuentes plurales: oficiales + medios de distintas líneas editoriales
FUENTES_RSS = [
    {
        "nombre": "La Moncloa (Gobierno de España)",
        "enfoque": "Fuente oficial · Ejecutivo",
        "url": "https://www.lamoncloa.gob.es/paginas/rss.aspx",
    },
    {
        "nombre": "RTVE Noticias · España",
        "enfoque": "Medio público",
        "url": "https://api2.rtve.es/rss/temas_espana.xml",
    },
    {
        "nombre": "Europa Press · Nacional",
        "enfoque": "Agencia de noticias",
        "url": "https://www.europapress.es/rss/rss.aspx?ch=00066",
    },
    {
        "nombre": "El País · España",
        "enfoque": "Prensa · Centro-izquierda",
        "url": "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/section/espana/portada",
    },
    {
        "nombre": "elDiario.es · Política",
        "enfoque": "Prensa · Izquierda",
        "url": "https://www.eldiario.es/rss/",
    },
    {
        "nombre": "El Mundo · España",
        "enfoque": "Prensa · Centro-derecha",
        "url": "https://e00-elmundo.uecdn.es/elmundo/rss/espana.xml",
    },
    {
        "nombre": "ABC · España",
        "enfoque": "Prensa · Derecha",
        "url": "https://www.abc.es/rss/2.0/espana/",
    },
    {
        "nombre": "El Confidencial · España",
        "enfoque": "Prensa · Liberal / Centro-derecha",
        "url": "https://rss.elconfidencial.com/espana/",
    },
    {
        "nombre": "20minutos · Nacional",
        "enfoque": "Prensa · Generalista",
        "url": "https://www.20minutos.es/rss/nacional/",
    },
]

CLAVES_POLITICA_ACTUALIDAD = (
    "gobierno",
    "moncloa",
    "presidente",
    "sánchez",
    "feijóo",
    "abascal",
    "yolanda díaz",
    "ministro",
    "ministra",
    "ministerio",
    "consejo de ministros",
    "congreso",
    "senado",
    "parlamento",
    "ley",
    "leyes",
    "reforma",
    "deroga",
    "derogación",
    "decreto",
    "boe",
    "constitucional",
    "supremo",
    "elecciones",
    "electoral",
    "urnas",
    "encuesta",
    "candidato",
    "candidatura",
    "investidura",
    "moción",
    "dimisión",
    "dimite",
    "cese",
    "destitución",
    "presupuestos",
    "impuesto",
    "impuestos",
    "pensiones",
    "salario mínimo",
    "vivienda",
    "migración",
    "migratoria",
    "inmigración",
    "mena",
    "menores extranjeros",
    "frontera",
    "canarias",
    "ceuta",
    "melilla",
    "autonomía",
    "generalitat",
    "xunta",
    "junta",
    "corrupción",
    "imputado",
    "fiscalía",
    "huelga",
    "crisis",
    "emergencia",
)

EXCLUSIONES_RUIDO = (
    "fútbol",
    "real madrid",
    "barcelona",
    "laliga",
    "champions",
    "tenis",
    "motogp",
    "fórmula 1",
    "horóscopo",
    "lotería",
    "primitiva",
    "euromillones",
    "receta",
    "alfombra roja",
    "gran hermano",
    "supervivientes",
    "series",
    "estreno de cine",
    "truco para limpiar",
)


def limpiar_html(texto):
    if not texto:
        return ""
    sin_tags = re.sub(r"<[^>]+>", " ", html.unescape(str(texto)))
    return " ".join(sin_tags.split()).strip()


def limpiar_resumen_final(texto):
    limpio = " ".join(str(texto or "").split()).strip()
    limpio = re.sub(
        r"(?:\.\.\.|…)?\s*leer(?:\s+m[aá]s|\s+noticia(?:\s+completa)?|\s+aqu[ií])?[.…]*\s*$",
        "",
        limpio,
        flags=re.IGNORECASE,
    ).strip()
    return limpio


def es_url_imagen_valida(url):
    if not url:
        return False
    u = html.unescape(str(url)).strip()
    if not (u.startswith("https://") or u.startswith("http://")):
        return False
    baja = u.lower()
    if any(basura in baja for basura in ("pixel", "1x1", "tracker", "avatar", "logo.svg", "icon")):
        return False
    return True


def extraer_imagen_de_elemento(elem, html_crudo=""):
    # 1. Etiqueta <enclosure url="..." type="image/...">
    for enc in elem.findall(".//enclosure"):
        tipo_enc = (enc.attrib.get("type") or "").lower()
        url_enc = (enc.attrib.get("url") or "").strip()
        if ("image" in tipo_enc or re.search(r"\.(jpg|jpeg|png|webp)(\?|$)", url_enc.lower())) and es_url_imagen_valida(url_enc):
            return url_enc

    # 2. Etiquetas Media RSS (media:content, media:thumbnail)
    for tag_media in (
        ".//{http://search.yahoo.com/mrss/}content",
        ".//{http://search.yahoo.com/mrss/}thumbnail",
    ):
        for m_elem in elem.findall(tag_media):
            url_m = (m_elem.attrib.get("url") or "").strip()
            med = (m_elem.attrib.get("medium") or "").lower()
            tipo_m = (m_elem.attrib.get("type") or "").lower()
            if (med == "image" or "image" in tipo_m or re.search(r"\.(jpg|jpeg|png|webp)(\?|$)", url_m.lower())) and es_url_imagen_valida(url_m):
                return url_m

    # 3. Etiqueta <img src="..."> dentro del HTML del RSS
    if html_crudo:
        decodificado = html.unescape(html_crudo)
        for match in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', decodificado, flags=re.IGNORECASE):
            candidata = match.group(1).strip()
            if es_url_imagen_valida(candidata):
                return candidata

    return ""


def obtener_og_image_pagina(url_noticia):
    """Intenta recuperar la imagen principal (og:image) de la noticia si no venía en el RSS."""
    if not url_noticia or not (url_noticia.startswith("https://") or url_noticia.startswith("http://")):
        return ""
    req = urllib.request.Request(
        url_noticia,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; RadarActualidadBot/1.0)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "html" not in ctype and "xml" not in ctype:
                return ""
            fragmento = resp.read(120_000).decode("utf-8", errors="ignore")

        patrones = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        ]
        for patron in patrones:
            m = re.search(patron, fragmento, flags=re.IGNORECASE)
            if m and es_url_imagen_valida(m.group(1)):
                return m.group(1).strip()
    except Exception:
        pass
    return ""


def generar_id(url, titulo):
    base = (url or titulo).strip().lower()
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


def cargar_historial():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            try:
                datos = json.load(f)
                if isinstance(datos, list):
                    return datos
            except Exception:
                pass
    return []


def guardar_historial(datos):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def detectar_modelo_gemini():
    """Consulta la API de Gemini para elegir un modelo activo compatible con generateContent."""
    if not API_KEY:
        return None

    preferidos = [
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
        "gemini-1.5-flash",
        "gemini-flash-latest",
    ]
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={API_KEY}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            disponibles = []
            for m in data.get("models", []):
                metodos = m.get("supportedGenerationMethods", [])
                nombre = m.get("name", "").replace("models/", "")
                if "generateContent" in metodos and "gemini" in nombre:
                    disponibles.append(nombre)

            for pref in preferidos:
                if pref in disponibles:
                    print(f"Modelo Gemini seleccionado: {pref}")
                    return pref

            if disponibles:
                print(f"Modelo Gemini alternativo seleccionado: {disponibles[0]}")
                return disponibles[0]
    except Exception as e:
        print(f"Aviso listando modelos Gemini: {e}")

    return "gemini-2.0-flash"


def parsear_fecha_hora_rss(fecha_str, ahora_madrid):
    """Devuelve (date, 'HH:MM') en zona horaria Europe/Madrid."""
    if not fecha_str:
        return ahora_madrid.date(), ahora_madrid.strftime("%H:%M")

    texto = fecha_str.strip()
    try:
        dt = parsedate_to_datetime(texto)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZONA_MADRID)
        dt_mad = dt.astimezone(ZONA_MADRID)
        return dt_mad.date(), dt_mad.strftime("%H:%M")
    except Exception:
        pass

    try:
        iso_limpio = texto.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_limpio)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZONA_MADRID)
        dt_mad = dt.astimezone(ZONA_MADRID)
        return dt_mad.date(), dt_mad.strftime("%H:%M")
    except Exception:
        pass

    m_fecha = re.search(r"(\d{4})-(\d{2})-(\d{2})", texto)
    m_hora = re.search(r"(\d{2}):(\d{2})", texto)

    fecha_obj = ahora_madrid.date()
    hora_str = ahora_madrid.strftime("%H:%M")

    if m_fecha:
        try:
            fecha_obj = datetime.strptime(m_fecha.group(0), "%Y-%m-%d").date()
        except Exception:
            pass

    if m_hora:
        hh = int(m_hora.group(1))
        mm = int(m_hora.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            hora_str = f"{hh:02d}:{mm:02d}"

    return fecha_obj, hora_str


def descargar_rss(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; RadarActualidadBot/1.0)",
            "Accept": "application/rss+xml, application/xml, application/atom+xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        print(f"Aviso descargando RSS ({url}): {e}")
        return None


def extraer_entradas_rss(xml_texto, fuente_info, ahora_madrid):
    entradas = []
    if not xml_texto:
        return entradas

    try:
        raiz = ET.fromstring(xml_texto)
    except ET.ParseError as e:
        print(f"Error XML en {fuente_info['nombre']}: {e}")
        return entradas

    items = raiz.findall(".//item")
    es_atom = False
    if not items:
        items = raiz.findall(".//{http://www.w3.org/2005/Atom}entry")
        es_atom = True

    for elem in items:
        if not es_atom:
            titulo = limpiar_html(elem.findtext("title"))
            link = (elem.findtext("link") or "").strip()
            desc_raw = (
                elem.findtext("description")
                or elem.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or ""
            )
            desc = limpiar_html(desc_raw)
            fecha_raw = (
                elem.findtext("pubDate")
                or elem.findtext("{http://purl.org/dc/elements/1.1/}date")
            )
        else:
            titulo = limpiar_html(elem.findtext("{http://www.w3.org/2005/Atom}title"))
            link = ""
            for l_elem in elem.findall("{http://www.w3.org/2005/Atom}link"):
                href = l_elem.attrib.get("href", "").strip()
                rel = l_elem.attrib.get("rel", "alternate")
                if href and rel == "alternate":
                    link = href
                    break
                if href and not link:
                    link = href
            desc_raw = (
                elem.findtext("{http://www.w3.org/2005/Atom}summary")
                or elem.findtext("{http://www.w3.org/2005/Atom}content")
                or ""
            )
            desc = limpiar_html(desc_raw)
            fecha_raw = (
                elem.findtext("{http://www.w3.org/2005/Atom}updated")
                or elem.findtext("{http://www.w3.org/2005/Atom}published")
            )

        if not titulo or not link or len(titulo) < 18:
            continue

        imagen = extraer_imagen_de_elemento(elem, desc_raw)
        fecha_obj, hora_str = parsear_fecha_hora_rss(fecha_raw, ahora_madrid)
        fecha_legible = fecha_obj.strftime("%d/%m/%Y")

        entradas.append(
            {
                "id": generar_id(link, titulo),
                "titulo": titulo,
                "descripcion": desc[:900],
                "imagen": imagen,
                "url": link,
                "fuente": fuente_info["nombre"],
                "enfoque": fuente_info["enfoque"],
                "fecha_pub": fecha_obj.isoformat(),
                "hora_pub": hora_str,
                "fecha_legible": fecha_legible,
                "fecha_hora_legible": f"{fecha_legible} · {hora_str}",
            }
        )

    return entradas


def pasa_filtro_previo(titulo, descripcion):
    texto = f" {(titulo + ' ' + descripcion).lower()} "
    if any(ruido in texto for ruido in EXCLUSIONES_RUIDO):
        return False
    return any(clave in texto for clave in CLAVES_POLITICA_ACTUALIDAD)


def clasificar_fallback(entrada):
    texto = (entrada["titulo"] + " " + entrada["descripcion"]).lower()
    if any(p in texto for p in ("ley", "reforma", "deroga", "decreto", "boe")):
        tipo = "Leyes y Reformas"
    elif any(p in texto for p in ("elecciones", "dimite", "dimisión", "candidat", "cese", "urnas")):
        tipo = "Elecciones y Dimisiones"
    elif any(p in texto for p in ("migr", "canarias", "frontera", "emergencia", "huelga", "crisis")):
        tipo = "Sucesos con impacto político"
    else:
        tipo = "Gobierno y País"

    resumen = limpiar_resumen_final(entrada["descripcion"])
    if len(resumen) < 30:
        return {"relevante": False}

    if len(resumen) > 320:
        resumen = limpiar_resumen_final(resumen[:320]) + "..."

    return {
        "relevante": True,
        "tipo": tipo,
        "entrada_vigor": "",
        "resumen": resumen,
    }


def analizar_noticia_con_ia(entrada, modelo_gemini):
    if not API_KEY or not modelo_gemini:
        return clasificar_fallback(entrada)

    prompt = (
        "Eres un editor periodístico imparcial y riguroso especializado en actualidad política y legislativa de España.\n"
        "Evalúa esta noticia procedente de un medio o canal oficial y decide si es relevante para el ciudadano.\n\n"
        "ACEPTA (relevante: true) ÚNICAMENTE si trata de alguno de estos ámbitos:\n"
        "1. Gobierno y País: decisiones del Consejo de Ministros, presidente, vicepresidentes, ministerios o política nacional.\n"
        "2. Leyes y Reformas: aprobación de nuevas leyes, reales decretos, reformas legales, derogaciones o entrada en vigor de normas.\n"
        "3. Elecciones y Dimisiones: convocatorias electorales, candidatos, resultados, dimisiones, ceses o crisis institucionales.\n"
        "4. Sucesos con impacto político: hechos relevantes en España directamente vinculados a decisiones políticas o gestión pública "
        "(ej. crisis migratorias, llegadas masivas a Canarias/fronteras, emergencias con respuesta gubernamental).\n\n"
        "RECHAZA (relevante: false) noticias de sucesos puramente policiales sin trascendencia política, crónica rosa, deportes, "
        "opinión pura sin hechos o noticias locales menores.\n\n"
        f"- Medio / Fuente: {entrada['fuente']} ({entrada['enfoque']})\n"
        f"- Titular: {entrada['titulo']}\n"
        f"- Entradilla: {entrada['descripcion']}\n\n"
        "Devuelve SOLO un JSON válido (sin markdown) con estas 4 claves exactas:\n"
        '1. "relevante": true o false.\n'
        '2. "tipo": exactamente uno de estos valores: "Gobierno y País", "Leyes y Reformas", '
        '"Elecciones y Dimisiones" o "Sucesos con impacto político".\n'
        '3. "entrada_vigor": si se trata de una ley, decreto o reforma y se menciona cuándo entra en vigor o se aplica, '
        'indícalo brevemente; si no aplica, devuelve cadena vacía "".\n'
        '4. "resumen": resumen neutral, objetivo y factual en 2 o 3 frases claras (sin sesgo ideológico, '
        "sin sensacionalismo, sin copiar literalmente el titular ni terminar con palabras como 'Leer' o 'Leer más'; "
        "si se citan cifras o acusaciones, atribúyelas a la fuente)."
    )

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{modelo_gemini}:generateContent?key={API_KEY}"
    )
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            texto = res["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(texto)
            if not isinstance(data, dict) or not data.get("relevante"):
                return {"relevante": False}

            categorias_validas = {
                "Gobierno y País",
                "Leyes y Reformas",
                "Elecciones y Dimisiones",
                "Sucesos con impacto político",
            }
            tipo = str(data.get("tipo") or "").strip()
            if tipo not in categorias_validas:
                tipo = "Gobierno y País"

            resumen = limpiar_resumen_final(data.get("resumen") or "")
            if not resumen or resumen.lower() == entrada["titulo"].lower():
                return {"relevante": False}

            return {
                "relevante": True,
                "tipo": tipo,
                "entrada_vigor": str(data.get("entrada_vigor") or "").strip(),
                "resumen": resumen,
            }
    except urllib.error.HTTPError as e:
        detalle = ""
        try:
            detalle = e.read().decode("utf-8", errors="ignore")[:180]
        except Exception:
            pass
        print(f"Aviso Gemini HTTP {e.code} en '{entrada['titulo'][:40]}...': {detalle}")
        return clasificar_fallback(entrada)
    except Exception as e:
        print(f"Aviso Gemini en '{entrada['titulo'][:45]}...': {e}")
        return clasificar_fallback(entrada)


def main():
    ahora = datetime.now(ZONA_MADRID)
    hoy_madrid = ahora.date()
    # Conserva hoy + los 7 días anteriores para que al pasar el día las noticias pasen a "Últimos 7 días"
    fecha_minima_iso = (hoy_madrid - timedelta(days=DIAS_VENTANA)).isoformat()

    modelo_gemini = detectar_modelo_gemini()

    historial_anterior = cargar_historial()
    historial_vigente = [
        item for item in historial_anterior
        if isinstance(item, dict)
        and (item.get("fecha_pub") or "") >= fecha_minima_iso
        and item.get("id")
        and item.get("titulo")
        and item.get("resumen")
    ]

    for item in historial_vigente:
        item["resumen"] = limpiar_resumen_final(item.get("resumen", ""))
        if not item.get("hora_pub"):
            item["hora_pub"] = "00:00"
        if not item.get("fecha_hora_legible") and item.get("fecha_legible"):
            item["fecha_hora_legible"] = f"{item['fecha_legible']} · {item['hora_pub']}"

    ids_vistos = {item["id"] for item in historial_vigente}
    titulos_vistos = {item["titulo"].strip().lower() for item in historial_vigente}

    candidatas = []
    for fuente in FUENTES_RSS:
        xml_crudo = descargar_rss(fuente["url"])
        entradas = extraer_entradas_rss(xml_crudo, fuente, ahora)
        recientes = [
            e for e in entradas
            if e["fecha_pub"] >= fecha_minima_iso
            and e["id"] not in ids_vistos
            and e["titulo"].strip().lower() not in titulos_vistos
            and pasa_filtro_previo(e["titulo"], e["descripcion"])
        ]
        print(f"{fuente['nombre']}: {len(recientes)} candidatas nuevas de {len(entradas)} entradas.")
        candidatas.extend(recientes[:4])

    candidatas.sort(
        key=lambda x: (x.get("fecha_pub", ""), x.get("hora_pub", "")),
        reverse=True,
    )

    nuevas_anadidas = 0
    evaluadas = 0

    for cand in candidatas:
        if evaluadas >= MAX_NOTICIAS_POR_EJECUCION:
            break
        clave_tit = cand["titulo"].strip().lower()
        if cand["id"] in ids_vistos or clave_tit in titulos_vistos:
            continue

        evaluadas += 1
        ids_vistos.add(cand["id"])
        titulos_vistos.add(clave_tit)

        resultado = analizar_noticia_con_ia(cand, modelo_gemini)
        if not resultado.get("relevante"):
            continue

        imagen = cand.get("imagen") or ""
        if not imagen:
            imagen = obtener_og_image_pagina(cand["url"])

        ficha = {
            "id": cand["id"],
            "titulo": cand["titulo"],
            "fecha_pub": cand["fecha_pub"],
            "hora_pub": cand["hora_pub"],
            "fecha_legible": cand["fecha_legible"],
            "fecha_hora_legible": cand["fecha_hora_legible"],
            "tipo": resultado["tipo"],
            "fuente": cand["fuente"],
            "enfoque": cand["enfoque"],
            "entrada_vigor": resultado.get("entrada_vigor", ""),
            "resumen": resultado["resumen"],
            "imagen": imagen,
            "url": cand["url"],
        }
        historial_vigente.append(ficha)
        nuevas_anadidas += 1

    historial_vigente.sort(
        key=lambda x: (x.get("fecha_pub", ""), x.get("hora_pub", ""), x.get("fuente", "")),
        reverse=True,
    )

    if nuevas_anadidas > 0 or len(historial_vigente) != len(historial_anterior) or not os.path.exists(DATA_FILE):
        guardar_historial(historial_vigente)
        print(f"Guardado {DATA_FILE}: {len(historial_vigente)} noticias ({nuevas_anadidas} nuevas).")
    else:
        print("Sin noticias nuevas relevantes en esta ejecución.")


if __name__ == "__main__":
    main()
