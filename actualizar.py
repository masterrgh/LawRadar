import json
import os
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

API_KEY = os.environ.get("GEMINI_API_KEY", "")
DATA_FILE = "leyes.json"


def cargar_historial():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def guardar_historial(datos):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)


def consultar_boe(fecha_str):
    url = f"https://www.boe.es/datosabiertos/api/boe/sumario/{fecha_str}"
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
            "resumen": "Sin clave API configurada. Consulta el enlace oficial del BOE."
        }

    prompt = (
        f"Analiza esta norma publicada hoy en el BOE de España:\n"
        f"- Título: {titulo}\n"
        f"- Rango: {rango}\n"
        f"- Departamento: {departamento}\n\n"
        "Devuelve SOLO un JSON válido (sin bloques markdown) con exactamente estas 3 claves:\n"
        '1. "tipo": clasifícalo en "Nueva Ley", "Reforma", "Derogación" o "Real Decreto / Orden".\n'
        '2. "impulsor": quién lo aprueba o impulsa de forma clara (ej: Gobierno / Ministerio de...).\n'
        '3. "resumen": explicación clara y directa en máximo 3 líneas sobre qué cambia en la práctica para el ciudadano.'
    )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={API_KEY}"
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"}
    }).encode("utf-8")

    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            texto = res["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(texto)
    except Exception:
        return {
            "tipo": rango,
            "impulsor": departamento,
            "resumen": titulo
        }


def extraer_normas(sumario):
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
                        normas.append({
                            "id": item.get("identificador"),
                            "titulo": item.get("titulo"),
                            "rango": rango,
                            "departamento": nombre_dep,
                            "url_pdf": item.get("url_pdf", {}).get("#text", "") if isinstance(item.get("url_pdf"), dict) else "",
                            "url_html": item.get("url_html", {}).get("#text", "") if isinstance(item.get("url_html"), dict) else ""
                        })
    return normas


def main():
    ahora = datetime.now(ZoneInfo("Europe/Madrid"))
    fecha_api = ahora.strftime("%Y%m%d")
    fecha_legible = ahora.strftime("%d/%m/%Y · %H:%M")

    historial = cargar_historial()
    ids_existentes = {item["id"] for item in historial}

    sumario = consultar_boe(fecha_api)
    normas_hoy = extraer_normas(sumario)

    nuevas = 0
    for n in normas_hoy:
        if not n["id"] or n["id"] in ids_existentes:
            continue

        analisis = resumir_con_ia(n["titulo"], n["departamento"], n["rango"])
        ficha = {
            "id": n["id"],
            "titulo": n["titulo"],
            "fecha": fecha_legible,
            "rango": n["rango"],
            "tipo": analisis.get("tipo", n["rango"]),
            "impulsor": analisis.get("impulsor", n["departamento"]),
            "resumen": analisis.get("resumen", ""),
            "url": f"https://www.boe.es/diario_boe/txt.php?id={n['id']}"
        }
        historial.insert(0, ficha)
        ids_existentes.add(n["id"])
        nuevas += 1

    if nuevas > 0 or not os.path.exists(DATA_FILE):
        guardar_historial(historial[:200])
        print(f"Guardadas {nuevas} novedades.")
    else:
        print("Sin novedades.")


if __name__ == "__main__":
    main()
