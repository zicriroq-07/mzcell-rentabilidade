"""Consultas SOMENTE LEITURA de faturamento por marketplace, para o Telegram do Zicri.
  python -m agentes.consultas.faturamento 7d      faturamento dos 7 últimos dias FECHADOS (de 7 dias atrás até ontem)
  python -m agentes.consultas.faturamento hoje    vendas de hoje até agora
Definição: faturamento = soma do valor dos itens dos pedidos PAGOS criados no período (bruto, sem tirar tarifa, frete
nem devolução). Mercado Livre: total_amount dos pedidos (dia no fuso -04:00, o mesmo do app). Amazon: totalSales do orderMetrics
(FBA + DBA, dia de Brasília). Shopee: total_amount dos pedidos pagos e não cancelados. Magalu: sem integração de vendas.
Cada fonte que falhar aparece como 'indisponível: motivo' e as demais continuam. Nada é gravado em plataforma alguma."""
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.append(os.environ.get("MZ_TOKENS_DIR") or os.path.join(os.path.expanduser("~"), "mz_tokens"))   # cofre de tokens

BRT = timezone(timedelta(hours=-3))
ML_FUSO = timezone(timedelta(hours=-4))        # decisão do projeto (parser_rentabilidade): dia do ML em -04:00
STATUS_PAGOS = ("paid", "partially_paid", "partially_refunded")
CONTAS_ML = ("meli01", "meli02", "meli03")
CONTAS_AMAZON = ("amazon01", "amazon02")
NOMES = {"meli01": "Meli 1", "meli02": "Meli 2", "meli03": "Meli 3", "amazon01": "Amazon 1", "amazon02": "Amazon 2"}


def brl(v):
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def janela(modo, agora=None):
    """Devolve (inicio, fim, descrição). '7d' = 7 dias fechados até ontem (dia de Brasília); 'hoje' = 00:00 até agora."""
    agora = agora or datetime.now(BRT)
    zero = agora.replace(hour=0, minute=0, second=0, microsecond=0)
    if modo == "hoje":
        return zero, agora, f"hoje {zero:%d/%m} até {agora:%H:%M}"
    ini = zero - timedelta(days=7)
    return ini, zero, f"{ini:%d/%m} a {(zero - timedelta(days=1)):%d/%m} (7 dias fechados)"


# ---------------------------------------------------------------- Mercado Livre
def _token_ml(conta, puxar=False):
    from mz_tokens import pegar, pegar_ou_puxar
    return (pegar_ou_puxar if puxar else pegar)(conta)


def soma_pedidos_ml(pedidos):
    """Só pedidos PAGOS (aguardando pagamento, cancelado e inválido ficam de fora): (valor, quantidade de pedidos, unidades)."""
    v = n = u = 0
    for o in pedidos:
        if o.get("status") not in STATUS_PAGOS:
            continue
        v += float(o.get("total_amount") or 0)
        n += 1
        u += sum(int(i.get("quantity") or 0) for i in (o.get("order_items") or []))
    return v, n, u


def meli(conta, ini, fim, http=None):
    import ml_api
    http = http or httpx.Client(timeout=40, verify=False)
    sid = ml_api.get_seller_id(conta)
    token, pedidos, off = _token_ml(conta), [], 0
    if not token:
        token = _token_ml(conta, puxar=True)
    de = ini.astimezone(ML_FUSO).strftime("%Y-%m-%dT%H:%M:%S.000-04:00")
    ate = fim.astimezone(ML_FUSO).strftime("%Y-%m-%dT%H:%M:%S.000-04:00")
    puxou = False
    while True:
        r = http.get("https://api.mercadolibre.com/orders/search",
                     params={"seller": sid, "order.date_created.from": de, "order.date_created.to": ate, "limit": 50, "offset": off,
                             "sort": "date_asc"}, headers={"Authorization": f"Bearer {token}"})
        if r.status_code == 401 and not puxou:                     # este PC não renova Meli: busca o token novo no servidor
            token, puxou = _token_ml(conta, puxar=True), True
            continue
        if r.status_code == 429:
            time.sleep(3)
            continue
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        d = r.json()
        res = d.get("results") or []
        pedidos += res
        off += len(res)
        if not res or off >= d["paging"]["total"]:
            return soma_pedidos_ml(pedidos)


# ---------------------------------------------------------------- Amazon
def amazon(conta, ini, fim):
    from marketplaces.amazon import api
    c = api.conta_cfg(conta)
    fmt = "%Y-%m-%dT%H:%M:%S-03:00"
    fim = min(fim, datetime.now(BRT) - timedelta(minutes=2))
    st, corpo = api.get(conta, "/sales/v1/orderMetrics", marketplaceIds=c.get("marketplace_id") or api.MARKETPLACE_BR,
                        interval=f"{ini.strftime(fmt)}--{fim.strftime(fmt)}", granularity="Total",
                        granularityTimeZone="America/Sao_Paulo", buyerType="All")
    if st != 200:
        raise RuntimeError(f"HTTP {st}")
    buckets = corpo if isinstance(corpo, list) else corpo.get("payload", corpo.get("data", []))
    return soma_buckets_amazon(buckets)


def soma_buckets_amazon(buckets):
    v = n = u = 0
    for b in buckets:
        v += float((b.get("totalSales") or {}).get("amount") or 0)
        n += int(b.get("orderCount") or 0)
        u += int(b.get("unitCount") or 0)
    return v, n, u


