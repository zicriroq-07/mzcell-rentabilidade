"""Agente Ads (Amazon 1). Uma rodada = coleta (só leitura) -> análise -> ações DENTRO DA CERCA -> relatório por e-mail.
Roda por script, sem IA (custo zero de modelo). Autorizado pelo dono da conta em 02/12/2026.

  python -m agentes.ads.agente_ads rodar [--confirmar] [--sem-email] [--dias 7]
  python -m agentes.ads.agente_ads leitura [amazon01] [amazon02] [--dias 14] [--sem-email]   (leitura geral, nunca grava)
  python -m agentes.ads.agente_ads status

Sem --confirmar só SIMULA (nada é gravado). Freio: criar o arquivo agentes/ads/PARAR.
Sozinho ele só: negativar termo sem venda, BAIXAR lance, pausar alvo que só gasta. Nunca sobe lance/orçamento,
nunca liga campanha, nunca cria campanha, nunca mexe em preço (ver regras.py)."""
import json
import os
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from agentes.ads import regras  # noqa: E402


def _brl(v):
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def planejar(m, termos, alvos, camps, info, sku_camp, econ, lances, neg_exist, protegidos, recentes=frozenset(),
             lancamento=frozenset(), vendas30=frozenset(), dias_termos=30):
    """Decide o que fazer. PURA (sem rede). Devolve (acoes, resumo_por_campanha, alertas).
    termos      = desempenho em 30 DIAS: só negativa quem NÃO vendeu em 30 dias (não compara um período com outro);
    lancamento  = ids de campanhas de produto novo (em ranqueamento): só negativa termo de tamanho errado, nunca corta por gasto/ACoS;
    vendas30    = termos que venderam em qualquer campanha da conta nos últimos 30 dias (nunca negativados);
    ACoS acima do teto (padrão 20%) = 'produto gastão': alerta (melhorar a oferta ou otimizar a campanha) e redução SUAVE de lance."""
    R = m["regras"]
    proibidos = m["tamanhos_proibidos"]
    ligadas = {cid for cid, c in info.items() if c["state"] == "ENABLED"}
    vend30 = {regras.norm(x) for x in vendas30}
    negs, vistos = [], set()
    for t in sorted(termos, key=lambda x: -x["gasto"]):
        cid = t["campanha_id"]
        if cid not in ligadas:
            continue
        tam = (m["skus"].get(sku_camp.get(cid)) or {}).get("tam")
        if cid in lancamento:     # em ranqueamento: só o claramente irrelevante (tamanho/produto errado)
            if t["pedidos"] > 0 or not regras.termo_tamanho_errado(t["termo"], tam, proibidos):
                continue
        elif regras.avaliar_termo(t, R["negativar"], tam, proibidos, protegidos, regras.norm(t["termo"]) in vend30) != "negativar":
            continue
        termo = regras.norm(t["termo"])
        if not termo or (cid, termo) in neg_exist or (cid, termo) in vistos:
            continue
        vistos.add((cid, termo))
        negs.append({"tipo": "negativar", "campanha": info[cid]["nome"], "campanha_id": cid, "grupo_id": t["grupo_id"], "termo": termo,
                     "motivo": f"{int(t['cliques'])} cliques, {_brl(t['gasto'])} gastos, 0 venda em {dias_termos} dias"})
    negs = negs[:R["negativar"]["max_por_rodada"]]

    pausas, baixas = [], []
    for a in sorted(alvos, key=lambda x: -x["gasto"]):
        cid = a["campanha_id"]
        if cid not in ligadas or cid in lancamento or a["alvo_id"] in recentes:
            continue
        kind = "keyword" if a["alvo_id"] in lances["keywords"] else ("target" if a["alvo_id"] in lances["targets"] else None)
        if not kind:
            continue
        dados = lances["keywords" if kind == "keyword" else "targets"][a["alvo_id"]]
        if dados["state"] != "ENABLED":
            continue
        teto = (econ.get(sku_camp.get(cid)) or {}).get("acos_teto", m.get("teto_acos_padrao", 0.0))
        v = regras.avaliar_alvo(a, teto, R["pausar_alvo"], R["baixar_lance"])
        base = {"campanha": info[cid]["nome"], "campanha_id": cid, "grupo_id": a["grupo_id"], "alvo_tipo": kind, "alvo_id": a["alvo_id"], "alvo": a["alvo"]}
        if v == "pausar":
            pausas.append({**base, "tipo": "pausar_alvo", "motivo": f"{int(a['cliques'])} cliques, {_brl(a['gasto'])} gastos, 0 venda"})
        elif v == "baixar":
            atual = dados["bid"] if dados["bid"] is not None else lances["grupos"].get(a["grupo_id"])
            acos_n = (a["gasto"] / a["vendas"] * 100) if a["vendas"] else None
            forte = acos_n is not None and teto > 0 and acos_n >= teto * R["baixar_lance"].get("forte_x", 1.5)
            novo = regras.lance_novo(atual, R["baixar_lance"], forte)
            if novo:
                acos = f"{acos_n:.0f}%" if acos_n is not None else "sem venda"
                baixas.append({**base, "tipo": "baixar_lance", "lance_atual": float(atual), "lance_novo": novo,
                               "motivo": f"ACoS {acos} acima do teto {teto:.0f}% ({int(a['cliques'])} cliques){' - redução forte' if forte else ''}"})
    pausas = pausas[:R["pausar_alvo"]["max_por_rodada"]]
    baixas = baixas[:R["baixar_lance"]["max_por_rodada"]]

    resumo, alertas = [], []
    for cid, c in camps.items():
        i = info.get(cid)
        if not i:
            continue
        sku = sku_camp.get(cid)
        teto = (econ.get(sku) or {}).get("acos_teto", m.get("teto_acos_padrao"))
        acos = (c["gasto"] / c["vendas"] * 100) if c["vendas"] else None
        if i["state"] != "ENABLED":
            veredito = "pausada"
        elif c["gasto"] <= 0:
            veredito = "sem gasto"
        elif cid in lancamento:
            veredito = "em lançamento (não corto por ACoS)"
        elif teto is not None and teto <= 0:
            veredito = "SEM MARGEM p/ Ads no preço atual"
            alertas.append(f"{i['nome']}: gastou {_brl(c['gasto'])} e o preço atual não deixa {m['margem_min_pct']}% de margem depois do Ads.")
        elif acos is None:
            veredito = "gasto sem venda"
        elif teto is not None and acos > teto:
            veredito = "GASTÃO: ACoS acima do teto"
            alertas.append(f"{i['nome']}: ACoS {acos:.0f}% acima do teto de {teto:.0f}% (produto gastão): melhorar a oferta "
                           "(preço, imagens, avaliações) ou otimizar a campanha; o agente reduz um pouco o lance.")
        else:
            veredito = "ok"
        resumo.append({"campanha": i["nome"], "estado": i["state"], "orcamento": i["orcamento"], "gasto": c["gasto"], "pedidos": c["pedidos"],
                       "vendas": c["vendas"], "acos": acos, "teto": teto, "veredito": veredito})
    soma = sum(i["orcamento"] for i in info.values() if i["state"] == "ENABLED")
    limite = m.get("limite_global_dia")
    if limite and soma > limite:
        alertas.append(f"Orçamento diário ligado ({_brl(soma)}) passa do limite global da conta ({_brl(limite)}).")
    return negs + baixas + pausas, sorted(resumo, key=lambda r: -r["gasto"]), alertas


