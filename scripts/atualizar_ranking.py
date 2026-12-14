"""Atualiza output/ranking.json com as visualizações reais das fantasias via Endpoint do PostHog.

Usa POSTHOG_API_KEY (Personal API Key do PostHog com permissão de leitura em Endpoints,
via variável de ambiente ou arquivo .env na raiz).
Se POSTHOG_API_KEY não estiver configurada, avisa e termina sem erro.

Uso: python scripts/atualizar_ranking.py
"""

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_PATH = os.path.join(ROOT, "output", "ranking.json")
POSTHOG_HOST = os.environ.get("POSTHOG_HOST", "https://us.posthog.com").rstrip("/")
POSTHOG_PROJECT_ID = os.environ.get("POSTHOG_PROJECT_ID", "569908").strip()
POSTHOG_ENDPOINT = os.environ.get("POSTHOG_RANKING_ENDPOINT", "passalaco_ranking_fantasias").strip()
POSTHOG_ENDPOINT_VERSION = os.environ.get("POSTHOG_RANKING_VERSION", "1").strip()


def carregar_posthog_key():
    key = os.environ.get("POSTHOG_API_KEY", "").strip()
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
            if k.strip() == "POSTHOG_API_KEY":
                return v.strip().strip("'\"")
    return ""


def buscar_ranking(api_key):
    url = f"{POSTHOG_HOST}/api/projects/{POSTHOG_PROJECT_ID}/endpoints/{POSTHOG_ENDPOINT}/run?version={POSTHOG_ENDPOINT_VERSION}"
    req = urllib.request.Request(
        url,
        data=json.dumps({}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "PassaLaco-Ranking-Sync/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def main():
    api_key = carregar_posthog_key()
    if not api_key:
        print("Aviso: POSTHOG_API_KEY não configurada; atualização do ranking pulada")
        return 0

    try:
        body = buscar_ranking(api_key)
    except urllib.error.HTTPError as e:
        detalhe = e.read().decode("utf-8", errors="replace")[:300]
        print(f"Aviso: falha ao consultar PostHog ({e.code}): {detalhe}")
        return 0
    except OSError as e:
        print(f"Aviso: erro de rede ao consultar PostHog ({e})")
        return 0

    rows = body.get("results") or []
    fantasias = {}
    for row in rows:
        if not row or len(row) < 4:
            continue
        fid = str(row[0]).strip()
        if not fid:
            continue
        fantasias[fid] = {
            "m": int(row[1] or 0),
            "a": int(row[2] or 0),
            "t": int(row[3] or 0),
        }

    # Mantém ordem determinística por ID para evitar diffs desnecessários no git
    ordered = {k: fantasias[k] for k in sorted(fantasias, key=lambda x: (int(x) if x.isdigit() else 0, x))}
    payload = {
        "atualizadoEm": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fantasias": ordered,
    }

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    print(f"Ranking atualizado em output/ranking.json ({len(ordered)} fantasias com visualizações)")
    return len(ordered)


if __name__ == "__main__":
    main()