# ---------------------------------------------------------------- Shopee
def shopee(ini, fim):
    from marketplaces.shopee import somente_leitura as sl
    sns, cur = [], ""
    while True:
        r = sl.consultar("/api/v2/order/get_order_list", {"time_range_field": "create_time", "time_from": int(ini.timestamp()),
                                                         "time_to": int(fim.timestamp()), "page_size": 100, "cursor": cur}).get("response", {})
        sns += [o["order_sn"] for o in r.get("order_list", [])]
        if not r.get("more"):
            break
        cur = r.get("next_cursor", "")
    v = n = u = 0
    sns = list(dict.fromkeys(sns))
    for i in range(0, len(sns), 50):
        r = sl.consultar("/api/v2/order/get_order_detail", {"order_sn_list": ",".join(sns[i:i + 50]),
                                                           "response_optional_fields": "item_list"}).get("response", {})
        for o in r.get("order_list", []):
            if o.get("order_status") in ("CANCELLED", "IN_CANCEL", "UNPAID"):
                continue
            v += float(o.get("total_amount") or 0)
            n += 1
            u += sum(int(x.get("model_quantity_purchased") or 0) for x in o.get("item_list", []))
    return v, n, u


# ---------------------------------------------------------------- relatório
def seta(atual, base):
    """▲ subiu, ▼ desceu, ▬ estável (menos de 1%), com a variação em %. Sem base para comparar, não mostra nada."""
    if base is None:
        return ""
    if base <= 0:
        return " ▲ novo" if atual > 0 else ""
    pct = (atual - base) / base * 100
    if abs(pct) < 1:
        return " ▬ estável"
    return f" {'▲' if pct > 0 else '▼'} {pct:+.1f}%".replace(".", ",")


def valor_base(modo, fn, ini, fim):
    """Base de comparação: '7d' = os 7 dias anteriores; 'hoje' = média dos 7 dias anteriores NO MESMO HORÁRIO (00:00 até a hora atual)."""
    dia = timedelta(days=1)
    if modo == "7d":
        return fn(ini - 7 * dia, ini)[0]
    return sum(fn(ini - k * dia, fim - k * dia)[0] for k in range(1, 8)) / 7


def coletar(modo, agora=None):
    from concurrent.futures import ThreadPoolExecutor
    ini, fim, desc = janela(modo, agora)
    fontes = [(c, "Mercado Livre", lambda i, f, c=c: meli(c, i, f)) for c in CONTAS_ML]
    fontes += [(c, "Amazon", lambda i, f, c=c: amazon(c, i, f)) for c in CONTAS_AMAZON]
    fontes += [("shopee", "Shopee", lambda i, f: shopee(i, f))]

    def uma(fonte):
        chave, grupo, fn = fonte
        try:
            atual = fn(ini, fim)
        except Exception as e:   # noqa: BLE001 — uma fonte fora do ar não derruba as outras
            return (chave, grupo, None, f"{type(e).__name__}: {str(e)[:80]}", None)
        try:
            base = valor_base(modo, fn, ini, fim)
        except Exception:   # noqa: BLE001 — sem base: mostra o valor, só não mostra a seta
            base = None
        return (chave, grupo, atual, None, base)

    with ThreadPoolExecutor(max_workers=5) as ex:           # cada conta/marketplace tem o seu limite de chamadas
        return desc, list(ex.map(uma, fontes))


def formatar(modo, desc, resultados):
    titulo = "💰 Faturamento" if modo == "7d" else "🛒 Vendas até agora"
    L = [f"{titulo} — {desc}", "bruto, pedidos pagos (sem tirar tarifa, frete e devolução)", ""]
    total = total_base = 0.0
    total_tem_base = True
    for grupo in ("Mercado Livre", "Amazon", "Shopee"):
        itens = [r for r in resultados if r[1] == grupo]
        ok = [r for r in itens if r[2]]
        sub = sum(r[2][0] for r in ok)
        total += sub
        ped = sum(r[2][1] for r in ok)
        com_base = bool(ok) and all(r[4] is not None for r in ok)
        if ok:
            total_base += sum(r[4] for r in ok if r[4] is not None)
            total_tem_base = total_tem_base and com_base
        sb = seta(sub, sum(r[4] for r in ok)) if com_base else ""
        L.append(f"{grupo}: {brl(sub)} ({ped} pedidos){sb}" if ok else f"{grupo}: indisponível")
        if grupo != "Shopee":
            for chave, _, val, erro, base in itens:
                L.append(f"   {NOMES.get(chave, chave)}: " + (f"{brl(val[0])} ({val[1]} ped.){seta(val[0], base)}" if val else f"indisponível ({erro})"))
        elif itens and itens[0][3]:
            L.append(f"   indisponível ({itens[0][3]})")
    L += ["Magalu: sem integração de vendas (não incluído)", "",
          f"TOTAL (sem Magalu): {brl(total)}{seta(total, total_base) if total_tem_base else ''}"]
    L.append("▲▼ = contra os 7 dias anteriores" if modo == "7d" else "▲▼ = contra a média dos últimos 7 dias, no mesmo horário")
    falhas = [r for r in resultados if r[3]]
    if falhas:
        L.append(f"⚠️ {len(falhas)} fonte(s) indisponível(is): o total está incompleto.")
    return "\n".join(L)


def main(argv):
    modo = argv[0] if argv and argv[0] in ("7d", "hoje") else "hoje"
    desc, res = coletar(modo)
    print(formatar(modo, desc, res))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
