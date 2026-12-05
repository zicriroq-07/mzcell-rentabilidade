"""
agentes/vitrine/vitrine.py — Linha de comando do agente Vitrine (Amazon 2)
MZ App

  python -m agentes.vitrine.vitrine coletar [--sem-ads] [--sem-trafego]   fotografia do dia (somente leitura)
  python -m agentes.vitrine.vitrine acao <arquivo.json> [--confirmar]     executa UMA ação pela cerca (sem --confirmar: simula)
  python -m agentes.vitrine.vitrine vigia                                 freio automático (PARAR, teto de gasto, fim do mandato)
  python -m agentes.vitrine.vitrine pausar "<motivo>"                     pausa todas as campanhas do Vitrine
  python -m agentes.vitrine.vitrine margem                                piso, preço atual e MC por TACoS
  python -m agentes.vitrine.vitrine pedir-envio <ASIN> <qtd> "<motivo>"   pede envio ao FBA por e-mail (não envia nada à Amazon)
  python -m agentes.vitrine.vitrine contexto                              resumo COMPACTO do estado (leia isto em vez dos arquivos grandes)
  python -m agentes.vitrine.vitrine coletar-leve                          atualiza anúncios, estoque, Buy Box e vendas (sem Ads/tráfego), sem IA
  python -m agentes.vitrine.vitrine porteiro <hora>                       0 = há motivo para chamar a IA; 1 = rodada sem IA
  python -m agentes.vitrine.vitrine pendente "<texto>" [--hora 16] [--dia aaaa-mm-dd] | pendente-feito <id> | pendente-lista
  python -m agentes.vitrine.vitrine reposicao [--enviar]                  previsão de reposição do Full (e-mail ao Zicri só se precisar repor)
  python -m agentes.vitrine.vitrine relatorio [--enviar]                  resumo do dia (e-mail aos destinatários do mandato)
  python -m agentes.vitrine.vitrine baixar-imagens <ASIN>                 imagens atuais do catálogo → dados/midia/<ASIN>/origem
  python -m agentes.vitrine.vitrine imagem <ASIN> <nome> <prompt.txt> [--capa] [--ref origem/x.jpg]...   gera 1 imagem com o Codex (dados/midia/<ASIN>/<nome>.png)
  python -m agentes.vitrine.vitrine capa-da-foto <ASIN> <nome> <foto> [--apagar x0,y0,x1,y1]...   capa a partir da FOTO REAL (capa_real_<nome>.png)
  python -m agentes.vitrine.vitrine aprovar-capa-amb <ASIN> <amb_x.png> --aprovado "Zicri, e-mail de dd/mm"   capa ambientada do Codex vira capa_amb_x.png (só após aprovação do Zicri)
  python -m agentes.vitrine.vitrine publicar-imagem <ASIN> <arquivo>      publica em URL pública (ramo midia-amazon) e devolve a URL
  python -m agentes.vitrine.vitrine concluir <rodada> "<resumo>"          marca a rodada como terminada (senão ela é retomada)
"""

import json
import math
import os
import smtplib
import sys
from datetime import date, datetime
from email.mime.text import MIMEText

from agentes.vitrine import cerca, escrita
from agentes.vitrine.escrita import BRT, PARAR, carregar_mandato, hoje, ler_estado, registrar

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _brl(v) -> str:
    return "—" if v is None else f"R$ {float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(v) -> str:
    return "—" if v is None else f"{float(v):.2f}%".replace(".", ",")


