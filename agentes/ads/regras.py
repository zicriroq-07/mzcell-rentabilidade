"""Agente Ads (Amazon): regras PURAS, sem rede. A cerca (checar_*) decide o que o agente pode fazer sozinho.
Autorizado pelo dono da conta (02/12/2026): negativar termos que não convertem e otimizar campanhas atuais.
NUNCA sozinho: subir lance/orçamento, ligar campanha pausada, criar campanha, mexer em preço/promoção/cupom."""
import json
import os
import re
from datetime import date

PASTA = os.path.dirname(os.path.abspath(__file__))
DADOS = os.path.join(PASTA, "dados")
MANDATO = os.path.join(PASTA, "mandato.json")
PARAR = os.path.join(PASTA, "PARAR")
TIPOS_PERMITIDOS = ("negativar", "baixar_lance", "pausar_alvo")


class ErroCerca(Exception):
    """Ação fora do mandato. A mensagem diz o motivo em português."""


def carregar_mandato(caminho=MANDATO):
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


def norm(txt):
    """Normaliza termo de busca: minúsculas, vírgula/ponto/hífen viram espaço (a Amazon recusa vírgula em negativa)."""
    return re.sub(r"\s+", " ", re.sub(r"[,.\-]", " ", (txt or "").lower())).strip()


# ---------------------------------------------------------------- margem e teto de ACoS (modelo calibrado no DRE real)
def margem(preco, cmv, frete, mod):
    """Devolve (margem em R$, margem % sobre o Principal). Preço = o que o cliente paga (inclui imposto retido pela Amazon)."""
    rec = mod["principal_pct"] * preco
    ab = rec * (1 - mod["imposto_pct"]) - mod["tarifas_pct"] * preco - cmv - frete
    return ab, (ab / rec * 100 if rec else 0.0)


def acos_max_pct(preco, cmv, frete, mod, margem_min):
    """ACoS máximo (% do preço) que ainda deixa `margem_min`% de margem. 0 = não há folga para Ads."""
    ab, _ = margem(preco, cmv, frete, mod)
    folga = ab - margem_min / 100 * mod["principal_pct"] * preco
    return max(0.0, folga / preco * 100) if preco else 0.0


# ---------------------------------------------------------------- decisões sobre termos, alvos e lances
def termo_tamanho_errado(termo, tam, proibidos):
    """True se o termo cita um tamanho que NÃO é o do SKU. proibidos = {"2,10": ["1 80", ...], "1,80": [...]}"""
    t = " " + norm(termo) + " "
    return any(" " + norm(p) + " " in t or norm(p) in t.replace(" ", "") for p in proibidos.get(tam, []) if len(norm(p)) >= 3)


def avaliar_termo(t, regra, tam, proibidos, protegidos, vendeu_30d=False):
    """t = {termo, cliques, gasto, pedidos, vendas} medido em 30 DIAS. Devolve 'negativar' | 'manter'.
    Só negativa quem NÃO vendeu em 30 dias (nem nesta campanha, nem em outra da conta: vendeu_30d). Termo que só gastou
    nos últimos dias, sem nenhuma venda em 30 dias, é negativado normalmente."""
    if norm(t["termo"]) in {norm(p) for p in protegidos} or t["pedidos"] > 0 or vendeu_30d:
        return "manter"
    if t["cliques"] >= regra["min_cliques"] and t["gasto"] >= regra["min_gasto"]:
        return "negativar"
    if termo_tamanho_errado(t["termo"], tam, proibidos) and t["cliques"] >= 3 and t["gasto"] >= 2:
        return "negativar"
    return "manter"


def avaliar_alvo(a, acos_teto_pct, r_pausa, r_baixa):
    """a = {cliques, gasto, pedidos, vendas}. 'pausar' | 'baixar' | 'manter'."""
    if a["pedidos"] == 0 and a["gasto"] >= r_pausa["min_gasto"] and a["cliques"] >= r_pausa["min_cliques"]:
        return "pausar"
    acos = (a["gasto"] / a["vendas"] * 100) if a["vendas"] else None
    if a["cliques"] >= r_baixa["min_cliques"] and a["gasto"] > 0:
        if acos is None or acos > max(acos_teto_pct, 0.1) * r_baixa["acima_do_teto_x"]:
            return "baixar"
    return "manter"


