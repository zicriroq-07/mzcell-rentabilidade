"""Agente Ads: ÚNICA porta de escrita. Toda ação passa por regras.checar_acao e vai para o diário (com o valor anterior)."""
import json
import os
from datetime import datetime

from agentes.ads import regras
from agentes.vitrine import ads_cliente as ads

DIARIO = os.path.join(regras.DADOS, "diario.jsonl")


def _diario(registro):
    os.makedirs(regras.DADOS, exist_ok=True)
    with open(DIARIO, "a", encoding="utf-8") as f:
        f.write(json.dumps({"quando": datetime.now().isoformat(timespec="seconds"), **registro}, ensure_ascii=False) + "\n")


def recentes(dias):
    """Ids de alvo que o agente JÁ mexeu nos últimos `dias` dias (ações ok). Os relatórios ainda misturam dados de antes da
    mudança; sem esse intervalo ele baixaria o mesmo lance de novo a cada rodada."""
    from datetime import timedelta
    corte, out = datetime.now() - timedelta(days=dias), set()
    try:
        with open(DIARIO, encoding="utf-8") as f:
            for linha in f:
                if not linha.strip():
                    continue
                reg = json.loads(linha)
                a = reg.get("acao") or {}
                if (reg.get("resultado") or {}).get("ok") and a.get("alvo_id") and datetime.fromisoformat(reg["quando"]) >= corte:
                    out.add(str(a["alvo_id"]))
    except OSError:
        pass
    return out


def _ok(resp, chave):
    b = (resp or {}).get(chave) or {}
    if b.get("error"):
        raise ads.ErroAds(400, "Amazon recusou: " + json.dumps(b["error"], ensure_ascii=False)[:300])
    return True


def aplicar(m, acao, confirmar):
    """acao = {tipo, campanha, campanha_id, grupo_id, termo | alvo_tipo+alvo_id+lance_atual+lance_novo, motivo}.
    Sem confirmar só simula. Devolve {'ok': bool, ...}."""
    regras.checar_acao(m, acao)
    if not confirmar:
        return {"ok": True, "simulado": True}
    conta, t = m["conta"], acao["tipo"]
    try:
        if t == "negativar":
            r = ads.chamar(conta, "POST", "/sp/negativeKeywords", {"negativeKeywords": [{
                "campaignId": str(acao["campanha_id"]), "adGroupId": str(acao["grupo_id"]), "keywordText": acao["termo"],
                "matchType": "NEGATIVE_EXACT", "state": "ENABLED"}]}, "negativeKeyword")
            _ok(r, "negativeKeywords")
        else:
            alvo = acao["alvo_tipo"]           # 'keyword' | 'target' | 'grupo'
            if alvo == "grupo":
                corpo = {"adGroups": [{"adGroupId": str(acao["alvo_id"]), "defaultBid": float(acao["lance_novo"])}]}
                _ok(ads.chamar(conta, "PUT", "/sp/adGroups", corpo, "adGroup"), "adGroups")
            else:
                item = {("keywordId" if alvo == "keyword" else "targetId"): str(acao["alvo_id"])}
                if t == "baixar_lance":
                    item["bid"] = float(acao["lance_novo"])
                else:
                    item["state"] = "PAUSED"
                caminho, tipo, chave = (("/sp/keywords", "keyword", "keywords") if alvo == "keyword"
                                        else ("/sp/targets", "targeting", "targetingClauses"))
                _ok(ads.chamar(conta, "PUT", caminho, {chave: [item]}, tipo), chave)
        res = {"ok": True}
    except Exception as e:   # noqa: BLE001 — uma ação com erro não derruba as outras
        res = {"ok": False, "erro": str(e)[:300]}
    _diario({"acao": acao, "resultado": res})
    return res
