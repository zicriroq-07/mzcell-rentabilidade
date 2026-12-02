"""Agente Ads: pedidos de relatório SEPARADOS da interpretação.
  solicitar() cria os 3 relatórios na Amazon e GRAVA os ids com o horário (não espera);
  atualizar()/baixar() consultam e baixam depois; cada relatório pronto grava o TEMPO que a Amazon levou
  em dados/tempos_relatorios.jsonl, e estimativa() usa esse histórico para dizer quando vale interpretar."""
import gzip
import json
import os
import re
from datetime import datetime

import httpx

from agentes.ads import regras
from marketplaces.amazon import ads_api

TEMPOS = os.path.join(regras.DADOS, "tempos_relatorios.jsonl")
PADRAO_SEG = 1200          # sem histórico: espera 20 min até a primeira tentativa

# nome -> (nome do relatório, tipo, colunas, agrupamento). Fonte única: a coleta usa o mesmo dicionário.
#   o 5º item é a janela própria em dias (None = a janela do lote). 'termos30' decide NEGATIVAR: exige zero venda em 30 dias.
SPECS = {
    "termos": ("agente termos", "spSearchTerm", ["campaignId", "campaignName", "adGroupId", "searchTerm", "clicks", "cost", "purchases14d", "sales14d"], ["searchTerm"], None),
    "termos30": ("agente termos 30d", "spSearchTerm", ["campaignId", "campaignName", "adGroupId", "searchTerm", "clicks", "cost", "purchases14d", "sales14d"], ["searchTerm"], 30),
    "alvos": ("agente alvos", "spTargeting", ["campaignId", "campaignName", "adGroupId", "keywordId", "targeting", "matchType", "clicks", "cost", "purchases14d", "sales14d"], ["targeting"], None),
    "camps": ("agente campanhas", "spCampaigns", ["campaignId", "campaignName", "clicks", "cost", "purchases14d", "sales14d", "impressions"], ["campaign"], None),
}


def periodo_do_spec(dias, de, ate):
    """Janela do relatório: a do lote ou, se o spec pedir `dias`, os `dias` terminando em `ate`."""
    if not dias:
        return de, ate
    from datetime import date, timedelta
    return (date.fromisoformat(ate) - timedelta(days=dias - 1)).isoformat(), ate


def _agora():
    return datetime.now().isoformat(timespec="seconds")


def _dt(s):
    return datetime.fromisoformat(s)


def arquivo(modo, conta):
    return os.path.join(regras.DADOS, f"pedidos_{modo}_{conta}.json")


