"""Leitura geral do Ads (SOMENTE LEITURA) acionada pelo Telegram: pede os relatórios à Amazon, espera ficarem prontos, interpreta e
imprime um RESUMO CURTO. O relatório completo vai por e-mail só para o Zicri (lista do mandato do Agente Ads).
  python -m agentes.consultas.ads_telegram amazon01 [--dias 7]
Nada é gravado nas campanhas: usa o modo 'leitura' do Agente Ads (as ações viram só sugestões no relatório)."""
import io
import os
import sys
import time
from contextlib import redirect_stdout
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

ESPERA_S = 180
LIMITE_S = 45 * 60


def resumo(texto, top=5):
    """Cabeçalho (2 linhas) + os termos que mais gastaram sem vender."""
    linhas = texto.splitlines()
    cab = [l for l in linhas[:3] if l.strip()]
    i = next((k for k, l in enumerate(linhas) if l.startswith("TERMOS QUE MAIS GASTARAM")), None)
    termos = linhas[i + 1:i + 1 + top] if i is not None else []
    out = ["📊 " + cab[0].replace(" - SOMENTE LEITURA, nada foi gravado", "")] + cab[1:2]
    if termos:
        out += ["", "Maiores gastos sem venda (candidatos a negativar):"] + termos
    out += ["", "Detalhe completo no seu e-mail. Nada foi alterado nas campanhas."]
    return "\n".join(out)


def main(argv):
    from agentes.ads import agente_ads, regras
    conta = next((a for a in argv if a.startswith("amazon")), "amazon01")
    dias = int(argv[argv.index("--dias") + 1]) if "--dias" in argv else None
    agente_ads.solicitar("leitura", [conta], dias)
    inicio, codigo = time.time(), 2
    while codigo == 2 and time.time() - inicio < LIMITE_S:
        time.sleep(ESPERA_S)
        buf = io.StringIO()
        with redirect_stdout(buf):
            codigo = agente_ads.interpretar("leitura", [conta], confirmar=False, enviar=True)
    if codigo != 0:
        print(f"Leitura do Ads {conta}: {'a Amazon ainda não liberou os relatórios (tento de novo se você pedir)' if codigo == 2 else 'os relatórios falharam; peça de novo'}.")
        return 1
    arq = os.path.join(regras.DADOS, f"leitura_{conta}_{date.today():%Y-%m-%d}.txt")
    with open(arq, encoding="utf-8") as f:
        print(resumo(f.read()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
