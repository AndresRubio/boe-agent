"""Mide, por petición, carga, prefill y generación contra Ollama con el prompt real de la demo.
uso: medir.py <modelo> <gpu|cpu> [n_preguntas]"""
import json, sys, time
import httpx
from boe_agent.db.conexion import conectar
from boe_agent.pregunta import esquema, instrucciones
from boe_agent.pregunta.traductor import FORMATO

modelo, modo = sys.argv[1], sys.argv[2]
n = int(sys.argv[3]) if len(sys.argv) > 3 else 3
conn = conectar("postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe")
texto = esquema.texto_del_esquema(conn); conn.close()
ejemplos = instrucciones.cargar_ejemplos()
preguntas = ["¿Cuántas concesiones vigentes hay?", "¿Qué diez órganos adjudicaron más lotes?",
             "¿Cuánta ayuda equivalente se concedió en enero de 2025?", "¿Cuántos adjudicatarios distintos hay?",
             "¿Qué convocante tiene el mayor índice HHI?"][:n]
cliente = httpx.Client(timeout=900)
url = "http://localhost:11434"
cliente.post(f"{url}/api/generate", json={"model": modelo, "keep_alive": 0})
print(f"modelo={modelo} modo={modo} huella={instrucciones.huella(texto, ejemplos)}")
for i, q in enumerate(preguntas):
    msgs = instrucciones.mensajes(texto, ejemplos, q)
    opciones = {"temperature": 0, "num_ctx": 8192}
    if modo == "cpu":
        opciones["num_gpu"] = 0
    cuerpo = {"model": modelo, "messages": [{"role": m.rol, "content": m.contenido} for m in msgs],
              "stream": False, "format": FORMATO, "keep_alive": -1, "think": False, "options": opciones}
    t = time.monotonic()
    r = cliente.post(f"{url}/api/chat", json=cuerpo).json()
    pared = time.monotonic() - t
    ns = lambda k: r.get(k, 0) / 1e9
    pe, ec = r.get("prompt_eval_count"), r.get("eval_count")
    print(json.dumps({"i": i, "pared_s": round(pared, 2), "carga_s": round(ns("load_duration"), 2),
        "prefill_tokens": pe, "prefill_s": round(ns("prompt_eval_duration"), 2),
        "prefill_tok_s": round(pe / ns("prompt_eval_duration"), 1) if pe and r.get("prompt_eval_duration") else None,
        "gen_tokens": ec, "gen_s": round(ns("eval_duration"), 2),
        "gen_tok_s": round(ec / ns("eval_duration"), 1) if ec and r.get("eval_duration") else None}), flush=True)
ps = cliente.get(f"{url}/api/ps").json()
print("ps:", [(m["name"], round(m["size"]/1e9, 2), round(m.get("size_vram", 0)/1e9, 2)) for m in ps["models"]])
cliente.post(f"{url}/api/generate", json={"model": modelo, "keep_alive": 0})
