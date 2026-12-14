"""Gera a análise visual das fantasias que ainda não têm uma, com Ollama e fallback para OpenRouter.

Tenta primeiro o Ollama rodando em localhost (`ollama signin` para o modelo cloud).
Se o Ollama não responder ou falhar, usa o OpenRouter (modelo `openrouter/free`, que escolhe
automaticamente o melhor modelo gratuito com suporte a visão) usando OPENROUTER_API_KEY
(variável de ambiente ou arquivo .env na raiz).
Grava data/analise/<id>_analise.json, que o scripts/build_analises.py junta em output/analises.json.
Se nenhum provedor estiver disponível, avisa e termina sem erro: as que faltarem ficam para a próxima vez.

Uso: python scripts/analisar.py
"""

import base64
import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from extrair import USER_AGENT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESTINO = os.path.join(ROOT, "data", "analise")
OLLAMA = "http://localhost:11434"
MODELO = "gemma4:31b-cloud"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELO = "openrouter/free"

PROMPT = """Analise a fantasia da imagem. Responda SOMENTE com JSON válido, em português, neste formato:
{
  "cores_predominantes": [],
  "pecas_inclusas": [],
  "material_visual": "",
  "estilo_corte": "",
  "acessorios_visiveis": [],
  "tematica_detalhada": ""
}
tematica_detalhada: personagem ou tema da fantasia, em uma frase."""


def carregar_openrouter_key():
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    env_path = os.path.join(ROOT, ".env")
    if not os.path.exists(env_path):
        return ""
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "OPENROUTER_API_KEY":
                return v.strip().strip("'\"")
    return ""


def ler_json(resposta):
    # o modelo às vezes devolve o JSON dentro de ```json ... ```
    inicio, fim = resposta.find("{"), resposta.rfind("}")
    if inicio == -1 or fim == -1 or fim < inicio:
        raise ValueError("resposta não contém JSON")
    return json.loads(resposta[inicio:fim + 1])


def ollama_disponivel():
    try:
        urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=5).close()
        return True
    except OSError:
        return False


def analisar_ollama(img_bytes):
    payload = {
        "model": MODELO,
        "prompt": PROMPT,
        "images": [base64.b64encode(img_bytes).decode()],
        "stream": False,
        "options": {"temperature": 0.1},
    }
    req = urllib.request.Request(f"{OLLAMA}/api/generate", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return ler_json(json.load(resp)["response"]), MODELO, "ollama"


def analisar_openrouter(img_bytes, api_key):
    b64 = base64.b64encode(img_bytes).decode()
    payload = {
        "model": OPENROUTER_MODELO,
        "temperature": 0.1,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }
        ],
    }
    req = urllib.request.Request(
        OPENROUTER_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Title": "Passa Laco Catalogo",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.load(resp)
    content = body["choices"][0]["message"]["content"]
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    modelo_usado = body.get("model") or OPENROUTER_MODELO
    return ler_json(content), modelo_usado, "openrouter"


def analisar(img_bytes, usar_ollama=True, openrouter_key=""):
    if usar_ollama:
        try:
            return analisar_ollama(img_bytes)
        except (OSError, ValueError, KeyError) as e:
            if not openrouter_key:
                raise
            print(f"  Ollama falhou ({e}); tentando fallback OpenRouter ({OPENROUTER_MODELO})...")
    return analisar_openrouter(img_bytes, openrouter_key)


def baixar_foto(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def main():
    usar_ollama = ollama_disponivel()
    openrouter_key = carregar_openrouter_key()

    if not usar_ollama and not openrouter_key:
        print(f"Aviso: Ollama não respondeu em {OLLAMA} e OPENROUTER_API_KEY não configurada; análises puladas")
        return 0
    if not usar_ollama:
        print(f"Ollama indisponível em {OLLAMA}; usando fallback OpenRouter ({OPENROUTER_MODELO})")

    with open(os.path.join(ROOT, "output", "fantasias.json"), encoding="utf-8") as f:
        fantasias = json.load(f)
    faltando = [i for i in fantasias if not os.path.exists(os.path.join(DESTINO, f"{i['_id']}_analise.json"))]
    print(f"{len(faltando)} fantasias sem análise")

    feitas = 0
    for n, item in enumerate(faltando, start=1):
        prefixo = f"[{n}/{len(faltando)}] {item['_id']} {item['nome']}"
        try:
            foto = baixar_foto(item["imgUrl"])
        except urllib.error.HTTPError as e:
            print(f"{prefixo}: foto indisponível ({e.code})")
            continue
        except OSError as e:
            print(f"{prefixo}: erro ao baixar a foto ({e})")
            continue
        try:
            t0 = time.time()
            visual, modelo_usado, provider = analisar(foto, usar_ollama=usar_ollama, openrouter_key=openrouter_key)
            tempo = time.time() - t0
        except (OSError, ValueError, KeyError) as e:
            print(f"{prefixo}: erro na análise ({e})")
            continue
        agora = datetime.now().astimezone()
        data = {
            "id": item["_id"],
            "nome_original": item["nome"],
            "sexo": item["sexo"],
            "tipo": item["tipo"],
            "categoriaNome": item["categoriaNome"],
            "analise_visual": visual,
            "imgUrl": item["imgUrl"],
            "modelo": modelo_usado,
            "provider": provider,
            "tempo_analise_sec": round(tempo, 2),
            "data_analise": agora.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data_criacao": agora.isoformat(),
        }
        with open(os.path.join(DESTINO, f"{item['_id']}_analise.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        feitas += 1
        print(f"{prefixo} ({provider}/{modelo_usado}, {tempo:.1f}s)")

    print(f"{feitas} análises novas em data/analise/")
    return feitas


if __name__ == "__main__":
    main()