def montar_relatorio(m, de, ate, resumo, acoes, resultados, alertas, simulado, econ):
    L = [f"AGENTE ADS - {m['conta']} - {date.today():%d/%m/%Y}  ({'SIMULAÇÃO, nada foi gravado' if simulado else 'APLICADO'})",
         f"Período lido: {de} a {ate}. Margem mínima pós-Ads: {m['margem_min_pct']}%.", ""]
    if alertas:
        L += ["ALERTAS"] + [f"- {a}" for a in alertas] + [""]
    L += ["CAMPANHAS (mais gasto primeiro)"]
    for r in resumo[:12]:
        acos = "-" if r["acos"] is None else f"{r['acos']:.0f}%"
        teto = "-" if r["teto"] is None else f"{r['teto']:.1f}%"
        L.append(f"- {r['campanha']} [{r['estado']}, {_brl(r['orcamento'])}/dia]: gasto {_brl(r['gasto'])}, {int(r['pedidos'])} pedido(s), "
                 f"ACoS {acos}, teto {teto} -> {r['veredito']}")
    n_ok = sum(1 for x in resultados if x.get("ok"))
    L += ["", f"AÇÕES ({len(acoes)} propostas, {n_ok} {'simuladas' if simulado else 'aplicadas'}, {len(resultados) - n_ok} com erro)"]
    por_tipo = {}
    for a, r in zip(acoes, resultados):
        por_tipo.setdefault(a["tipo"], []).append((a, r))
    nomes = {"negativar": "Negativar termo", "baixar_lance": "Baixar lance", "pausar_alvo": "Pausar alvo"}
    for tipo, itens in por_tipo.items():
        L.append(f"{nomes[tipo]}: {len(itens)}")
        for a, r in itens[:8]:
            alvo = a.get("termo") or a.get("alvo")
            extra = f" ({a['lance_atual']:.2f} -> {a['lance_novo']:.2f})" if tipo == "baixar_lance" else ""
            L.append(f"  - {a['campanha']}: {alvo}{extra} | {a['motivo']}" + ("" if r.get("ok") else f" | ERRO: {r.get('erro')}"))
        if len(itens) > 8:
            L.append(f"  ... e mais {len(itens) - 8}")
    if not acoes:
        L.append("Nenhuma ação necessária nesta rodada.")
    L += ["", "PRECISA DE VOCÊ (o agente não faz sozinho)",
          *[f"- {p}" for p in m.get("pendencias", [])], "",
          "Próxima rodada em 2 dias. Para parar o agente: criar o arquivo agentes\\ads\\PARAR."]
    return "\n".join(L)