def pendente(modo, conta):
    try:
        with open(arquivo(modo, conta), encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        return None


def _gravar(lote):
    os.makedirs(regras.DADOS, exist_ok=True)
    with open(arquivo(lote["modo"], lote["conta"]), "w", encoding="utf-8") as f:
        json.dump(lote, f, ensure_ascii=False, indent=1)


def id_duplicado(msg):
    """HTTP 425 'The Request is a duplicate of : <id>': devolve o id do relatório que a Amazon já tinha (ou None)."""
    if "425" not in msg or "duplicate" not in msg.lower():
        return None
    achou = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", msg)
    return achou.group(1) if achou else None


def _criado_em(m, rid):
    """Horário local em que a Amazon criou o relatório (para medir o tempo desde o pedido original)."""
    try:
        s = ads_api._chamar(m["conta"], "GET", f"/reporting/reports/{rid}")
        return datetime.fromisoformat(s["createdAt"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None).isoformat(timespec="seconds")
    except Exception:   # noqa: BLE001 — sem o horário original só perde precisão da medição
        return None


def solicitar(m, modo, de, ate, n_campanhas):
    """Cria os relatórios e sai. Devolve o lote gravado."""
    lote = {"modo": modo, "conta": m["conta"], "periodo": [de, ate], "n_campanhas": n_campanhas, "criado": _agora(), "relatorios": {}}
    for chave, (nome, tipo, cols, agrupar, dias_spec) in SPECS.items():
        cfg = {"adProduct": "SPONSORED_PRODUCTS", "groupBy": agrupar, "columns": cols, "reportTypeId": tipo, "format": "GZIP_JSON", "timeUnit": "SUMMARY"}
        de_s, ate_s = periodo_do_spec(dias_spec, de, ate)
        corpo = {"name": f"{nome} {modo}", "startDate": de_s, "endDate": ate_s, "configuration": cfg}
        pedido_em = _agora()
        try:
            rid = ads_api._chamar(m["conta"], "POST", "/reporting/reports", corpo, ctype="application/vnd.createasyncreportrequest.v3+json")["reportId"]
        except ads_api.ErroAds as e:
            rid = id_duplicado(str(e))
            if not rid:                                  # outro erro: sobe como estava
                raise
            pedido_em = _criado_em(m, rid) or pedido_em  # a Amazon já tem esse relatório: reaproveita (e mede o tempo desde o pedido original)
        lote["relatorios"][chave] = {"id": rid, "tipo": tipo, "pedido_em": pedido_em, "status": "PENDING", "url": None}
    _gravar(lote)
    return lote


def atualizar(m, lote):
    """Consulta o status dos que ainda não terminaram. Registra o tempo de cada relatório que ficou pronto."""
    for chave, r in lote["relatorios"].items():
        if r["status"] in ("COMPLETED", "FAILURE"):
            continue
        s = ads_api._chamar(m["conta"], "GET", f"/reporting/reports/{r['id']}")
        r["status"] = s.get("status", r["status"])
        r["ultima_consulta"] = _agora()
        if r["status"] == "COMPLETED":
            r["url"], r["pronto_detectado_em"] = s.get("url"), _agora()
            r["seg_ate_detectar"] = round((_dt(r["pronto_detectado_em"]) - _dt(r["pedido_em"])).total_seconds())
            fim = s.get("generatedAt") or s.get("updatedAt")
            if s.get("createdAt") and fim:                          # tempo real de geração, se a Amazon informar
                try:
                    c, u = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (s["createdAt"], fim))
                    r["seg_geracao_amazon"] = round((u - c).total_seconds())
                except ValueError:
                    pass
            _registrar_tempo(lote, chave, r)
        elif r["status"] == "FAILURE":
            r["erro"] = str(s.get("failureReason"))[:200]
    _gravar(lote)
    return lote


def _registrar_tempo(lote, chave, r):
    os.makedirs(regras.DADOS, exist_ok=True)
    p = _dt(r["pedido_em"])
    reg = {"tipo": r["tipo"], "chave": chave, "conta": lote["conta"], "modo": lote["modo"], "dias": SPECS[chave][4] or ((_dt(lote["periodo"][1]) - _dt(lote["periodo"][0])).days + 1),
           "n_campanhas": lote["n_campanhas"], "pedido_em": r["pedido_em"], "hora": p.hour, "dia_semana": p.weekday(),
           "segundos": r["seg_ate_detectar"], "seg_geracao_amazon": r.get("seg_geracao_amazon")}
    with open(TEMPOS, "a", encoding="utf-8") as f:
        f.write(json.dumps(reg, ensure_ascii=False) + "\n")


def todos_prontos(lote):
    return all(r["status"] == "COMPLETED" for r in lote["relatorios"].values())


def falhou(lote):
    return [k for k, r in lote["relatorios"].items() if r["status"] == "FAILURE"]


def baixar(lote):
    return {k: json.loads(gzip.decompress(httpx.get(r["url"], timeout=180).content).decode("utf-8")) for k, r in lote["relatorios"].items()}


def consumir(lote):
    """Marca o lote como já interpretado (guarda o arquivo com carimbo, para auditoria)."""
    ant = arquivo(lote["modo"], lote["conta"])
    if os.path.exists(ant):
        os.replace(ant, ant.replace(".json", f"_feito_{datetime.now():%Y%m%d_%H%M}.json"))


# ---------------------------------------------------------------- aprendizado dos tempos
def historico():
    try:
        with open(TEMPOS, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


def _pct(vals, p):
    v = sorted(vals)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


def estimativa(tipo=None, chave=None):
    """(p50, p90, n) em segundos para o tipo de relatório (ou o relatório específico, se já houver histórico dele);
    sem histórico usa PADRAO_SEG."""
    h = historico()
    vals = [x["segundos"] for x in h if chave and x.get("chave") == chave]
    if not vals:
        vals = [x["segundos"] for x in h if tipo is None or x["tipo"] == tipo]
    if not vals:
        return PADRAO_SEG, PADRAO_SEG * 2, 0
    return _pct(vals, 50), _pct(vals, 90), len(vals)


def prevista_pronto(lote):
    """Horário previsto (p90 do histórico do relatório mais lento) para tentar interpretar."""
    from datetime import timedelta
    esp = max(estimativa(r["tipo"], k)[1] for k, r in lote["relatorios"].items())
    return _dt(lote["criado"]) + timedelta(seconds=esp)


def resumo_tempos():
    h = historico()
    if not h:
        return "Ainda sem histórico: rode 'solicitar' e depois 'interpretar' para o agente aprender."
    out = [f"Tempos aprendidos ({len(h)} relatórios):"]
    for tipo in sorted({x["tipo"] for x in h}):
        p50, p90, n = estimativa(tipo)
        out.append(f"- {tipo}: mediana {p50 // 60} min, p90 {p90 // 60} min (n={n})")
    por_hora = {}
    for x in h:
        por_hora.setdefault(x["hora"], []).append(x["segundos"])
    if len(por_hora) > 1:
        melhor = min(por_hora, key=lambda k: sum(por_hora[k]) / len(por_hora[k]))
        out.append(f"- hora do pedido mais rápida até agora: {melhor:02d}h (média {sum(por_hora[melhor]) // len(por_hora[melhor]) // 60} min)")
    return "\n".join(out)
