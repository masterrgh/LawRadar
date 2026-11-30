import json
import os
import urllib.request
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


def consultar_boe(fecha_yyyymmdd):
    url = f"https://www.boe.es/datosabiertos/api/boe/sumario/{fecha_yyyymmdd}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def resumir_con_ia(titulo, departamento, rango):
    if not API_KEY:
        return {
            "tipo": rango,
            "impulsor": departamento,
            "resumen": "Sin clave API configurada. Consulta el enlace oficial del BOE.",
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
            "tipo": rango,
            "impulsor": departamento,
            "resumen": titulo,
        }


def extraer_normas(sumario, fecha_iso, fecha_legible):
    normas = []
    if not sumario or "data" not in sumario:
        return normas

    diario = sumario["data"].get("sumario", {}).get("diario", [])
    if isinstance(diario, dict):
        diario = [diario]

    for d in diario:
        secciones = d.get("seccion", [])
        if isinstance(secciones, dict):
            secciones = [secciones]

        for sec in secciones:
            if sec.get("@codigo") != "1":  # Solo Sección I: Disposiciones generales
                continue
            deptos = sec.get("departamento", [])
            if isinstance(deptos, dict):
                deptos = [deptos]

            for dep in deptos:
                nombre_dep = dep.get("@nombre", "Estado")
                epigrafes = dep.get("epigrafe", [])
                if isinstance(epigrafes, dict):
                    epigrafes = [epigrafes]

                for epi in epigrafes:
                    rango = epi.get("@nombre", "Disposición")
                    items = epi.get("item", [])
                    if isinstance(items, dict):
                        items = [items]

                    for item in items:
                        normas.append(
                            {
                                "id": item.get("identificador"),
                                "titulo": item.get("titulo"),
                                "rango": rango,
                                "departamento": nombre_dep,
                                "fecha_boe": fecha_iso,
                                "fecha_legible": fecha_legible,
                            }
                        )
    return normas


def main():
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    hoy_fecha = ahora.date()
    fecha_minima_iso = (hoy_fecha - timedelta(days=DIAS_VENTANA - 1)).isoformat()

    historial = cargar_historial()

    # Normalizar registros antiguos si venían de una versión previa
    historial_filtrado = []
    for item in historial:
        fecha_iso = item.get("fecha_boe")
        if not fecha_iso and isinstance(item.get("fecha"), str) and "/" in item["fecha"]:
            try:
                parte_fecha = item["fecha"].split("·")[0].strip()
                fecha_iso = datetime.strptime(parte_fecha, "%d/%m/%Y").date().isoformat()
                item["fecha_boe"] = fecha_iso
            except Exception:
                fecha_iso = None
        if not item.get("fecha_legible") and item.get("fecha"):
            item["fecha_legible"] = item["fecha"]
        if fecha_iso and fecha_iso >= fecha_minima_iso:
            historial_filtrado.append(item)

    ids_existentes = {item["id"] for item in historial_filtrado if item.get("id")}
    nuevas_anadidas = 0

    # Revisar de más antiguo a más reciente dentro de los últimos 7 días
    for offset in range(DIAS_VENTANA - 1, -1, -1):
        dia_obj = hoy_fecha - timedelta(days=offset)
        fecha_yyyymmdd = dia_obj.strftime("%Y%m%d")
        fecha_iso = dia_obj.isoformat()
        fecha_legible = dia_obj.strftime("%d/%m/%Y")

        sumario = consultar_boe(fecha_yyyymmdd)
        normas_dia = extraer_normas(sumario, fecha_iso, fecha_legible)

        for n in normas_dia:
            if not n["id"] or n["id"] in ids_existentes:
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

    # Ordenar de más reciente a más antiguo y conservar solo la ventana de 7 días
    historial_final = [
        item for item in historial_filtrado
        if item.get("fecha_boe") and item["fecha_boe"] >= fecha_minima_iso
    ]
    historial_final.sort(
        key=lambda x: (x.get("fecha_boe", ""), x.get("id", "")),
        reverse=True,
    )

    if nuevas_anadidas > 0 or len(historial_final) != len(historial) or not os.path.exists(DATA_FILE):
        guardar_historial(historial_final)
        print(f"Guardado historial de {DIAS_VENTANA} días ({len(historial_final)} normas; {nuevas_anadidas} nuevas).")
    else:
        print("Sin cambios en la ventana de 7 días.")


if __name__ == "__main__":
    main()
