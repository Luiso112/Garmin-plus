#!/usr/bin/env python3
"""
Sincronizador Continuo e Híbrido Garmin Connect+
1. Extrae métricas frescas de Garmin Connect hacia Obsidian.
2. Regenera data.json con el motor de fusión (Fénix 7 + Amazfit Helio).
3. Publica automáticamente los cambios a GitHub Pages (git push).
4. Diseñado para ejecutarse en segundo plano sin consumo innecesario de recursos.
"""

import os
import sys
import subprocess
import datetime
import json

GARMIN_FETCH_CANDIDATES = [
    "/home/luis/OBSIDIAN/Mi Cerebro Digital/000 NEXUS/SKILLS/captura/garmin-sync/garmin_fetch.py",
    "/home/luis/OBSIDIAN/Mi Cerebro Digital/000 NEXUS/HABILIDADES/captura/garmin-sync/garmin_fetch.py"
]
GARMIN_FETCH_SCRIPT = next((p for p in GARMIN_FETCH_CANDIDATES if os.path.exists(p)), GARMIN_FETCH_CANDIDATES[0])
GENERATE_DATA_SCRIPT = "/home/luis/garmin-plus/generate_data.py"
GARMIN_PLUS_DIR = "/home/luis/garmin-plus"
LOG_FILE = "/home/luis/garmin-plus/sync.log"

def log(msg):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    # Solo escrita directa al fichero: el cron redirige stdout al mismo sync.log,
    # imprimir aquí duplicaba cada línea.
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass

