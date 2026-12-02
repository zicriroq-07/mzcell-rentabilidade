"""Agente Ads: leitura (nunca escreve). Relatórios assíncronos da Ads API v3, anúncios e preços vigentes."""
import collections
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import quote

from agentes.ads import regras
from agentes.vitrine import ads_cliente as ads
from marketplaces.amazon import ads_api, api


def _f(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def campanhas(m):
    todas = ads.listar(m["conta"], ads.CT["campaign"], "campaigns", {})
    return [c for c in todas if regras.campanha_do_mandato(m, c["name"], c["campaignId"])]


def _rel(m, nome, tipo, de, ate, cols, agrupar):
    # relatório de termos de busca de muitas campanhas é pesado: espera até 40 min (o padrão da ads_api é 15)
    return ads_api.relatorio(m["conta"], nome, tipo, de, ate, cols, agrupar, diario=False, espera_max=2400)


def relatorios(m, de, ate, brutos=None):
    """Devolve (termos, alvos, campanhas, termos30) já somados. Se `brutos` (relatórios já baixados pelo modo separado
    solicitar/interpretar) vier preenchido, NÃO espera a Amazon; senão pede todos em paralelo e espera."""
    if brutos is None:
        from agentes.ads.pedidos import SPECS, periodo_do_spec
        with ThreadPoolExecutor(len(SPECS)) as ex:
            fut = {k: ex.submit(_rel, m, v[0], v[1], *periodo_do_spec(v[4], de, ate), v[2], v[3]) for k, v in SPECS.items()}
            brutos = {k: f.result() for k, f in fut.items()}

    def soma(linhas, chave):
        agg = collections.defaultdict(lambda: collections.Counter())
        meta = {}
        for linha in linhas:
            if not regras.campanha_do_mandato(m, linha.get("campaignName", ""), linha.get("campaignId")):
                continue
            k = chave(linha)
            meta[k] = linha
            for c in ("clicks", "cost", "purchases14d", "sales14d", "impressions"):
                agg[k][c] += _f(linha.get(c))
        return agg, meta

    def termos_de(linhas):
        t_agg, t_meta = soma(linhas, lambda x: (str(x["campaignId"]), str(x["adGroupId"]), x.get("searchTerm", "")))
        return [{"campanha_id": k[0], "campanha": t_meta[k]["campaignName"], "grupo_id": k[1], "termo": k[2], "cliques": v["clicks"],
                 "gasto": v["cost"], "pedidos": v["purchases14d"], "vendas": v["sales14d"]} for k, v in t_agg.items()]

    termos = termos_de(brutos["termos"])
    termos30 = termos_de(brutos["termos30"]) if brutos.get("termos30") is not None else []
    a_agg, a_meta = soma(brutos["alvos"], lambda x: (str(x["campaignId"]), str(x["adGroupId"]), str(x.get("keywordId")), x.get("targeting", "")))
    alvos = [{"campanha_id": k[0], "campanha": a_meta[k]["campaignName"], "grupo_id": k[1], "alvo_id": k[2], "alvo": k[3],
              "cliques": v["clicks"], "gasto": v["cost"], "pedidos": v["purchases14d"], "vendas": v["sales14d"]} for k, v in a_agg.items()]
    c_agg, c_meta = soma(brutos["camps"], lambda x: str(x["campaignId"]))
    camps = {k: {"campanha": c_meta[k]["campaignName"], "cliques": v["clicks"], "gasto": v["cost"], "pedidos": v["purchases14d"],
                 "vendas": v["sales14d"], "impressoes": v["impressions"]} for k, v in c_agg.items()}
    return termos, alvos, camps, termos30


def datas_criacao(m, sid, skus, espera=0.25):
    """{sku: 'AAAA-MM-DDT...'} com a data de CRIAÇÃO do anúncio (Listings API, summaries.createdDate). A data não muda,
    então fica em cache (dados/fases_<conta>.json) e só SKUs novos são consultados."""
    import json
    import os
    import time
    arq = os.path.join(regras.DADOS, f"fases_{m['conta']}.json")
    try:
        with open(arq, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    novos = [s for s in skus if s and s not in cache]
    for s in novos:
        st, b = api.get(m["conta"], f"/listings/2021-08-01/items/{sid}/{quote(s, safe='')}", marketplaceIds=api.MARKETPLACE_BR, includedData="summaries")
        if st == 200 and (b.get("summaries") or []):
            cache[s] = (b["summaries"][0] or {}).get("createdDate")
        time.sleep(espera)
    if novos:
        os.makedirs(regras.DADOS, exist_ok=True)
        with open(arq, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
    return {s: cache.get(s) for s in skus}


def skus_por_campanha(m, ids):
    f = {"campaignIdFilter": {"include": [str(i) for i in ids]}}
    out = {}
    for p in ads.listar(m["conta"], ads.CT["productAd"], "productAds", f):
        out.setdefault(str(p["campaignId"]), p.get("sku"))
    return out


def agrupar_skus_ativos(produtos):
    """{campaignId: {'skus': set, 'asins': set}} só com anúncios ATIVOS. Anúncio pausado/arquivado não anuncia nada:
    uma campanha geral com a fruteira pausada não está 'cobrindo' a fruteira, então o Agente Ads pode trabalhá-la."""
    out = {}
    for p in produtos:
        if p.get("state") != "ENABLED":
            continue
        d = out.setdefault(str(p["campaignId"]), {"skus": set(), "asins": set()})
        if p.get("sku"):
            d["skus"].add(p["sku"])
        if p.get("asin"):
            d["asins"].add(p["asin"])
    return out


def skus_todos(m, ids):
    """Anúncios ATIVOS de cada campanha (todos, não só o primeiro)."""
    f = {"campaignIdFilter": {"include": [str(i) for i in ids]}}
    return agrupar_skus_ativos(ads.listar(m["conta"], ads.CT["productAd"], "productAds", f))


def _listar_direto(m, caminho, tipo, chave, ids):
    """O listar() do projeto lê a chave errada para targets; aqui lê a chave certa e pagina."""
    out, token = [], None
    while True:
        corpo = {"campaignIdFilter": {"include": [str(i) for i in ids]}, "maxResults": 1000}
        if token:
            corpo["nextToken"] = token
        r = ads.chamar(m["conta"], "POST", caminho, corpo, tipo)
        out += r.get(chave, [])
        token = r.get("nextToken")
        if not token:
            return out


def lances(m, ids):
    """{'keywords': {id: {bid,state,grupo}}, 'targets': {id: {...}}, 'grupos': {id: defaultBid}}"""
    kws = _listar_direto(m, "/sp/keywords/list", ads.CT["keyword"], "keywords", ids)
    tgs = _listar_direto(m, "/sp/targets/list", ads.CT["targeting"], "targetingClauses", ids)
    grp = _listar_direto(m, "/sp/adGroups/list", ads.CT["adGroup"], "adGroups", ids)
    return {"keywords": {str(k["keywordId"]): {"bid": k.get("bid"), "state": k["state"], "grupo": str(k["adGroupId"])} for k in kws},
            "targets": {str(t["targetId"]): {"bid": t.get("bid"), "state": t["state"], "grupo": str(t["adGroupId"])} for t in tgs},
            "grupos": {str(g["adGroupId"]): g.get("defaultBid") for g in grp}}


def negativas_existentes(m, ids):
    r = _listar_direto(m, "/sp/negativeKeywords/list", ads.CT["negativeKeyword"], "negativeKeywords", ids)
    return {(str(n["campaignId"]), regras.norm(n["keywordText"])) for n in r}


def seller_id(m):
    return (ads_api.perfis(m["conta"])[0].get("accountInfo") or {}).get("id")


def preco_vigente(m, sid, sku, hoje=None):
    """Preço que o cliente paga HOJE (promoção em vigor, se houver; senão o preço cheio)."""
    hoje = (hoje or date.today()).isoformat()
    st, b = api.get(m["conta"], f"/listings/2021-08-01/items/{sid}/{quote(sku, safe='')}", marketplaceIds=api.MARKETPLACE_BR, includedData="attributes")
    if st != 200:
        return None
    po = (b.get("attributes") or {}).get("purchasable_offer") or []
    vigente = None
    for p in po:
        for d in p.get("discounted_price") or []:
            for sc in d.get("schedule") or []:
                if (sc.get("start_at") or "")[:10] <= hoje <= (sc.get("end_at") or "9999")[:10]:
                    vigente = sc.get("value_with_tax")
        if vigente is None:
            for o in p.get("our_price") or []:
                vigente = (o.get("schedule") or [{}])[0].get("value_with_tax")
    return float(vigente) if vigente else None