def destinatarios(m):
    """Só quem o MANDATO do agente lista. Nunca cai na lista de outro agente (o Rebot manda para a equipe)."""
    dest = [d for d in (m.get("email_destinatarios") or []) if "@" in d]
    if not dest:
        raise ValueError("mandato sem email_destinatarios: o agente não envia e-mail para ninguém por padrão")
    return dest


def _enviar(m, assunto, texto):
    import smtplib
    from email.mime.text import MIMEText
    try:
        dest = destinatarios(m)
        raiz = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(raiz, "email_config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        msg = MIMEText(texto, "plain", "utf-8")
        msg["From"], msg["To"], msg["Subject"] = cfg["email_remetente"], ", ".join(dest), assunto
        with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=30) as s:
            s.starttls()
            s.login(cfg["email_remetente"], cfg["senha_app"])
            s.send_message(msg)
        print("e-mail enviado para", ", ".join(dest))
        return True
    except Exception as e:   # noqa: BLE001
        print("e-mail não enviado:", type(e).__name__, str(e)[:120])
        return False


def resumo_curto(m, acoes, resultados, alertas, simulado):
    """Texto curto para o Telegram (o relatório completo vai por e-mail)."""
    from collections import Counter
    nomes = {"negativar": "negativas", "baixar_lance": "lances baixados", "pausar_alvo": "alvos pausados"}
    n_ok = sum(1 for r in resultados if r.get("ok"))
    L = [f"Agente Ads {m['conta']} ({'simulação' if simulado else 'aplicado'}): {len(acoes)} ação(ões), {n_ok} ok."]
    por = Counter(a["tipo"] for a in acoes)
    if por:
        L.append(", ".join(f"{n} {nomes.get(t, t)}" for t, n in por.items()))
    if alertas:
        L.append("Alertas:")
        L += [f"- {a[:170]}" for a in alertas[:4]]
        if len(alertas) > 4:
            L.append(f"(+{len(alertas) - 4} alerta(s) no e-mail)")
    L.append("Relatório completo no e-mail.")
    return chr(10).join(L)


