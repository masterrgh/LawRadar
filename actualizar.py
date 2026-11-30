import json
import os
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API_KEY = os.environ.get("GEMINI_API_KEY", "")
DATA_FILE = "leyes.json"
DIAS_VENTANA = 7
MAX_RESUMENES_POR_EJECUCION = 25

PALABRAS_EXCLUIDAS = (
    "notaría",
    "notaria",
    "notario",
    "notarios",
    "registro de la propiedad",
    "registro mercantil",
    "registro civil",
    "subvención",
    "subvenciones",
    "convocatoria",
    "beca",
    "becas",
    "nombramiento",
    "nombramientos",
    "cese",
    "ceses",
    "jubilación",
    "jubilaciones",
    "excedencia",
    "destino",
    "destinos",
    "vacante",
    "vacantes",
    "oposición",
    "oposiciones",
    "concurso",
    "licitación",
    "adjudicación",
    "subasta",
    "notificación",
    "emplazamiento",
    "extravío",
    "pérdida de título",
    "condecoración",
    "gran cruz",
    "medalla",
)

CLAVES_TEMATICAS = (
    "ley ",
    "ley orgánica",
    "real decreto-ley",
    "decreto-ley",
    "real decreto legislativo",
    "decreto legislativo",
    "real decreto",
    "reforma",
    "reformar",
    "modificación",
    "modifica",
    "modifican",
    "derogación",
    "deroga",
    "derogan",
    "elimina",
    "eliminación",
    "entrada en vigor",
    "vigor",
    "gobierno",
    "presidente del gobierno",
    "vicepresidencia",
    "vicepresidente",
    "vicepresidenta",
    "ministerio",
    "ministros",
    "elección",
    "elecciones",
    "electoral",
    "candidato",
    "candidatos",
    "candidatura",
    "cortes generales",
    "congreso de los diputados",
    "senado",
)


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