def run_sync():
    log("🚀 Iniciando ciclo de sincronización Garmin Connect+...")

    # 1. Ejecutar garmin_fetch.py para actualizar Obsidian con Garmin Connect
    try:
        log("1/3 Sincronizando con Garmin Connect API...")
        res_fetch = subprocess.run(
            ["/usr/bin/python3", GARMIN_FETCH_SCRIPT],
            capture_output=True,
            text=True,
            timeout=180
        )
        if res_fetch.returncode == 0:
            log("✓ Garmin Connect sincronizado.")
        else:
            log(f"Aviso en garmin_fetch: {res_fetch.stderr.strip()[:200]}")
    except Exception as e:
        log(f"Error ejecutando garmin_fetch: {e}")

    # 2. Regenerar data.json en el repositorio garmin-plus
    try:
        log("2/4 Procesando motor de fusión y generando data.json...")
        res_data = subprocess.run(
            ["/usr/bin/python3", GENERATE_DATA_SCRIPT],
            capture_output=True,
            text=True,
            timeout=60
        )
        if res_data.returncode == 0:
            log("✓ data.json actualizado con éxito.")
        else:
            log(f"Error en generate_data: {res_data.stderr.strip()}")
            return
    except Exception as e:
        log(f"Error generando data.json: {e}")
        return

    # 2a. Sincronizar actividades de Intervals.icu (Zepp -> Strava -> Intervals.icu)
    try:
        import base64, urllib.request
        from datetime import timedelta
        env_path = "/home/luis/OBSIDIAN/Mi Cerebro Digital/_PRIVADA/.env"
        env_vars = {}
        if os.path.exists(env_path):
            with open(env_path) as ef:
                for line in ef:
                    line = line.strip()
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        env_vars[k.strip()] = v.strip()
        aid = env_vars.get("INTERVALS_ATHLETE_ID")
        akey = env_vars.get("INTERVALS_API_KEY")
        if aid and akey:
            newest = datetime.datetime.now().strftime("%Y-%m-%d")
            oldest = (datetime.datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
            url = f"https://intervals.icu/api/v1/athlete/{aid}/activities?oldest={oldest}&newest={newest}"
            token = base64.b64encode(f"API_KEY:{akey}".encode()).decode()
            req = urllib.request.Request(url, headers={"Authorization": f"Basic {token}", "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                acts = json.loads(resp.read().decode())

            w_url = f"https://intervals.icu/api/v1/athlete/{aid}/wellness?oldest={oldest}&newest={newest}"
            w_req = urllib.request.Request(w_url, headers={"Authorization": f"Basic {token}", "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(w_req, timeout=15) as w_resp:
                wellness = json.loads(w_resp.read().decode())

            data_file = os.path.join(GARMIN_PLUS_DIR, "data.json")
            with open(data_file, "r", encoding="utf-8") as df:
                gdata = json.load(df)
            gdata["actividades_recientes"] = [
                {
                    "id": a.get("id"),
                    "fecha": a.get("start_date_local", "")[:16].replace("T", " "),
                    "nombre": a.get("name"),
                    "tipo": a.get("type"),
                    "duracion_min": round((a.get("moving_time") or 0) / 60, 1),
                    "calorias": a.get("calories"),
                    "fc_media": a.get("average_heartrate"),
                    "fc_max": a.get("max_heartrate"),
                    "fuente": "Intervals.icu (Zepp/Strava)"
                }
                for a in acts
            ]
            gdata["wellness_intervals"] = wellness
            if wellness:
                latest_w = wellness[-1]
                w_fecha = latest_w.get("id")
                mk = gdata.setdefault("metricas_clave", {})
                if w_fecha and (not mk.get("fecha") or w_fecha >= mk.get("fecha")):
                    mk["fecha"] = w_fecha
                    if latest_w.get("sleepSecs"):
                        mk["sueno_horas"] = round(latest_w["sleepSecs"] / 3600, 2)
                    if latest_w.get("sleepScore") is not None:
                        mk["sueno_score"] = latest_w["sleepScore"]
                    if latest_w.get("restingHR") is not None:
                        mk["rhr"] = latest_w["restingHR"]
                    if latest_w.get("hrv") is not None:
                        mk["hrv"] = latest_w["hrv"]
                    if latest_w.get("steps") is not None:
                        mk["pasos"] = latest_w["steps"]
            with open(data_file, "w", encoding="utf-8") as df:
                json.dump(gdata, df, indent=2, ensure_ascii=False)
            log(f"✓ Intervals.icu: {len(acts)} actividades y {len(wellness)} días de wellness sincronizados en data.json.")
    except Exception as e:
        log(f"Aviso en Intervals.icu: {e}")

    # 2b. Calcular y escribir métricas de carga aguda/crónica (ACWR)
    try:
        log("3/4 Calculando ratio ACWR anti-lesión (stamina_ratio)...")
        stamina_script = os.path.join(GARMIN_PLUS_DIR, "stamina_ratio.py")
        if os.path.exists(stamina_script):
            res_acwr = subprocess.run(
                ["/usr/bin/python3", stamina_script, "--write"],
                capture_output=True,
                text=True,
                timeout=30
            )
            if res_acwr.returncode == 0:
                log("✓ Carga aguda/crónica (ACWR) calculada y guardada.")
            else:
                log(f"Aviso en stamina_ratio: {res_acwr.stderr.strip()[:200]}")
    except Exception as e:
        log(f"Error calculando ACWR: {e}")

    # 3. Comprobar si hay cambios y hacer git push a GitHub Pages
    try:
        log("3/3 Comprobando cambios para GitHub Pages...")
        # Red de seguridad: no publicar data.json roto
        smoke = subprocess.run(
            ["/usr/bin/python3", os.path.join(GARMIN_PLUS_DIR, "smoke_test.py")],
            capture_output=True, text=True, timeout=30)
        if smoke.returncode != 0:
            log(f"⛔ smoke_test falló: {smoke.stdout.strip()[:200]} — push cancelado")
            return
        status = subprocess.run(
            ["git", "-C", GARMIN_PLUS_DIR, "status", "--porcelain"],
            capture_output=True,
            text=True
        ).stdout.strip()

        if status:
            subprocess.run(["git", "-C", GARMIN_PLUS_DIR, "add", "data.json", "index.html"], check=True)
            commit_msg = f"sync: auto-sync metrics {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}"
            subprocess.run(["git", "-C", GARMIN_PLUS_DIR, "commit", "-m", commit_msg], check=True)
            res_push = subprocess.run(["git", "-C", GARMIN_PLUS_DIR, "push", "origin", "main"], capture_output=True, text=True)
            if res_push.returncode == 0:
                log("✅ GitHub Pages actualizado con éxito vía git push.")
            else:
                log(f"Aviso en git push: {res_push.stderr.strip()[:200]}")
        else:
            log("ℹ️ No hay cambios pendientes, data.json ya estaba actualizado.")
    except Exception as e:
        log(f"Error al publicar en GitHub: {e}")

    # 5. Generar nota diaria en Obsidian (900 DIARIO/YYYY-MM-DD.md) si no existe
    try:
        data_file = os.path.join(GARMIN_PLUS_DIR, "data.json")
        with open(data_file, "r", encoding="utf-8") as df:
            gdata = json.load(df)
        mk = gdata.get("metricas_clave", {})
        hoy = mk.get("fecha") or datetime.datetime.now().strftime("%Y-%m-%d")
        diario_path = f"/home/luis/OBSIDIAN/Mi Cerebro Digital/900 DIARIO/{hoy}.md"
        if not os.path.exists(diario_path):
            fases = mk.get("sueno_fases", {})
            sueno_h = mk.get("sueno_horas", 0) or 0
            if not sueno_h and isinstance(fases, dict):
                import re
                total_min = 0
                for k in ("profundo", "rem", "ligero"):
                    val = str(fases.get(k, ""))
                    m_h = re.search(r"(\d+)\s*h", val)
                    m_m = re.search(r"(\d+)\s*m", val)
                    total_min += (int(m_h.group(1)) * 60 if m_h else 0) + (int(m_m.group(1)) if m_m else 0)
                if total_min > 0:
                    sueno_h = round(total_min / 60, 2)
            acts = [a for a in gdata.get("actividades_recientes", []) if str(a.get("fecha", "")).startswith(hoy)]
            acts_md = ""
            if acts:
                acts_md = "\n## 🏃 Entrenamientos\n" + "\n".join(
                    f"- **{a.get('nombre')}** ({a.get('tipo')}): {a.get('duracion_min')} min | FC media `{a.get('fc_media')} bpm`"
                    for a in acts
                ) + "\n"
            contenido = (
                f"---\nfecha: {hoy}\ntipo: diario\npasos: {mk.get('pasos', 0)}\n"
                f"sueno_horas: {sueno_h}\nfc_reposo: {mk.get('rhr', 0)}\nhrv: {mk.get('hrv', 0)}\n---\n\n"
                f"# {hoy}\n\n"
                f"> [!info] Biometría Matutina (Apple Health / Fusión)\n"
                f"> - **Sueño:** {sueno_h} h (Score: {mk.get('sueno_score', '-')}) — "
                f"Profundo: {fases.get('profundo', '-')} | REM: {fases.get('rem', '-')} | Ligero: {fases.get('ligero', '-')}\n"
                f"> - **Cardio:** FC Reposo: {mk.get('rhr', 0)} bpm | VFC/HRV: {mk.get('hrv', 0)} ms\n"
                f"> - **Actividad:** {mk.get('pasos', 0)} pasos\n"
                f"{acts_md}"
            )
            with open(diario_path, "w", encoding="utf-8") as nf:
                nf.write(contenido)
            log(f"✓ Nota diaria creada en {diario_path}")
    except Exception as e:
        log(f"Aviso generando nota diaria: {e}")

if __name__ == "__main__":
    run_sync()