def lance_novo(atual, r_baixa, forte=False):
    """Novo lance (sempre MENOR que o atual e nunca abaixo do mínimo) ou None se não der para baixar.
    Redução SUAVE por padrão ('reduzindo um pouco o lance'); forte só quando o ACoS está muito acima do teto."""
    if atual is None:
        return None
    pct = r_baixa.get("reducao_forte_pct", r_baixa["reducao_pct"]) if forte else r_baixa["reducao_pct"]
    novo = max(float(r_baixa["lance_minimo"]), round(float(atual) * (1 - pct / 100), 2))
    return novo if novo < float(atual) else None


# ---------------------------------------------------------------- cerca
def cobertura_do_vitrine(conta, caminho=None):
    """O que o Vitrine já cobre (SKUs, ASINs e prefixo das campanhas), lido do mandato LOCAL dele. O Agente Ads nunca mexe nisso.
    Outra conta ou arquivo ausente: cobertura vazia (só o prefixo das campanhas dele continua protegido)."""
    vazio = {"skus": set(), "asins": set(), "prefixo": "VITRINE |"}
    caminho = caminho or os.path.join(os.path.dirname(PASTA), "vitrine", "mandato.json")
    try:
        with open(caminho, encoding="utf-8") as f:
            v = json.load(f)
    except (OSError, ValueError):
        return vazio
    if v.get("conta") != conta:
        return vazio
    skus, asins = set(), set()
    for p in v.get("produtos", []):
        if p.get("asin"):
            asins.add(p["asin"])
        skus.update(p.get("skus", []))
    return {"skus": skus, "asins": asins, "prefixo": (v.get("ads") or {}).get("prefixo", "VITRINE |")}


def em_lancamento(criado_iso, hoje, dias):
    """Produto em ranqueamento: anúncio criado há até `dias` dias. Nessa fase o agente não corta por gasto/ACoS."""
    if not criado_iso:
        return False
    try:
        criado = date.fromisoformat(criado_iso[:10])
    except ValueError:
        return False
    return (hoje - criado).days <= dias


def campanha_em_lancamento(skus_ativos, fases, hoje, dias):
    """Campanha em lançamento = TODOS os SKUs ativos dela são novos. Mistura de novo com maduro conta como madura."""
    return bool(skus_ativos) and all(em_lancamento(fases.get(s), hoje, dias) for s in skus_ativos)


def campanhas_cobertas(skus_por_camp, cob):
    """{cid: {'skus': set, 'asins': set}} -> ids das campanhas que anunciam algum SKU/ASIN do Vitrine."""
    return {cid for cid, d in skus_por_camp.items() if (d["skus"] & cob["skus"]) or (d["asins"] & cob["asins"])}


def campanha_do_mandato(m, nome, cid=None):
    c = m["campanhas"]
    if cid is not None and str(cid) in {str(x) for x in c.get("excluir_ids", [])}:
        return False
    return str(cid) in {str(x) for x in c.get("ids_extra", [])} or any(nome.startswith(p) for p in c["prefixos"])


def checar_geral(m, hoje=None, parar=PARAR):
    if os.path.exists(parar):
        raise ErroCerca("arquivo PARAR presente: o dono mandou o agente parar")
    hoje = hoje or date.today()
    j = m["janela"]
    if not (date.fromisoformat(j["inicio"]) <= hoje <= date.fromisoformat(j["fim"])):
        raise ErroCerca(f"fora da janela do mandato ({j['inicio']} a {j['fim']})")


def checar_acao(m, acao):
    """acao = {tipo, campanha, campanha_id, ...}. Levanta ErroCerca se o agente não pode fazer isso sozinho."""
    if acao.get("tipo") not in TIPOS_PERMITIDOS:
        raise ErroCerca(f"tipo '{acao.get('tipo')}' não é permitido ao agente (só {', '.join(TIPOS_PERMITIDOS)})")
    if str(acao.get("campanha", "")).startswith("VITRINE |"):
        raise ErroCerca("campanha do Vitrine: pertence ao mandato dele, o Agente Ads nunca age nela")
    if not campanha_do_mandato(m, acao.get("campanha", ""), acao.get("campanha_id")):
        raise ErroCerca(f"campanha '{acao.get('campanha')}' está fora do mandato")
    if acao["tipo"] == "baixar_lance":
        a, n = acao.get("lance_atual"), acao.get("lance_novo")
        if a is None or n is None or float(n) >= float(a):
            raise ErroCerca("o agente só pode BAIXAR lance (novo >= atual)")
    if acao["tipo"] == "negativar" and not str(acao.get("termo", "")).strip():
        raise ErroCerca("termo vazio")
    if acao["tipo"] == "negativar" and "," in acao.get("termo", ""):
        raise ErroCerca("a Amazon recusa vírgula em negativa: normalize o termo")
    return True
