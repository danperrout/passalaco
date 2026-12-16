"""Atualiza o histórico mensal (output/ranking/AAAA-MM.json) e o consolidado (output/ranking.json).

Fluxo diário:
1. Consulta o endpoint `passalaco_ranking_mensal` do PostHog (usando POSTHOG_API_KEY)
   e atualiza os arquivos mensais `output/ranking/AAAA-MM.json` sem apagar meses anteriores
   já salvos no repositório (preserva histórico mesmo além da retenção de 1 ano do PostHog).
2. Consolida `data/ranking_base.json` + todos os `output/ranking/AAAA-MM.json` em `output/ranking.json`:
   - `m`: visualizações do mês atual (AAAA-MM no horário de Brasília)
   - `a`: soma dos últimos 12 meses + histórico base (enquanto dentro de 1 ano da importação)
   - `t`: total geral (todos os meses + histórico base)
   - `c`: total de cliques (todos os meses + cliques do histórico base)

Se POSTHOG_API_KEY não estiver configurada, ainda consolida os arquivos locais sem erro.

Uso: python scripts/atualizar_ranking.py
"""

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_PATH = os.path.join(ROOT, "data", "ranking_base.json")
MONTHLY_DIR = os.path.join(ROOT, "output", "ranking")
OUTPUT_PATH = os.path.join(ROOT, "output", "ranking.json")
POSTHOG_HOST = os.environ.get("POSTHOG_HOST", "https://us.posthog.com").rstrip("/")
POSTHOG_PROJECT_ID = os.environ.get("POSTHOG_PROJECT_ID", "569908").strip()
POSTHOG_ENDPOINT = os.environ.get("POSTHOG_RANKING_ENDPOINT", "passalaco_ranking_mensal").strip()
POSTHOG_ENDPOINT_VERSION = os.environ.get("POSTHOG_RANKING_VERSION", "2").strip()
BRT = timezone(timedelta(hours=-3))
MONTH_FILE_RE = re.compile(r"^(\d{4}-\d{2})\.json$")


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


def buscar_ranking_mensal(api_key):
    url = f"{POSTHOG_HOST}/api/projects/{POSTHOG_PROJECT_ID}/endpoints/{POSTHOG_ENDPOINT}/run?version={POSTHOG_ENDPOINT_VERSION}"
    req = urllib.request.Request(
        url,
        data=json.dumps({}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "PassaLaco-Ranking-Sync/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def sort_ids(ids):
    return sorted(ids, key=lambda x: (int(x) if x.isdigit() else 0, x))


def carregar_meses_locais():
    meses = {}
    if not os.path.isdir(MONTHLY_DIR):
        return meses
    for fname in sorted(os.listdir(MONTHLY_DIR)):
        m = MONTH_FILE_RE.match(fname)
        if not m:
            continue
        mes = m.group(1)
        with open(os.path.join(MONTHLY_DIR, fname), encoding="utf-8") as f:
            data = json.load(f)
        meses[mes] = {str(k): int(v or 0) for k, v in (data.get("fantasias") or {}).items() if int(v or 0) > 0}
    return meses


def salvar_mes(mes, contagem, agora_iso):
    os.makedirs(MONTHLY_DIR, exist_ok=True)
    ordered = {k: contagem[k] for k in sort_ids(contagem.keys()) if contagem[k] > 0}
    payload = {
        "mes": mes,
        "atualizadoEm": agora_iso,
        "fantasias": ordered,
    }
    path = os.path.join(MONTHLY_DIR, f"{mes}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")


def ultimos_12_meses(mes_atual):
    ano, mes = map(int, mes_atual.split("-"))
    lista = set()
    for _ in range(12):
        lista.add(f"{ano:04d}-{mes:02d}")
        mes -= 1
        if mes == 0:
            mes = 12
            ano -= 1
    return lista


def main():
    base_fantasias, base_data = carregar_base()
    agora_utc = datetime.now(timezone.utc)
    agora_iso = agora_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    mes_atual = agora_utc.astimezone(BRT).strftime("%Y-%m")

    # Carrega meses já gravados em output/ranking/AAAA-MM.json
    meses = carregar_meses_locais()
    meses_atualizados = 0

    api_key = carregar_posthog_key()
    if not api_key:
        print("Aviso: POSTHOG_API_KEY não configurada; consolidando apenas arquivos locais")
    else:
        try:
            body = buscar_ranking_mensal(api_key)
            por_mes_ph = {}
            for row in body.get("results") or []:
                if not row or len(row) < 3:
                    continue
                mes = str(row[0]).strip()
                fid = str(row[1]).strip()
                views = int(row[2] or 0)
                if not mes or not fid or views <= 0:
                    continue
                por_mes_ph.setdefault(mes, {})[fid] = views

            for mes, contagem in sorted(por_mes_ph.items()):
                # Mantém o maior valor caso um mês antigo tenha dados preservados além da retenção
                existente = meses.get(mes, {})
                combinado = dict(existente)
                for fid, views in contagem.items():
                    combinado[fid] = max(combinado.get(fid, 0), views)
                meses[mes] = combinado
                salvar_mes(mes, combinado, agora_iso)
                meses_atualizados += 1
        except urllib.error.HTTPError as e:
            detalhe = e.read().decode("utf-8", errors="replace")[:300]
            print(f"Aviso: falha ao consultar PostHog ({e.code}): {detalhe}")
        except OSError as e:
            print(f"Aviso: erro de rede ao consultar PostHog ({e})")

    # Soma a base no acumulado anual enquanto estiver dentro de 365 dias da importação
    incluir_base_no_ano = False
    if base_data:
        try:
            dt_base = datetime.strptime(base_data, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            incluir_base_no_ano = (agora_utc - dt_base).days <= 365
        except ValueError:
            incluir_base_no_ano = False

    janela_ano = ultimos_12_meses(mes_atual)
    soma_mes_atual = meses.get(mes_atual, {})
    soma_ano = {}
    soma_total = {}
    for mes, contagem in meses.items():
        no_ano = mes in janela_ano
        for fid, views in contagem.items():
            soma_total[fid] = soma_total.get(fid, 0) + views
            if no_ano:
                soma_ano[fid] = soma_ano.get(fid, 0) + views

    todos_ids = sort_ids(set(base_fantasias.keys()) | set(soma_total.keys()))
    ordered = {}
    for fid in todos_ids:
        b = base_fantasias.get(fid) or {}
        base_v = int(b.get("v") or 0)
        base_c = int(b.get("c") or 0)
        ph_m = soma_mes_atual.get(fid, 0)
        ph_a = soma_ano.get(fid, 0)
        ph_t = soma_total.get(fid, 0)

        m = ph_m
        a = ph_a + (base_v if incluir_base_no_ano else 0)
        t = ph_t + base_v
        c = ph_t + base_c

        if m or a or t or c:
            ordered[fid] = {"m": m, "a": a, "t": t, "c": c}

    payload = {
        "atualizadoEm": agora_iso,
        "mesAtual": mes_atual,
        "meses": sorted(meses.keys(), reverse=True),
        "fantasias": ordered,
    }

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")

    print(
        f"Ranking atualizado em output/ranking.json ({len(ordered)} fantasias; "
        f"{meses_atualizados} mês(es) atualizados em output/ranking/)"
    )
    return len(ordered)


if __name__ == "__main__":
    main()
