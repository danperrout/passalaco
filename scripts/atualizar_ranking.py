"""Atualiza output/ranking.json somando o histórico base (data/ranking_base.json) com o PostHog.

Usa POSTHOG_API_KEY (Personal API Key do PostHog com permissão de leitura em Endpoints,
via variável de ambiente ou arquivo .env na raiz).
Se POSTHOG_API_KEY não estiver configurada, ainda grava o histórico base sem erro.

Uso: python scripts/atualizar_ranking.py
"""

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_PATH = os.path.join(ROOT, "data", "ranking_base.json")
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


def carregar_base():
    if not os.path.exists(BASE_PATH):
        return {}, None
    with open(BASE_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("fantasias") or {}, data.get("data")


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
    base_fantasias, base_data = carregar_base()
    agora = datetime.now(timezone.utc)
    # Soma a base no acumulado anual enquanto estiver dentro de 365 dias da importação
    incluir_base_no_ano = False
    if base_data:
        try:
            dt_base = datetime.strptime(base_data, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            incluir_base_no_ano = (agora - dt_base).days <= 365
        except ValueError:
            incluir_base_no_ano = False

    posthog_rows = {}
    api_key = carregar_posthog_key()
    if not api_key:
        print("Aviso: POSTHOG_API_KEY não configurada; usando apenas histórico base em data/ranking_base.json")
    else:
        try:
            body = buscar_ranking(api_key)
            for row in body.get("results") or []:
                if not row or len(row) < 4:
                    continue
                fid = str(row[0]).strip()
                if not fid:
                    continue
                posthog_rows[fid] = (int(row[1] or 0), int(row[2] or 0), int(row[3] or 0))
        except urllib.error.HTTPError as e:
            detalhe = e.read().decode("utf-8", errors="replace")[:300]
            print(f"Aviso: falha ao consultar PostHog ({e.code}): {detalhe}")
        except OSError as e:
            print(f"Aviso: erro de rede ao consultar PostHog ({e})")

    todos_ids = sorted(
        set(base_fantasias.keys()) | set(posthog_rows.keys()),
        key=lambda x: (int(x) if x.isdigit() else 0, x),
    )

    ordered = {}
    for fid in todos_ids:
        b = base_fantasias.get(fid) or {}
        base_v = int(b.get("v") or 0)
        base_c = int(b.get("c") or 0)
        ph_m, ph_a, ph_t = posthog_rows.get(fid, (0, 0, 0))

        m = ph_m
        a = ph_a + (base_v if incluir_base_no_ano else 0)
        t = ph_t + base_v
        c = ph_t + base_c

        if m or a or t or c:
            ordered[fid] = {"m": m, "a": a, "t": t, "c": c}

    payload = {
        "atualizadoEm": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fantasias": ordered,
    }

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    print(f"Ranking atualizado em output/ranking.json ({len(ordered)} fantasias; {len(posthog_rows)} do PostHog)")
    return len(ordered)


if __name__ == "__main__":
    main()
