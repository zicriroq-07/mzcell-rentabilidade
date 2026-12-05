"""Reposição FBA para o Telegram (SOMENTE LEITURA): SKU FBA e quantidade sugerida.
  python -m agentes.consultas.reposicao_fba [amazon01] [--meta 30]
Regra (a do módulo marketplaces.amazon.reposicao): velocidade por ASIN = vendas dos últimos 30 dias ponderadas com os últimos 7
(7d x 60% + 30d x 40%, FBA + DBA, dias fechados de Brasília); sugestão = meta em dias x velocidade - (disponível + a caminho),
arredondada para cima. Só lista quem precisa repor, do mais urgente ao menos."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

META_PADRAO = 30
NOME = {"amazon01": "Amazon 1", "amazon02": "Amazon 2"}


def _sku_principal(item):
    """Um ASIN pode ter vários SKUs FBA (a venda é do ASIN). Mostra o principal (o que termina em -FBA, senão o primeiro) e avisa os irmãos."""
    skus = item.get("skus") or [s for s in str(item.get("sku", "")).split(" + ") if s]
    if len(skus) <= 1:
        return skus[0] if skus else item.get("sku", "")
    princ = next((s for s in skus if s.upper().endswith("-FBA")), skus[0])
    return f"{princ} (mesmo ASIN: {', '.join(s for s in skus if s != princ)})"


def formatar(r, limite=60):
    itens = [i for i in r["itens"] if i["sugestao"] > 0]
    L = [f"📦 Reposição FBA — {NOME.get(r['conta'], r['conta'])} — meta {r['meta_dias']:g} dias",
         "venda = 7d×60% + 30d×40% (FBA+DBA) | já conta o que está a caminho", ""]
    if not itens:
        return "\n".join(L + ["Nada a repor: todos os ASINs com cobertura acima da meta."])
    for i in itens[:limite]:
        L.append(f"{_sku_principal(i)} → {i['sugestao']} un")
    if len(itens) > limite:
        L.append(f"... e mais {len(itens) - limite} SKUs")
    L += ["", f"{len(itens)} SKUs a repor, {sum(i['sugestao'] for i in itens)} unidades no total"]
    sem = [i for i in r["itens"] if i["situacao"] == "RUPTURA"]
    if sem:
        L.append(f"⚠️ em ruptura agora: {len(sem)}")
    return "\n".join(L)


def main(argv):
    from marketplaces.amazon import api, reposicao
    conta = next((a for a in argv if a.startswith("amazon")), "amazon01")
    meta = float(argv[argv.index("--meta") + 1]) if "--meta" in argv else META_PADRAO
    try:
        r = reposicao.apurar(conta, meta, com_amazon=False, progresso=lambda m: print(m, file=sys.stderr, flush=True))
    except api.ErroAmazon as e:
        print(f"Não consegui apurar a reposição de {conta}: {e}")
        return 1
    print(formatar(r))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
