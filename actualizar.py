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

RANGOS_RELEVANTES = (
    "ley",
    "real decreto",
    "decreto-ley",
    "decreto legislativo",
    "orden",
    "resolución",
    "circular",
    "acuerdo",
    "instrumento de ratificación",
)

PALABRAS_RUIDO = (
    "subvención",
    "subvenciones",
    "convocatoria",
    "beca",
    "becas",
    "nombramiento",
    "cese",
    "destino",
    "vacante",
    "oposición",
    "concurso",
    "notificación",
    "emplazamiento",
    "licitación",
    "adjudicación",
    "extravío",
    "pérdida de título",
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


def es_norma_relevante(titulo, rango):
    t = (titulo or "").strip().lower()
    r = (rango or "").strip().lower()

    # Evitar entradas vacías, muy cortas o meros topónimos/nombres sueltos
    if len(t) < 25 or len(t.split()) < 4:
        return False

    # Descartar ruido administrativo habitual
    if any(palabra in t for palabra in PALABRAS_RUIDO):
        return False

    # Priorizar rangos normativos o palabras clave de cambio legal
    if any(rk in r for rk in RANGOS_RELEVANTES):
        return True

    claves_legales = (
        "ley ",
        "real decreto",
        "modificación",
        "modifica",
        "reforma",
        "deroga",
        "derogación",
        "reglamento",
        "régimen",
        "impuesto",
        "fiscal",
        "salario",
        "pensión",
        "pensiones",
        "vivienda",
        "tráfico",
        "seguridad social",
        "consumidores",
        "derechos",
    )
    return any(ck in t for ck in claves_legales)


def resumir_con_ia(titulo, departamento, rango):
    fallback = {
        "tipo": "Real Decreto / Orden",
        "impulsor": departamento or "Administración General del Estado",
        "resumen": "Resumen automático no disponible en este momento. Revisa el texto oficial en el BOE para ver los detalles.",
    }

    if not API_KEY:
        return fallback

    prompt = (
        "Eres un analista jurídico que explica leyes españolas a ciudadanos de a pie.\n"
        "Evalúa si esta norma publicada en el BOE tiene un impacto real (positivo o negativo) "
        "para los ciudadanos, trabajadores, empresas o derechos/obligaciones generales.\n\n"
        f"- Título: {titulo}\n"
        f"- Rango: {rango}\n"
        f"- Departamento: {departamento}\n\n"
        "Devuelve SOLO un JSON válido (sin markdown) con estas 4 claves exactas:\n"
        '1. "relevante": true si afecta a ciudadanos/normativa general; false si es un trámite interno o menor.\n'
        '2. "tipo": uno de estos valores exactos: "Nueva Ley", "Reforma", "Derogación" o "Real Decreto / Orden".\n'
        '3. "impulsor": quién aprueba o impulsa la norma de forma clara (ej: "Cortes Generales", "Gobierno", "Ministerio de Hacienda").\n'
        '4. "resumen": en 2 o 3 frases muy claras y directas (nunca repitas literalmente el título), explica qué cambia y cómo puede favorecer o perjudicar al ciudadano.'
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

            resumen_limpio = str(data.get("resumen") or "").strip()
            if not resumen_limpio or resumen_limpio.lower() == (titulo or "").strip().lower():
                resumen_limpio = fallback["resumen"]

            tipo_val = str(data.get("tipo") or "").strip()
            if tipo_val not in {"Nueva Ley", "Reforma", "Derogación", "Real Decreto / Orden"}:
                tipo_val = fallback["tipo"]

            impulsor_val = str(data.get("impulsor") or departamento or "Estado").strip()

            return {
                "relevante": bool(data.get("relevante", True)),
                "tipo": tipo_val,
                "impulsor": impulsor_val,
                "resumen": resumen_limpio,
            }
    except Exception as e:
        print(f"Aviso Gemini en norma '{titulo[:50]}...': {e}")
        return {**fallback, "relevante": True}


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

    historial = cargar_historial()

    # Limpiar registros antiguos o basura previa (como títulos cortos o duplicados)
    historial_limpio = []
    vistos_limpios = set()
    for item in historial:
        if not isinstance(item, dict):
            continue
        f_boe = item.get("fecha_boe")
        ident = item.get("id")
        tit = " ".join(str(item.get("titulo") or "").split())
        if not f_boe or f_boe < fecha_minima_iso or not ident or ident in vistos_limpios:
            continue
        if len(tit) < 25 or len(tit.split()) < 4:
            continue
        item["titulo"] = tit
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
        candidatas = [n for n in normas_dia if es_norma_relevante(n["titulo"], n["rango"])]
        print(f"Día {fecha_iso}: {len(candidatas)} normas candidatas de {len(normas_dia)} entradas.")

        for n in candidatas:
            if n["id"] in ids_evaluados:
                continue
            if resumenes_hechos >= MAX_RESUMENES_POR_EJECUCION:
                break

            ids_evaluados.add(n["id"])
            resumenes_hechos += 1
            analisis = resumir_con_ia(n["titulo"], n["departamento"], n["rango"])

            if not analisis.get("relevante", True):
                continue

            ficha = {
                "id": n["id"],
                "titulo": n["titulo"],
                "fecha_boe": fecha_iso,
                "fecha_legible": fecha_legible,
                "tipo": analisis["tipo"],
                "impulsor": analisis["impulsor"],
                "resumen": analisis["resumen"],
                "url": f"https://www.boe.es/diario_boe/txt.php?id={n['id']}",
            }
            historial_limpio.append(ficha)
            nuevas_anadidas += 1

    historial_limpio.sort(
        key=lambda x: (x.get("fecha_boe", ""), x.get("id", "")),
        reverse=True,
    )

    if nuevas_anadidas > 0 or len(historial_limpio) != len(historial) or not os.path.exists(DATA_FILE):
        guardar_historial(historial_limpio)
        print(f"Guardado historial limpio ({len(historial_limpio)} normas relevantes; {nuevas_anadidas} nuevas).")
    else:
        print("Sin cambios relevantes en la ventana de 7 días.")


if __name__ == "__main__":
    main()