def _telegram(m, texto):
    """Resumo pelo Telegram (módulo mz_telegram, perfil ops). Só envia se o mandato tiver telegram.ativo; falha nunca derruba a rodada."""
    import subprocess
    cfg = m.get("telegram") or {}
    if not cfg.get("ativo"):
        return False
    pasta = cfg.get("dir") or os.path.join(os.path.expanduser("~"), "mz_telegram")
    py, cli = os.path.join(pasta, "venv", "Scripts", "python.exe"), os.path.join(pasta, "enviar_cli.py")
    try:
        r = subprocess.run([py, cli, "--perfil", cfg.get("perfil", "ops")], input=texto, text=True, encoding="utf-8",
                           capture_output=True, timeout=60, cwd=pasta)
        print("telegram:", (r.stdout or r.stderr).strip()[:120])
        return r.returncode == 0
    except Exception as e:   # noqa: BLE001
        print("telegram não enviado:", type(e).__name__, str(e)[:100])
        return False


def _estado():
    try:
        with open(os.path.join(regras.DADOS, "estado.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:   # noqa: BLE001
        return {"protegidos": []}


def _levantar(m, dias, brutos=None, periodo=None):
    """Coleta (só leitura) + análise. Devolve um dict com tudo que a rodada e a leitura geral precisam."""
    from agentes.ads import coleta
    from marketplaces.amazon import rentabilidade
    hoje = date.today()
    de, ate = periodo or ((hoje - timedelta(days=dias)).isoformat(), (hoje - timedelta(days=1)).isoformat())
    cs = coleta.campanhas(m)
    info = {str(c["campaignId"]): {"nome": c["name"], "state": c["state"], "orcamento": float((c.get("budget") or {}).get("budget") or 0)} for c in cs}
    ids = list(info)
    # O que o Vitrine já cobre fica FORA: campanhas que anunciam os SKUs/ASINs dele (a cerca ainda recusa as "VITRINE |")
    cob = regras.cobertura_do_vitrine(m["conta"])
    cobertos = regras.campanhas_cobertas(coleta.skus_todos(m, ids), cob) if (cob["skus"] or cob["asins"]) else set()
    if cobertos:
        m = dict(m, campanhas=dict(m["campanhas"], excluir_ids=sorted(set(m["campanhas"].get("excluir_ids", [])) | cobertos)))
        info = {k: v for k, v in info.items() if k not in cobertos}
        ids = list(info)
    print(f"[{m['conta']}] lendo {len(ids)} campanhas ({len(cobertos)} cobertas pelo Vitrine ignoradas), período {de} a {ate} (os relatórios levam alguns minutos)...", flush=True)
    termos7, alvos, camps, termos30 = coleta.relatorios(m, de, ate, brutos)
    termos = termos30 or termos7                 # negativar decide em 30 dias; sem o relatório de 30 dias cai na janela do lote
    dias_termos = 30 if termos30 else (date.fromisoformat(ate) - date.fromisoformat(de)).days + 1
    sku_camp = coleta.skus_por_campanha(m, ids)
    econ = {}
    if m.get("skus"):
        sid = coleta.seller_id(m)
        custos = rentabilidade.carregar_custos(m["conta"])
        for sku in set(sku_camp.values()):
            cfg = m["skus"].get(sku)
            cmv = ((custos.get(sku) or {}).get("cmv_unit"))
            preco = coleta.preco_vigente(m, sid, sku, hoje) if cfg else None
            if cfg and cmv is not None and preco:
                econ[sku] = {"preco": preco, "cmv": cmv, "frete": cfg["frete"],
                             "acos_teto": regras.acos_max_pct(preco, cmv, cfg["frete"], m["modelo"], m["margem_min_pct"])}
    lanc = coleta.lances(m, ids)
    neg = coleta.negativas_existentes(m, ids)
    est = _estado()
    converteram = {regras.norm(t["termo"]) for t in termos if t["pedidos"] > 0}
    protegidos = set(m.get("protegidos", [])) | set(est.get("protegidos", [])) | converteram
    from agentes.ads import acoes as _acoes
    cooldown = m.get("regras", {}).get("cooldown_dias", 4)
    # Fase: produto novo (anúncio criado há poucos dias) está em ranqueamento: não se corta por gasto/ACoS
    dias_lanc = (m.get("fase") or {}).get("lancamento_dias", 30)
    ativos = coleta.skus_todos(m, ids)
    sid_f = coleta.seller_id(m)
    fases = coleta.datas_criacao(m, sid_f, sorted({s for d in ativos.values() for s in d["skus"]}))
    lancamento = {cid for cid, d in ativos.items() if regras.campanha_em_lancamento(d["skus"], fases, date.today(), dias_lanc)}
    acoes, resumo, alertas = planejar(m, termos, alvos, camps, info, sku_camp, econ, lanc, neg, protegidos, _acoes.recentes(cooldown),
                                      lancamento=lancamento, vendas30=converteram, dias_termos=dias_termos)
    return {"m": m, "cobertos": len(cobertos), "lancamento": len(lancamento), "de": de, "ate": ate, "termos": termos, "alvos": alvos,
            "camps": camps, "info": info, "econ": econ, "acoes": acoes, "resumo": resumo, "alertas": alertas, "est": est,
            "converteram": converteram, "dias_termos": dias_termos}


def rodar(confirmar=False, enviar=True, dias=None, brutos=None, periodo=None, m=None):
    from agentes.ads import acoes as escrita
    m = m or regras.carregar_mandato()
    regras.checar_geral(m)
    L = _levantar(m, dias or m["regras"]["negativar"]["janela_dias"], brutos, periodo)
    m = L["m"]                                   # mandato já com as campanhas do Vitrine excluídas: vale também na cerca da escrita
    resultados = [escrita.aplicar(m, a, confirmar) for a in L["acoes"]]
    texto = montar_relatorio(m, L["de"], L["ate"], L["resumo"], L["acoes"], resultados, L["alertas"], not confirmar, L["econ"])
    if L["cobertos"]:
        texto += f"\nObs.: {L['cobertos']} campanha(s) cobertas pelo Vitrine foram ignoradas (mandato dele)."
    texto += f"\nObs.: termos avaliados em {L['dias_termos']} dias; {L['lancamento']} campanha(s) de produto em lançamento (não corto por gasto/ACoS)."
    print(texto)
    os.makedirs(regras.DADOS, exist_ok=True)
    est = L["est"]
    est["protegidos"] = sorted(set(est.get("protegidos", [])) | L["converteram"])
    with open(os.path.join(regras.DADOS, "estado.json"), "w", encoding="utf-8") as f:
        json.dump(est, f, ensure_ascii=False, indent=1)
    if confirmar:
        with open(os.path.join(regras.DADOS, "ultima_rodada.json"), "w", encoding="utf-8") as f:
            json.dump({"quando": datetime.now().isoformat(timespec="seconds"), "acoes": len(L["acoes"]),
                       "erros": sum(1 for r in resultados if not r.get("ok")), "alertas": len(L["alertas"])}, f)
        if enviar:
            _enviar(m, f"Agente Ads {m['conta']}: {len(L['acoes'])} ação(ões), {len(L['alertas'])} alerta(s)", texto)
            _telegram(m, resumo_curto(m, L["acoes"], resultados, L["alertas"], False))
    return L["acoes"], resultados


def _mandato(modo, conta):
    """'rodada' = o mandato do agente (pode agir dentro da cerca; hoje a conta toda, exceto campanhas do Vitrine); 'leitura' = todas as campanhas da conta, só diagnóstico."""
    base = regras.carregar_mandato()
    if modo == "rodada":
        return base
    # 'leitura' = só diagnóstico; 'geral' = a conta toda COM ações (mesma cerca: só negativar, baixar lance e pausar alvo;
    # nunca em campanha VITRINE). Fora das árvores o teto de ACoS é o padrão (25%), pois não há custo/preço cadastrado.
    m = dict(base, conta=conta, campanhas={"prefixos": [""], "ids_extra": []}, teto_acos_padrao=25.0, limite_global_dia=None)
    if conta != base["conta"]:
        m["skus"] = {}
    return m


def leitura(conta, dias=14, enviar=True, brutos=None, periodo=None):
    """LEITURA GERAL: todas as campanhas da conta, só diagnóstico. NUNCA grava (as ações viram sugestões)."""
    m = _mandato("leitura", conta)
    L = _levantar(m, dias, brutos, periodo)
    texto = montar_relatorio(m, L["de"], L["ate"], L["resumo"], L["acoes"], [{"ok": True}] * len(L["acoes"]), L["alertas"], True, L["econ"])
    texto = texto.split(chr(10) + "PRECISA DE VOCÊ")[0].rstrip()   # os pedidos de decisão (pendencias do mandato) são só da rodada
    ruins =sorted([t for t in L["termos"] if t["pedidos"] == 0 and t["cliques"] >= 3], key=lambda t: -t["gasto"])[:10]
    total = sum(c["gasto"] for c in L["camps"].values())
    sem_venda = sum(c["gasto"] for c in L["camps"].values() if c["pedidos"] == 0)
    vendas = sum(c["vendas"] for c in L["camps"].values())
    cab = [f"LEITURA GERAL - {conta} - últimos {dias} dias ({L['de']} a {L['ate']}) - SOMENTE LEITURA, nada foi gravado",
           f"Campanhas lidas: {len(L['info'])} ({sum(1 for i in L['info'].values() if i['state'] == 'ENABLED')} ligadas) | gasto {_brl(total)} | vendas atribuídas {_brl(vendas)}"
           + (f" | ACoS geral {total / vendas * 100:.0f}%" if vendas else "") + f" | gasto em campanhas SEM nenhum pedido: {_brl(sem_venda)}", ""]
    ex = ["", "TERMOS QUE MAIS GASTARAM SEM VENDER (candidatos a negativar)"] + [
        f"- {t['termo'][:48]} [{t['campanha'][:30]}]: {int(t['cliques'])} cliques, {_brl(t['gasto'])}" for t in ruins]
    texto = "\n".join(cab) + "\n" + texto + "\n".join(ex)
    os.makedirs(regras.DADOS, exist_ok=True)
    arq = os.path.join(regras.DADOS, f"leitura_{conta}_{date.today():%Y-%m-%d}.txt")
    with open(arq, "w", encoding="utf-8") as f:
        f.write(texto)
    print(texto)
    print(f"\n[relatório salvo em {arq}]")
    if enviar:
        _enviar(m, f"Agente Ads - leitura geral {conta}", texto)
    return texto


def _contas(modo, contas):
    if contas:
        return contas
    if modo == "geral":
        return ["amazon01", "amazon02"]   # conta toda COM ações; na Amazon 2 o que o Vitrine cobre é excluído por SKU/ASIN
    return [regras.carregar_mandato()["conta"]] if modo == "rodada" else ["amazon01", "amazon02"]


def solicitar(modo="rodada", contas=None, dias=None):
    """TAREFA 1: só PEDE os relatórios à Amazon e grava ids + horário. Não espera, não decide, não grava nada nas campanhas."""
    from datetime import datetime as _dt
    from agentes.ads import coleta, pedidos
    for conta in _contas(modo, contas):
        m = _mandato(modo, conta)
        if modo == "rodada":
            regras.checar_geral(m)
        antigo = pedidos.pendente(modo, conta)
        if antigo and (_dt.now() - _dt.fromisoformat(antigo["criado"])).total_seconds() < 24 * 3600:
            print(f"[{conta}] já existe um pedido de {antigo['criado'][:16]} ainda não interpretado: rode 'interpretar'.")
            continue
        if antigo:
            pedidos.consumir(antigo)
        d = dias or (m["regras"]["negativar"]["janela_dias"] if modo == "rodada" else 7)
        hoje = date.today()
        de, ate = (hoje - timedelta(days=d)).isoformat(), (hoje - timedelta(days=1)).isoformat()
        n = len(coleta.campanhas(m))
        lote = pedidos.solicitar(m, modo, de, ate, n)
        _, _, k = pedidos.estimativa()
        print(f"[{conta}] 3 relatórios pedidos ({n} campanhas, {de} a {ate}). Interpretar a partir de ~{pedidos.prevista_pronto(lote):%H:%M} "
              f"(estimativa com {k} medição(ões) anteriores).")


def interpretar(modo="rodada", contas=None, confirmar=False, enviar=True):
    """TAREFA 2: consulta os pedidos; se TODOS prontos, baixa e interpreta (rodada: pode agir; leitura: só relatório).
    Se não estiverem prontos sai na hora com código 2 (o agendador tenta de novo mais tarde)."""
    from agentes.ads import pedidos
    codigo = 0
    for conta in _contas(modo, contas):
        lote = pedidos.pendente(modo, conta)
        if not lote:
            print(f"[{conta}] nada para interpretar (rode 'solicitar').")
            continue
        m = _mandato(modo, conta)
        pedidos.atualizar(m, lote)
        if pedidos.falhou(lote):
            print(f"[{conta}] relatório(s) com falha: {', '.join(pedidos.falhou(lote))}. Pedido descartado; rode 'solicitar' de novo.")
            pedidos.consumir(lote)
            codigo = 3
            continue
        if not pedidos.todos_prontos(lote):
            pend = [k for k, r in lote["relatorios"].items() if r["status"] != "COMPLETED"]
            print(f"[{conta}] ainda não ficaram prontos: {', '.join(pend)} (pedido às {lote['criado'][11:16]}, previsto ~{pedidos.prevista_pronto(lote):%H:%M}). Tente mais tarde.")
            codigo = max(codigo, 2)
            continue
        brutos, periodo = pedidos.baixar(lote), tuple(lote["periodo"])
        dias = (date.fromisoformat(periodo[1]) - date.fromisoformat(periodo[0])).days + 1
        if modo in ("rodada", "geral"):
            rodar(confirmar, enviar, dias, brutos, periodo, m=m)
        else:
            leitura(conta, dias, enviar, brutos, periodo)
        pedidos.consumir(lote)
    return codigo


def status():
    m = regras.carregar_mandato()
    print(f"Conta {m['conta']} | janela {m['janela']['inicio']} a {m['janela']['fim']} | PARAR: {'SIM' if os.path.exists(regras.PARAR) else 'não'}")
    try:
        with open(os.path.join(regras.DADOS, "ultima_rodada.json"), encoding="utf-8") as f:
            print("Última rodada:", f.read())
    except OSError:
        print("Nenhuma rodada aplicada ainda.")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["status"]:
        status()
    elif a[:1] in (["solicitar"], ["interpretar"]):
        modo = next((x for x in a[1:] if x in ("rodada", "leitura", "geral")), "rodada")
        contas = [x for x in a[1:] if x.startswith("amazon")] or None
        if a[0] == "solicitar":
            solicitar(modo, contas, int(a[a.index("--dias") + 1]) if "--dias" in a else None)
        else:
            sys.exit(interpretar(modo, contas, "--confirmar" in a, "--sem-email" not in a))
    elif a[:1] == ["tempos"]:
        from agentes.ads import pedidos
        print(pedidos.resumo_tempos())
    elif a[:1] == ["leitura"]:
        d = int(a[a.index("--dias") + 1]) if "--dias" in a else 14
        for conta in [x for x in a[1:] if not x.startswith("--") and not x.isdigit()] or ["amazon01", "amazon02"]:
            leitura(conta, d, enviar="--sem-email" not in a)
    elif a[:1] == ["rodar"]:
        d = int(a[a.index("--dias") + 1]) if "--dias" in a else None
        rodar(confirmar="--confirmar" in a, enviar="--sem-email" not in a, dias=d)
    else:
        print(__doc__)