def descargar_sumario_crudo(fecha_yyyymmdd):
    url = f"https://www.boe.es/datosabiertos/api/boe/sumario/{fecha_yyyymmdd}"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json, application/xml;q=0.9, */*;q=0.8",
            "User-Agent": "Mozilla/5.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        print(f"Error consultando BOE {fecha_yyyymmdd}: {e}")
        return None


def es_candidata_estricta(titulo, rango):
    t = f" {(titulo or '').strip().lower()} "
    r = f" {(rango or '').strip().lower()} "

    if len(t.strip()) < 25 or len(t.split()) < 4:
        return False

    if any(exc in t or exc in r for exc in PALABRAS_EXCLUIDAS):
        return False

    return any(clave in t or clave in r for clave in CLAVES_TEMATICAS)


def analizar_con_ia(titulo, departamento, rango):
    fallback = {
        "relevante": False,
        "tipo": "Real Decreto / Orden",
        "impulsor": departamento or "Gobierno / Estado",
        "entrada_vigor": "",
        "resumen": "",
    }

    if not API_KEY:
        return {
            "relevante": True,
            "tipo": "Real Decreto / Orden",
            "impulsor": departamento or "Gobierno / Estado",
            "entrada_vigor": "Consultar texto oficial en el BOE",
            "resumen": "Resumen automático no disponible sin clave API.",
        }

    prompt = (
        "Eres un editor estricto de información legislativa y política en España.\n"
        "Tu misión es filtrar el BOE para dejar ÚNICAMENTE noticias de alto interés ciudadano "
        "sobre estos temas exactos:\n"
        "1. Novedades del Gobierno: presidente del Gobierno, vicepresidentes, ministros, "
        "reestructuraciones gubernamentales, elecciones, candidatos o procesos electorales.\n"
        "2. Aprobación de leyes y ejecución/puesta en vigor de normas (indicando cuándo entran en vigor "
        "si aparece o se deduce; si no consta fecha concreta, indícalo).\n"
        "3. Nuevas reformas, modificaciones, derogaciones o eliminaciones de leyes o normas ya existentes.\n\n"
        "RECHAZA (relevante: false) cualquier notaría, registro, trámite individual, nombramiento menor, "
        "subvención concreta, convenio rutinario o asunto local/administrativo sin impacto general.\n\n"
        f"- Título: {titulo}\n"
        f"- Rango: {rango}\n"
        f"- Departamento: {departamento}\n\n"
        "Devuelve SOLO un JSON válido (sin markdown) con estas 5 claves exactas:\n"
        '1. "relevante": true o false.\n'
        '2. "tipo": uno de estos valores exactos: "Nueva Ley", "Reforma", "Derogación", '
        '"Gobierno y Elecciones" o "Real Decreto / Orden".\n'
        '3. "impulsor": quién aprueba, propone o protagoniza (ej: "Gobierno de España", '
        '"Cortes Generales", "Presidencia del Gobierno", "Ministerio de...").\n'
        '4. "entrada_vigor": fecha o momento de entrada en vigor / aplicación si se menciona o deduce '
        '(ej: "Al día siguiente de su publicación", "1 de enero de 2027", "No aplica / No consta").\n'
        '5. "resumen": en 2 o 3 frases claras y directas (nunca copies literalmente el título), '
        "explica qué cambia, qué ley se crea/reforma/deroga o qué novedad política/electoral supone "
        "y cómo afecta a los ciudadanos."
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={API_KEY}"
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
            if not isinstance(data, dict):
                return fallback

            relevante = bool(data.get("relevante", False))
            if not relevante:
                return fallback

            resumen = " ".join(str(data.get("resumen") or "").split()).strip()
            if not resumen or resumen.lower() == (titulo or "").strip().lower():
                return fallback

            tipo = str(data.get("tipo") or "").strip()
            if tipo not in {
                "Nueva Ley",
                "Reforma",
                "Derogación",
                "Gobierno y Elecciones",
                "Real Decreto / Orden",
            }:
                tipo = "Real Decreto / Orden"

            impulsor = str(data.get("impulsor") or departamento or "Gobierno / Estado").strip()
            entrada_vigor = str(data.get("entrada_vigor") or "").strip()

            return {
                "relevante": True,
                "tipo": tipo,
                "impulsor": impulsor,
                "entrada_vigor": entrada_vigor,
                "resumen": resumen,
            }
    except Exception as e:
        print(f"Aviso Gemini en '{titulo[:50]}...': {e}")
        return fallback


def extraer_desde_xml(texto_xml, fecha_iso, fecha_legible):
    normas = []
    try:
        raiz = ET.fromstring(texto_xml)
    except ET.ParseError as e:
        print(f"Error parseando XML {fecha_iso}: {e}")
        return normas

    def recorrer(elem, depto, rango):
        tag = elem.tag.split("}")[-1]
        if tag == "departamento":
            depto = elem.attrib.get("nombre") or depto
        elif tag == "epigrafe":
            rango = elem.attrib.get("nombre") or rango

        if tag == "item":
            ident = (elem.findtext("identificador") or "").strip()
            titulo = " ".join((elem.findtext("titulo") or "").split())
            if ident and titulo:
                normas.append(
                    {
                        "id": ident,
                        "titulo": titulo,
                        "rango": rango or "Disposición",
                        "departamento": depto or "Estado",
                        "fecha_boe": fecha_iso,
                        "fecha_legible": fecha_legible,
                    }
                )
            return

        for hijo in elem:
            recorrer(hijo, depto, rango)

    recorrer(raiz, "Estado", "Disposición")
    return normas


def extraer_desde_json(nodo, fecha_iso, fecha_legible, depto_actual, rango_actual, salida):
    if isinstance(nodo, list):
        for elem in nodo:
            extraer_desde_json(elem, fecha_iso, fecha_legible, depto_actual, rango_actual, salida)
        return
    if not isinstance(nodo, dict):
        return

    nuevo_depto = nodo.get("@nombre") or depto_actual
    if "epigrafe" in nodo:
        rango_actual = nodo.get("@nombre") or rango_actual

    if "identificador" in nodo and "titulo" in nodo:
        ident = str(nodo.get("identificador") or "").strip()
        titulo = " ".join(str(nodo.get("titulo") or "").split())
        if ident and titulo:
            salida.append(
                {
                    "id": ident,
                    "titulo": titulo,
                    "rango": rango_actual or "Disposición",
                    "departamento": nuevo_depto or "Estado",
                    "fecha_boe": fecha_iso,
                    "fecha_legible": fecha_legible,
                }
            )
        return

    for clave, valor in nodo.items():
        if clave == "departamento" and isinstance(valor, dict):
            extraer_desde_json(
                valor, fecha_iso, fecha_legible, valor.get("@nombre", nuevo_depto), rango_actual, salida
            )
        elif clave == "epigrafe" and isinstance(valor, dict):
            extraer_desde_json(
                valor, fecha_iso, fecha_legible, nuevo_depto, valor.get("@nombre", rango_actual), salida
            )
        else:
            extraer_desde_json(valor, fecha_iso, fecha_legible, nuevo_depto, rango_actual, salida)


def extraer_normas(crudo, fecha_iso, fecha_legible):
    if not crudo:
        return []
    limpio = crudo.lstrip()
    if limpio.startswith("{") or limpio.startswith("["):
        try:
            datos_json = json.loads(limpio)
            normas = []
            base = datos_json.get("data", datos_json) if isinstance(datos_json, dict) else datos_json
            extraer_desde_json(base, fecha_iso, fecha_legible, "Estado", "Disposición", normas)
            return normas
        except Exception:
            pass
    return extraer_desde_xml(limpio, fecha_iso, fecha_legible)


def main():
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    hoy_fecha = ahora.date()
    fecha_minima_iso = (hoy_fecha - timedelta(days=DIAS_VENTANA - 1)).isoformat()

    historial_anterior = cargar_historial()

    # Depurar registros existentes que no cumplan la ventana de 7 días ni el filtro estricto
    historial_limpio = []
    vistos_limpios = set()
    for item in historial_anterior:
        if not isinstance(item, dict):
            continue
        f_boe = item.get("fecha_boe")
        ident = item.get("id")
        tit = " ".join(str(item.get("titulo") or "").split())
        res = " ".join(str(item.get("resumen") or "").split()).strip()
        if not f_boe or f_boe < fecha_minima_iso or not ident or ident in vistos_limpios:
            continue
        if not es_candidata_estricta(tit, item.get("tipo", "")):
            continue
        if not res or res.lower() == tit.lower():
            continue
        item["titulo"] = tit
        item["resumen"] = res
        historial_limpio.append(item)
        vistos_limpios.add(ident)

    ids_evaluados = set(vistos_limpios)
    nuevas_anadidas = 0
    resumenes_hechos = 0

    for offset in range(DIAS_VENTANA - 1, -1, -1):
        dia_obj = hoy_fecha - timedelta(days=offset)
        fecha_yyyymmdd = dia_obj.strftime("%Y%m%d")
        fecha_iso = dia_obj.isoformat()
        fecha_legible = dia_obj.strftime("%d/%m/%Y")

        crudo = descargar_sumario_crudo(fecha_yyyymmdd)
        normas_dia = extraer_normas(crudo, fecha_iso, fecha_legible)
        candidatas = [n for n in normas_dia if es_candidata_estricta(n["titulo"], n["rango"])]
        print(f"Día {fecha_iso}: {len(candidatas)} candidatas estrictas de {len(normas_dia)} entradas.")

        for n in candidatas:
            if n["id"] in ids_evaluados:
                continue
            if resumenes_hechos >= MAX_RESUMENES_POR_EJECUCION:
                break

            ids_evaluados.add(n["id"])
            resumenes_hechos += 1
            analisis = analizar_con_ia(n["titulo"], n["departamento"], n["rango"])

            if not analisis.get("relevante"):
                continue

            ficha = {
                "id": n["id"],
                "titulo": n["titulo"],
                "fecha_boe": fecha_iso,
                "fecha_legible": fecha_legible,
                "tipo": analisis["tipo"],
                "impulsor": analisis["impulsor"],
                "entrada_vigor": analisis["entrada_vigor"],
                "resumen": analisis["resumen"],
                "url": f"https://www.boe.es/diario_boe/txt.php?id={n['id']}",
            }
            historial_limpio.append(ficha)
            nuevas_anadidas += 1

    historial_limpio.sort(
        key=lambda x: (x.get("fecha_boe", ""), x.get("id", "")),
        reverse=True,
    )

    if nuevas_anadidas > 0 or len(historial_limpio) != len(historial_anterior) or not os.path.exists(DATA_FILE):
        guardar_historial(historial_limpio)
        print(f"Guardado historial filtrado ({len(historial_limpio)} fichas; {nuevas_anadidas} nuevas).")
    else:
        print("Sin cambios en el historial filtrado.")


if __name__ == "__main__":
    main()
