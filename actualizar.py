import json
import os
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

API_KEY = os.environ.get("GEMINI_API_KEY", "")
DATA_FILE = "leyes.json"
DIAS_VENTANA = 7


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


def resumir_con_ia(titulo, departamento, rango):
    if not API_KEY:
        return {
            "tipo": rango or "Disposición",
            "impulsor": departamento or "BOE",
            "resumen": titulo,
        }

    prompt = (
        f"Analiza esta norma publicada en el BOE de España:\n"
        f"- Título: {titulo}\n"
        f"- Rango: {rango}\n"
        f"- Departamento: {departamento}\n\n"
        "Devuelve SOLO un JSON válido (sin bloques markdown) con exactamente estas 3 claves:\n"
        '1. "tipo": clasifícalo en "Nueva Ley", "Reforma", "Derogación" o "Real Decreto / Orden".\n'
        '2. "impulsor": quién lo aprueba o impulsa de forma clara (ej: Gobierno / Ministerio de...).\n'
        '3. "resumen": explicación clara y directa en máximo 3 líneas sobre qué cambia en la práctica para el ciudadano.'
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
            return json.loads(texto)
    except Exception:
        return {
            "tipo": rango or "Disposición",
            "impulsor": departamento or "BOE",
            "resumen": titulo,
        }


def extraer_desde_xml(texto_xml, fecha_iso, fecha_legible):
    normas = []
    try:
        raiz = ET.fromstring(texto_xml)
    except ET.ParseError as e:
        print(f"Error parseando XML {fecha_iso}: {e}")
        return normas

    # Recorre el árbol XML conservando departamento y epígrafe más cercanos
    def recorrer(elem, depto, rango):
        tag = elem.tag.split("}")[-1]
        if tag == "departamento":
            depto = elem.attrib.get("nombre") or depto
        elif tag == "epigrafe":
            rango = elem.attrib.get("nombre") or rango

        if tag == "item":
            ident = (elem.findtext("identificador") or "").strip()
            titulo = (elem.findtext("titulo") or "").strip()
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
        titulo = str(nodo.get("titulo") or "").strip()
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
    historial_filtrado = [
        item for item in historial
        if item.get("fecha_boe") and item["fecha_boe"] >= fecha_minima_iso
    ]
    ids_existentes = {item["id"] for item in historial_filtrado if item.get("id")}
    nuevas_anadidas = 0

    for offset in range(DIAS_VENTANA - 1, -1, -1):
        dia_obj = hoy_fecha - timedelta(days=offset)
        fecha_yyyymmdd = dia_obj.strftime("%Y%m%d")
        fecha_iso = dia_obj.isoformat()
        fecha_legible = dia_obj.strftime("%d/%m/%Y")

        crudo = descargar_sumario_crudo(fecha_yyyymmdd)
        normas_dia = extraer_normas(crudo, fecha_iso, fecha_legible)
        print(f"Día {fecha_iso}: {len(normas_dia)} disposiciones detectadas.")

        for n in normas_dia:
            if n["id"] in ids_existentes:
                continue

            analisis = resumir_con_ia(n["titulo"], n["departamento"], n["rango"])
            ficha = {
                "id": n["id"],
                "titulo": n["titulo"],
                "fecha_boe": fecha_iso,
                "fecha_legible": fecha_legible,
                "rango": n["rango"],
                "tipo": analisis.get("tipo", n["rango"]),
                "impulsor": analisis.get("impulsor", n["departamento"]),
                "resumen": analisis.get("resumen", ""),
                "url": f"https://www.boe.es/diario_boe/txt.php?id={n['id']}",
            }
            historial_filtrado.append(ficha)
            ids_existentes.add(n["id"])
            nuevas_anadidas += 1

    historial_filtrado.sort(
        key=lambda x: (x.get("fecha_boe", ""), x.get("id", "")),
        reverse=True,
    )

    if nuevas_anadidas > 0 or len(historial_filtrado) != len(historial) or not os.path.exists(DATA_FILE):
        guardar_historial(historial_filtrado)
        print(f"Guardado historial de {DIAS_VENTANA} días ({len(historial_filtrado)} normas; {nuevas_anadidas} nuevas).")
    else:
        print("Sin cambios en la ventana de 7 días.")


if __name__ == "__main__":
    main()