def enviar_email(dest: list, assunto: str, texto: str) -> bool:
    try:
        with open(os.path.join(BASE, "email_config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        msg = MIMEText(texto, "plain", "utf-8")
        msg["From"], msg["To"], msg["Subject"] = cfg["email_remetente"], ", ".join(dest), assunto
        with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=30) as s:
            s.starttls()
            s.login(cfg["email_remetente"], cfg["senha_app"])
            s.send_message(msg)
        return True
    except Exception as e:
        print(f"e-mail FALHOU: {type(e).__name__}")
        return False


def cmd_margem():
    m = carregar_mandato()
    foto = (ler_estado().get("foto") or {}).get("produtos", {})
    for p in m["produtos"]:
        atual = (foto.get(p["asin"], {}).get("margem_preco_atual") or {}).get("preco")
        print(f"\n{p['nome']} ({p['asin']}) | piso {_brl(p['preco_piso'])} | teto {_brl(p['preco_teto'])} | preço atual {_brl(atual)}")
        for t in (0, 0.05, 0.10, 0.15, 0.20):
            z = cerca.piso_zero_a_zero(p, t)
            alvo = cerca.piso_zero_a_zero({**p, "cmv": p["cmv"]}, t + float(m.get("margem_alvo", 0.20)))
            linha = f"  TACoS {t:>4.0%}: zero a zero {_brl(z)} | MC {m.get('margem_alvo', 0.20):.0%} {_brl(alvo)}"
            if atual:
                linha += f" | MC no preço atual {_brl(cerca.margem(p, atual, t)['mc'])}"
            print(linha)


def cmd_vigia() -> int:
    """Sem IA: só regras. Pausa tudo se houver PARAR, se o gasto bater no limite ou se o mandato acabou."""
    m = carregar_mandato()
    motivo = None
    if os.path.exists(PARAR):
        motivo = "arquivo PARAR presente"
    elif hoje() > date.fromisoformat(m["fim"]):
        motivo = f"mandato encerrado em {m['fim']}"
    else:
        try:
            cerca.checar_gasto(m, float(ler_estado().get("gasto_acumulado", 0)))
        except cerca.Recusa as e:
            motivo = str(e)
    if not motivo:
        print("vigia: tudo dentro do mandato")
        return 0
    try:
        r = escrita.pausar_tudo(motivo)
    except Exception as e:
        registrar({"tipo": "vigia", "motivo": motivo, "erro": f"{type(e).__name__}: {str(e)[:300]}"})
        print(f"vigia: QUERIA PAUSAR ({motivo}) e falhou: {type(e).__name__}")
        return 2
    if r["pausadas"]:
        enviar_email(m["destinatarios"], "Vitrine: campanhas pausadas pelo vigia", f"Motivo: {motivo}\nCampanhas: {r['pausadas']}")
    print(f"vigia: {motivo} | pausadas: {r['pausadas']}")
    return 1


def cmd_pedir_envio(asin: str, qtd: int, motivo: str) -> int:
    m = carregar_mandato()
    p = cerca.produto_do_asin(m, asin)
    texto = (f"Pedido de envio ao FBA (Full da Amazon 2), gerado pelo agente Vitrine.\n\n"
             f"Produto: {p['nome']}\nASIN: {asin}\nSKU FBA: {p.get('sku_fba')}\nQuantidade sugerida: {qtd} unidades\n\n"
             f"Motivo: {motivo}\n\nO Vitrine não cria o envio: quem confere e envia é a equipe. Responder a este e-mail "
             f"com o número do envio quando sair.")
    ok = enviar_email(m["responsaveis_envio"] + m["destinatarios"], f"Vitrine: enviar {qtd} un de {p['nome']} ao FBA", texto)
    registrar({"tipo": "pedir_envio", "alvo": asin, "qtd": qtd, "motivo": motivo, "esperado": "estoque FBA reposto",
               "resultado": {"email": ok}, "confirmado": True})
    print("pedido enviado" if ok else "pedido NÃO enviado")
    return 0 if ok else 2


# ─── Reposição do Full (pedido do Zicri, 29/11/2026) ─────────────────────────────────────────────────────────
PRAZO_REPOR_DIAS = 10     # coleta + trânsito + recebimento de um envio ao FBA
META_COBERTURA_DIAS = 20  # dias de venda que o estoque deve cobrir depois que o envio chegar (padrão do Full)
FOLGA_DIAS = 7            # avisa quando a cobertura cai abaixo de prazo + folga


def previsao_reposicao(r: dict, prazo: int = PRAZO_REPOR_DIAS, meta: int = META_COBERTURA_DIAS, folga: int = FOLGA_DIAS) -> dict:
    """Sem IA e sem rede: lê a foto do produto e diz se é hora de repor o FBA.
    Velocidade = a MAIOR entre (a) padrão 7d 60% + 30d 40%, (b) últimos 7 dias, (c) média desde o início do Ads; com anúncio em
    arrancada o padrão subestima, e faltar estoque custa mais caro do que sobrar. Estoque = disponível + em trânsito."""
    est = r.get("estoque_fba") or {}
    total = est.get("estoque_valido")
    if total is None:
        total = (est.get("disponivel") or 0) + (est.get("em_transito") or 0)
    total = int(total or 0)
    v, a = r.get("vendas") or {}, r.get("ads_desde_inicio") or {}
    dias_ads = len(a.get("por_dia") or {})
    cand = {"padrão (7d 60% + 30d 40%)": float(v.get("velocidade") or 0),
            "últimos 7 dias": float(v.get("vendido_7d") or 0) / 7,
            "média desde o início do Ads": (float(a.get("un_ads") or 0) / dias_ads) if dias_ads else 0.0}
    base = max(cand, key=cand.get)
    vel = cand[base]
    out = {"estoque": total, "em_transito": int(est.get("em_transito") or 0), "velocidade": round(vel, 2), "base": base,
           "prazo": prazo, "meta": meta, "cobertura_dias": None, "precisa": False, "urgente": False, "qtd": 0}
    if vel <= 0:
        return out
    cob = total / vel
    out["cobertura_dias"] = round(cob, 1)
    out["precisa"] = cob <= prazo + folga
    out["urgente"] = cob <= prazo
    out["qtd"] = max(0, math.ceil(vel * (prazo + meta) - total)) if out["precisa"] else 0
    return out


def _texto_reposicao(m: dict, foto: dict) -> tuple:
    cfg = m.get("reposicao") or {}
    linhas, algum = [], False
    for p in m["produtos"]:
        r = (foto.get("produtos") or {}).get(p["asin"])
        if not r:
            linhas.append(f"{p['nome']}: sem dados na última coleta.")
            continue
        x = previsao_reposicao(r, int(cfg.get("prazo_dias", PRAZO_REPOR_DIAS)), int(cfg.get("meta_dias", META_COBERTURA_DIAS)),
                               int(cfg.get("folga_dias", FOLGA_DIAS)))
        algum = algum or x["precisa"]
        cob = "sem venda recente" if x["cobertura_dias"] is None else f"{x['cobertura_dias']:.0f} dias de cobertura".replace(".", ",")
        sit = ("REPOR JÁ" if x["urgente"] else "REPOR") if x["precisa"] else "ok"
        linhas.append(f"{p['nome']} ({p['asin']}, SKU {p.get('sku_fba')}): {sit}")
        linhas.append(f"  FBA {x['estoque']} un (em trânsito {x['em_transito']}) | venda {x['velocidade']:.2f}/dia".replace(".", ",", 1)
                      + f" [base: {x['base']}] | {cob}")
        if x["precisa"]:
            linhas.append(f"  Enviar ~{x['qtd']} un: cobre {x['prazo']} dias até chegar + {x['meta']} dias depois.")
    return "\n".join(linhas), algum


def cmd_reposicao(enviar: bool) -> int:
    """Imprime a previsão. Com --enviar: e-mail ao Zicri SÓ se algum produto precisar repor (no máximo 1 por dia)."""
    m = carregar_mandato()
    foto = (ler_estado().get("foto") or {})
    texto, precisa = _texto_reposicao(m, foto)
    print(texto)
    if not (enviar and precisa):
        return 0
    marca = os.path.join(os.path.dirname(escrita.DIARIO), "reposicao_aviso.txt")
    try:
        ultimo = open(marca, encoding="utf-8").read().strip()
    except OSError:
        ultimo = ""
    if ultimo == hoje().isoformat():
        print("aviso de reposição já enviado hoje")
        return 0
    corpo = ("Vitrine: reposição do Full (Amazon 2).\n\n" + texto +
             "\n\nO Vitrine não cria o envio: quem confere o estoque no Bling e cria o envio é a equipe. "
             "Cálculo: estoque FBA (disponível + em trânsito) ÷ venda por dia; avisa quando a cobertura fica abaixo de "
             f"{PRAZO_REPOR_DIAS + FOLGA_DIAS} dias ({PRAZO_REPOR_DIAS} de prazo de reposição + {FOLGA_DIAS} de folga).")
    ok = enviar_email(m["destinatarios"], "Vitrine: precisa repor o Full", corpo)
    if ok:
        with open(marca, "w", encoding="utf-8") as f:
            f.write(hoje().isoformat())
    registrar({"tipo": "reposicao", "resultado": {"email": ok}, "motivo": texto[:400]})
    print("aviso enviado" if ok else "aviso NÃO enviado")
    return 0 if ok else 2


# ─── Economia de IA (pedido do Zicri, 29/11/2026): porteiro, pendências e contexto compacto ───────────────────
# Regra: a IA só é chamada quando há o que decidir. Coleta, relatório, reposição e vigia são código puro (zero token).
DADOS = os.path.dirname(escrita.DIARIO)
SNAPSHOT = os.path.join(DADOS, "ultima_rodada_ia.json")
PENDENCIAS = os.path.join(DADOS, "pendencias.json")
SALTO_GASTO = 10.0        # R$ de gasto novo de Ads desde a última rodada com IA que acorda a IA


def _ler_json(caminho, padrao):
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return padrao


def metricas(foto: dict) -> dict:
    """Resumo pequeno da foto, para comparar uma rodada com a outra sem IA."""
    out = {"gasto": float(foto.get("gasto_acumulado") or 0), "erros": sorted(foto.get("erros") or []),
           "campanhas": {}, "produtos": {}}
    for c in foto.get("campanhas") or []:
        out["campanhas"][str(c.get("campaignId"))] = [c.get("estado"), c.get("orcamento")]
    for asin, r in (foto.get("produtos") or {}).items():
        v, e = r.get("vendas") or {}, r.get("estoque_fba") or {}
        an = r.get("anuncios") or {}
        out["produtos"][asin] = {
            "v7": v.get("vendido_7d"), "v30": v.get("vendido_30d"), "fba": e.get("disponivel"), "transito": e.get("em_transito"),
            "problemas": sorted({f"{s}:{x.get('code')}" for s, a in an.items() for x in a.get("problemas") or []}),
            "precos": {s: a.get("preco") for s, a in an.items()},
            "ads_dias": sorted(((r.get("ads_desde_inicio") or {}).get("por_dia") or {}).keys())}
    return out


def decidir_ia(atual: dict, antes: dict, pendencias: list, hora: int, hoje_iso: str, alertas: list) -> list:
    """Lista de motivos para chamar a IA. Vazia = rodada sem IA. Função pura (testada)."""
    if not antes:
        return ["ainda não há rodada anterior com IA para comparar"]
    mot = []
    for asin, p in (atual.get("produtos") or {}).items():
        q = (antes.get("produtos") or {}).get(asin) or {}
        for chave, rotulo in (("v7", "vendas 7d"), ("v30", "vendas 30d"), ("fba", "estoque FBA"), ("transito", "estoque em trânsito"),
                              ("problemas", "problemas do anúncio"), ("precos", "preço"), ("ads_dias", "dia novo de Ads")):
            if p.get(chave) != q.get(chave):
                mot.append(f"{asin}: {rotulo} mudou ({q.get(chave)} → {p.get(chave)})")
    if atual.get("campanhas") != antes.get("campanhas"):
        mot.append("campanha mudou de estado ou orçamento")
    if float(atual.get("gasto") or 0) - float(antes.get("gasto") or 0) >= SALTO_GASTO:
        mot.append(f"gasto de Ads subiu R$ {float(atual.get('gasto') or 0) - float(antes.get('gasto') or 0):.2f}")
    if atual.get("erros") and atual.get("erros") != antes.get("erros"):
        mot.append("erro novo na coleta: " + "; ".join(atual["erros"])[:160])
    for x in pendencias:
        if x.get("feito"):
            continue
        if (not x.get("dia") or x["dia"] <= hoje_iso) and (x.get("hora") is None or int(hora) >= int(x["hora"])):
            mot.append(f"pendência #{x.get('id')}: {x.get('texto', '')[:90]}")
    for a in alertas:
        mot.append("ação recusada/com erro desde a última rodada com IA: " + a)
    return mot


def _alertas_diario(desde: str) -> list:
    out = []
    try:
        with open(escrita.DIARIO, encoding="utf-8") as f:
            for linha in f:
                try:
                    e = json.loads(linha)
                except ValueError:
                    continue
                if str(e.get("quando", "")) > desde and (e.get("recusado") or e.get("erro")):
                    out.append(f"{e.get('tipo')} {e.get('alvo') or ''}: {str(e.get('recusado') or e.get('erro'))[:80]}")
    except OSError:
        pass
    return out


def cmd_porteiro(hora: int) -> int:
    foto = ler_estado().get("foto") or {}
    snap = _ler_json(SNAPSHOT, {})
    pend = _ler_json(PENDENCIAS, [])
    mot = decidir_ia(metricas(foto), snap.get("metricas"), pend, hora, hoje().isoformat(), _alertas_diario(snap.get("quando", "")))
    if mot:
        print("IA necessária: " + " | ".join(mot))
        return 0
    print("sem novidade desde a última rodada com IA: rodada sem IA")
    return 1


def cmd_pendente(argv: list) -> int:
    pend = _ler_json(PENDENCIAS, [])
    cmd = argv[0]
    if cmd == "pendente-lista":
        for x in pend:
            if not x.get("feito"):
                print(f"#{x['id']} [{x.get('dia') or 'hoje'} {x.get('hora') or ''}h] {x['texto']}")
        return 0
    if cmd == "pendente-feito":
        for x in pend:
            if str(x["id"]) == str(argv[1]):
                x["feito"] = True
        with open(PENDENCIAS, "w", encoding="utf-8") as f:
            json.dump(pend, f, ensure_ascii=False, indent=1)
        print("pendência", argv[1], "concluída")
        return 0
    texto = argv[1].strip()
    hora = next((int(argv[i + 1]) for i, a in enumerate(argv) if a == "--hora" and i + 1 < len(argv)), None)
    dia = next((argv[i + 1] for i, a in enumerate(argv) if a == "--dia" and i + 1 < len(argv)), None)
    novo = {"id": max([x["id"] for x in pend] + [0]) + 1, "texto": texto, "hora": hora, "dia": dia, "feito": False,
            "criada": datetime.now(escrita.BRT).isoformat(timespec="minutes")}
    pend.append(novo)
    with open(PENDENCIAS, "w", encoding="utf-8") as f:
        json.dump(pend, f, ensure_ascii=False, indent=1)
    print(f"pendência #{novo['id']} registrada: a IA será chamada na rodada de {dia or 'hoje'} {hora or 'a próxima'}")
    return 0


def cmd_contexto() -> int:
    """Tudo que a IA precisa para decidir, em ~3 mil tokens (em vez de ler diario 38 mil + notas 17 mil + estado 7 mil)."""
    foto = ler_estado().get("foto") or {}
    snap = _ler_json(SNAPSHOT, {})
    rel = montar_relatorio()
    print(rel.split("\nAções de hoje")[0].rstrip())          # sem a seção de ações: o diário compacto vem abaixo
    mot = decidir_ia(metricas(foto), snap.get("metricas"), _ler_json(PENDENCIAS, []), 23, hoje().isoformat(),
                     _alertas_diario(snap.get("quando", "")))
    print("\nO QUE MUDOU desde a última rodada com IA (" + str(snap.get("rodada", "—")) + "):")
    print("\n".join("  - " + x for x in mot) if mot else "  nada")
    print("\nÚLTIMAS AÇÕES (diário):")
    try:
        with open(escrita.DIARIO, encoding="utf-8") as f:
            linhas = [x for x in f if x.strip()][-12:]
        for x in linhas:
            try:
                e = json.loads(x)
            except ValueError:
                continue
            situ = "RECUSADA" if e.get("recusado") else ("ERRO" if e.get("erro") else ("feita" if e.get("confirmado") else "simulada"))
            print(f"  {str(e.get('quando', ''))[5:16]} {e.get('tipo')} {e.get('alvo') or e.get('sku') or ''} [{situ}] {str(e.get('motivo') or '')[:110]}")
    except OSError:
        pass
    print("\nNOTAS (final do arquivo):")
    try:
        with open(os.path.join(DADOS, "notas.md"), encoding="utf-8") as f:
            print("".join(x[:300] + ("\n" if len(x) > 300 else "") if len(x) > 300 else x for x in f.readlines()[-30:]))
    except OSError:
        pass
    return 0


def montar_relatorio() -> str:
    m = carregar_mandato()
    est = ler_estado()
    foto = est.get("foto") or {}
    dia = hoje()
    ini, fim = date.fromisoformat(m["inicio"]), date.fromisoformat(m["fim"])
    faltam = (fim - dia).days
    L = [f"VITRINE — Amazon 2 — {dia:%d/%m/%Y} (dia {(dia - ini).days + 1} de {(fim - ini).days + 1})",
         f"⏳ Faltam {faltam} dia(s) para o fim do mandato ({fim:%d/%m})" if faltam > 0 else "⏳ Último dia do mandato", ""]
    L.append(f"Ads: gasto acumulado {_brl(est.get('gasto_acumulado', 0))} de {_brl(m['ads']['teto_total'])} "
             f"(teto/dia {_brl(m['ads']['teto_dia'])})")
    for c in foto.get("campanhas", []):
        L.append(f"  - {c['nome']}: {c['estado']}, orçamento {_brl(c['orcamento'])}/dia")
    for asin, r in (foto.get("produtos") or {}).items():
        L += ["", f"{r.get('nome')} ({asin})"]
        mg = r.get("margem_preco_atual") or {}
        v, t, a = r.get("vendas") or {}, r.get("trafego_30d") or {}, r.get("ads_desde_inicio") or {}
        L.append(f"  Preço {_brl(mg.get('preco'))} | MC antes do Ads {_brl(mg.get('mc'))} ({_pct(mg.get('mc_pct'))})")
        L.append(f"  Vendas 7d {v.get('vendido_7d')} | 30d {v.get('vendido_30d')} | sessões 30d {t.get('sessoes')} | conversão {_pct(t.get('conversao_pct'))}")
        L.append(f"  Estoque FBA {(r.get('estoque_fba') or {}).get('disponivel')} | em trânsito {(r.get('estoque_fba') or {}).get('em_transito')}")
        if a:
            L.append(f"  Ads desde o início: {a.get('impressoes')} impressões, {a.get('cliques')} cliques, gasto {_brl(a.get('gasto'))}, "
                     f"vendas atribuídas {_brl(a.get('vendas_ads'))}")
        for s, an in (r.get("anuncios") or {}).items():
            if an.get("problemas"):
                L.append(f"  Problemas {s}: " + "; ".join(f"{x['code']} {x['severity']}" for x in an["problemas"]))
    hoje_txt = dia.isoformat()
    try:
        with open(escrita.DIARIO, encoding="utf-8") as f:
            acoes = [json.loads(x) for x in f if x.strip()]
    except OSError:
        acoes = []
    do_dia = [x for x in acoes if str(x.get("quando", "")).startswith(hoje_txt)]
    L += ["", f"Ações de hoje ({len(do_dia)}):"]
    for x in do_dia:
        situ = "RECUSADA: " + x["recusado"] if x.get("recusado") else ("ERRO: " + x["erro"] if x.get("erro") else
                                                                         ("feita" if x.get("confirmado") else "simulada"))
        L.append(f"  - {x.get('tipo')} {x.get('alvo') or ''}: {situ}")
        if x.get("motivo"):
            L.append(f"      por quê: {x['motivo']}")
        if x.get("esperado"):
            L.append(f"      espero: {x['esperado']}")
    try:
        L += ["", "Reposição do Full:", *("  " + x for x in _texto_reposicao(m, foto)[0].split("\n"))]
    except Exception as e:
        L += ["", f"Reposição do Full: não calculei ({type(e).__name__})"]
    if foto.get("erros"):
        L += ["", "Falhas na coleta: " + "; ".join(foto["erros"])]
    L += ["", "Para parar tudo: criar o arquivo agentes\\vitrine\\PARAR (o vigia pausa as campanhas na próxima passada)."]
    return "\n".join(L)


def main(argv: list) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "coletar":
        from agentes.vitrine import coleta
        foto = coleta.coletar(com_ads="--sem-ads" not in argv, com_trafego="--sem-trafego" not in argv)
        print(json.dumps(foto, ensure_ascii=False, indent=1)[:6000])
        return 0
    if cmd == "coletar-leve":
        from agentes.vitrine import coleta
        try:
            f = coleta.coletar_leve()
        except Exception as e:                      # falhou: o porteiro não pode concluir que "não há novidade"
            print(f"coleta leve FALHOU: {type(e).__name__}: {str(e)[:200]}")
            return 2
        print("coleta leve ok" + (" | erros: " + "; ".join(f.get("erros") or []) if f.get("erros") else ""))
        return 0
    if cmd == "porteiro":
        return cmd_porteiro(int(argv[1]) if len(argv) > 1 else 23)
    if cmd == "contexto":
        return cmd_contexto()
    if cmd in ("pendente", "pendente-feito", "pendente-lista"):
        return cmd_pendente(argv)
    if cmd == "acao":
        with open(argv[1], encoding="utf-8-sig") as f:
            acao = json.load(f)
        try:
            r = escrita.executar(acao, confirmar="--confirmar" in argv)
        except cerca.Recusa as e:
            print(f"RECUSADA pela cerca: {e}")
            return 3
        print(json.dumps(r, ensure_ascii=False, indent=1)[:4000])
        return 0
    if cmd == "vigia":
        return cmd_vigia()
    if cmd == "ativo":            # 0 = hoje está dentro da janela do mandato
        m = carregar_mandato()
        dentro = date.fromisoformat(m["inicio"]) <= hoje() <= date.fromisoformat(m["fim"])
        print("dentro da janela" if dentro else f"fora da janela ({m['inicio']} a {m['fim']})")
        return 0 if dentro else 1
    if cmd == "pausar":
        print(escrita.pausar_tudo(argv[1] if len(argv) > 1 else "pausa manual"))
        return 0
    if cmd == "margem":
        cmd_margem()
        return 0
    if cmd == "pedir-envio":
        return cmd_pedir_envio(argv[1], int(argv[2]), argv[3])
    if cmd in ("imagem", "publicar-imagem", "baixar-imagens", "capa-da-foto", "aprovar-capa-amb"):
        from agentes.vitrine import midia
        try:
            if cmd == "baixar-imagens":
                r = midia.baixar_origem(argv[1])
            elif cmd == "aprovar-capa-amb":  # aprovar-capa-amb <ASIN> <amb_x.png> --aprovado "Zicri, e-mail de dd/mm"
                quem = next((argv[i + 1] for i, a in enumerate(argv) if a == "--aprovado" and i + 1 < len(argv)), "")
                r = midia.aprovar_capa_amb(argv[1], argv[2], quem)
            elif cmd == "capa-da-foto":    # capa-da-foto <ASIN> <nome> <foto> [--apagar x0,y0,x1,y1]...
                apagar = [argv[i + 1].split(",") for i, a in enumerate(argv) if a == "--apagar" and i + 1 < len(argv)]
                r = midia.capa_da_foto(argv[1], argv[2], argv[3], apagar)
            elif cmd == "imagem":
                with open(argv[3], encoding="utf-8-sig") as f:
                    prompt = f.read()
                refs = [argv[i + 1] for i, a in enumerate(argv) if a == "--ref" and i + 1 < len(argv)]
                r = midia.gerar(argv[1], argv[2], prompt, capa="--capa" in argv, referencias=refs)
            else:
                r = midia.publicar(argv[1], argv[2])
        except cerca.Recusa as e:
            print(f"RECUSADA pela cerca: {e}")
            return 3
        except Exception as e:
            registrar({"tipo": cmd, "alvo": argv[1], "erro": f"{type(e).__name__}: {str(e)[:300]}"})
            print(f"ERRO: {type(e).__name__}: {str(e)[:500]}")
            return 2
        registrar({"tipo": cmd, "alvo": argv[1], "resultado": r, "confirmado": True})
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    if cmd == "concluir":         # concluir <rodada> "<resumo curto>": marca a rodada como terminada
        if len(argv) < 3 or not argv[2].strip():
            print('uso: concluir <rodada> "<resumo curto do que foi feito e do que ficou para a próxima>"')
            return 1
        caminho = os.path.join(os.path.dirname(escrita.DIARIO), "rodadas.jsonl")
        with open(caminho, "a", encoding="utf-8") as f:
            f.write(json.dumps({"rodada": argv[1], "quando": datetime.now(escrita.BRT).isoformat(timespec="seconds"),
                                "resumo": argv[2][:2000]}, ensure_ascii=False) + "\n")
        # foto de referência para o porteiro comparar nas próximas rodadas (só rodadas COM IA)
        with open(SNAPSHOT, "w", encoding="utf-8") as f:
            json.dump({"rodada": argv[1], "quando": datetime.now(escrita.BRT).isoformat(timespec="seconds"),
                       "metricas": metricas(ler_estado().get("foto") or {})}, f, ensure_ascii=False)
        print(f"rodada {argv[1]} concluída")
        return 0
    if cmd == "concluir-sem-ia":   # concluir-sem-ia <rodada> "<motivo>": rodada feita só por código (porteiro); não muda a foto de referência
        caminho = os.path.join(DADOS, "rodadas.jsonl")
        with open(caminho, "a", encoding="utf-8") as f:
            f.write(json.dumps({"rodada": argv[1], "quando": datetime.now(escrita.BRT).isoformat(timespec="seconds"),
                                "resumo": argv[2][:500] if len(argv) > 2 else "sem IA", "sem_ia": True}, ensure_ascii=False) + "\n")
        print(f"rodada {argv[1]} concluída sem IA")
        return 0
    if cmd == "reposicao":
        return cmd_reposicao("--enviar" in argv)
    if cmd == "relatorio":
        texto = montar_relatorio()
        print(texto)
        if "--enviar" in argv:
            m = carregar_mandato()
            if enviar_email(m["destinatarios"], f"Vitrine — resumo de {hoje():%d/%m}", texto):
                # marca usada pelo rodar_vitrine.ps1: o dia só conta como feito se o resumo saiu
                with open(os.path.join(os.path.dirname(escrita.DIARIO), "resumo_enviado.txt"), "w", encoding="utf-8") as f:
                    f.write(hoje().isoformat())
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
