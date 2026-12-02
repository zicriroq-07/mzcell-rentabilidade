import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentes.ads import regras as r  # noqa: E402

MOD = {"principal_pct": 0.7275, "tarifas_pct": 0.145, "imposto_pct": 0.115}
M = {"janela": {"inicio": "2026-12-02", "fim": "2026-12-26"},
     "campanhas": {"prefixos": ["Natal ", "Arvore "], "ids_extra": ["999"]}}
REG_NEG = {"min_cliques": 8, "min_gasto": 5.0}
REG_PAUSA = {"min_gasto": 25.0, "min_cliques": 20}
REG_BAIXA = {"acima_do_teto_x": 1.5, "min_cliques": 15, "reducao_pct": 25, "lance_minimo": 0.30}
PROIB = {"2,10": ["1,80", "1 80", "180 cm", "1,50", "2,40"], "1,80": ["2,10", "2 10", "210 cm"]}


MANDATO_TESTE = {   # mandato de teste, genérico: nada da operação real
    "conta": "amazon01", "janela": {"inicio": "2026-01-01", "fim": "2026-12-31"},
    "campanhas": {"prefixos": [""], "ids_extra": []}, "margem_min_pct": 10, "limite_global_dia": 200, "teto_acos_padrao": 25.0,
    "modelo": MOD,
    "skus": {"SKU-A": {"canal": "DBA", "tam": "2,10", "frete": 59.95}, "SKU-B": {"canal": "DBA", "tam": "1,80", "frete": 50.0}},
    "regras": {"negativar": {"janela_dias": 7, "min_cliques": 8, "min_gasto": 5.0, "max_por_rodada": 60},
               "pausar_alvo": {"min_gasto": 25.0, "min_cliques": 20, "max_por_rodada": 10},
               "baixar_lance": {"acima_do_teto_x": 1.5, "min_cliques": 15, "reducao_pct": 25, "lance_minimo": 0.30, "max_por_rodada": 20}},
    "tamanhos_proibidos": PROIB, "protegidos": [], "pendencias": [], "email_destinatarios": ["voce@exemplo.com.br"],
}


class Margem(unittest.TestCase):
    def test_bate_com_o_dre_real(self):
        # FBA 2,10 a 715,90: DRE real 11-12%; 1,80 FBA a 459,90: DRE real 1-4%
        self.assertAlmostEqual(r.margem(715.90, 285, 6, MOD)[1], 12.7, delta=0.3)
        self.assertAlmostEqual(r.margem(459.90, 211, 6, MOD)[1], 3.7, delta=0.3)

    def test_dba_2_10_a_751_nao_tem_folga_para_ads(self):
        self.assertLess(r.margem(751.90, 285, 59.95, MOD)[1], 10)
        self.assertEqual(r.acos_max_pct(751.90, 285, 59.95, MOD, 10), 0.0)

    def test_teto_de_acos_cresce_com_o_preco(self):
        self.assertAlmostEqual(r.acos_max_pct(999.90, 285, 59.95, MOD, 10), 8.1, delta=0.3)
        self.assertGreater(r.acos_max_pct(999.90, 285, 59.95, MOD, 10), r.acos_max_pct(899.90, 285, 59.95, MOD, 10))


class Termos(unittest.TestCase):
    def t(self, termo, cliques, gasto, pedidos=0):
        return {"termo": termo, "cliques": cliques, "gasto": gasto, "pedidos": pedidos, "vendas": 0}

    def test_negativa_quem_clicou_e_gastou_sem_vender(self):
        self.assertEqual(r.avaliar_termo(self.t("pisca pisca", 10, 12), REG_NEG, "2,10", PROIB, []), "negativar")

    def test_nao_negativa_quem_vendeu_nem_protegido(self):
        self.assertEqual(r.avaliar_termo(self.t("arvore de natal", 152, 351, pedidos=2), REG_NEG, "2,10", PROIB, []), "manter")
        self.assertEqual(r.avaliar_termo(self.t("arvore de natal 2,10", 30, 80), REG_NEG, "2,10", PROIB, ["arvore de natal 2 10"]), "manter")

    def test_poucos_cliques_espera(self):
        self.assertEqual(r.avaliar_termo(self.t("natal", 3, 4), REG_NEG, "2,10", PROIB, []), "manter")

    def test_tamanho_errado_negativa_cedo(self):
        self.assertEqual(r.avaliar_termo(self.t("arvore de natal 1,80", 4, 9), REG_NEG, "2,10", PROIB, []), "negativar")
        self.assertEqual(r.avaliar_termo(self.t("arvore de natal 1,80", 4, 9), REG_NEG, "1,80", PROIB, []), "manter")

    def test_norm_tira_virgula(self):
        self.assertEqual(r.norm("Árvore de Natal 2,10"), "árvore de natal 2 10")


class AlvosELances(unittest.TestCase):
    def a(self, cliques, gasto, pedidos, vendas):
        return {"cliques": cliques, "gasto": gasto, "pedidos": pedidos, "vendas": vendas}

    def test_pausa_quem_gasta_sem_vender(self):
        self.assertEqual(r.avaliar_alvo(self.a(30, 60, 0, 0), 5, REG_PAUSA, REG_BAIXA), "pausar")

    def test_baixa_quando_acos_passa_do_teto(self):
        self.assertEqual(r.avaliar_alvo(self.a(40, 200, 1, 700), 5, REG_PAUSA, REG_BAIXA), "baixar")   # ACoS 28% > 7,5%

    def test_mantem_dentro_do_teto_ou_com_poucos_dados(self):
        self.assertEqual(r.avaliar_alvo(self.a(40, 20, 1, 700), 5, REG_PAUSA, REG_BAIXA), "manter")   # ACoS 2,9%
        self.assertEqual(r.avaliar_alvo(self.a(5, 30, 0, 0), 5, REG_PAUSA, REG_BAIXA), "manter")

    def test_lance_novo_so_desce_e_respeita_minimo(self):
        self.assertEqual(r.lance_novo(1.00, REG_BAIXA), 0.75)
        self.assertEqual(r.lance_novo(0.35, REG_BAIXA), 0.30)
        self.assertIsNone(r.lance_novo(0.30, REG_BAIXA))
        self.assertIsNone(r.lance_novo(None, REG_BAIXA))


class Cerca(unittest.TestCase):
    def acao(self, **k):
        base = {"tipo": "negativar", "campanha": "Natal DBA 2,10 Vermelha KW", "campanha_id": "1", "termo": "pisca pisca"}
        base.update(k); return base

    def test_acao_valida(self):
        self.assertTrue(r.checar_acao(M, self.acao()))
        self.assertTrue(r.checar_acao(M, self.acao(campanha="Qualquer", campanha_id="999")))   # id extra do mandato

    def test_fora_do_mandato(self):
        with self.assertRaises(r.ErroCerca): r.checar_acao(M, self.acao(campanha="Fruteira automatica"))

    def test_nunca_age_em_campanha_do_vitrine(self):
        m = dict(M, campanhas={"prefixos": [""], "ids_extra": []})          # até com o prefixo "tudo" (leitura geral)
        with self.assertRaises(r.ErroCerca): r.checar_acao(m, self.acao(campanha="VITRINE | Fruteira A | auto"))
        self.assertTrue(r.checar_acao(m, self.acao(campanha="Microfone Automatica")))

    def test_exclui_o_que_o_vitrine_cobre(self):
        import json
        d = tempfile.mkdtemp()
        arq = os.path.join(d, "mandato.json")
        with open(arq, "w", encoding="utf-8") as f:
            json.dump({"conta": "amazon02", "ads": {"prefixo": "VITRINE |"},
                       "produtos": [{"asin": "BASIN1", "skus": ["SKU-V1", "SKU-V2"]}]}, f)
        cob = r.cobertura_do_vitrine("amazon02", arq)
        self.assertEqual((cob["skus"], cob["asins"]), ({"SKU-V1", "SKU-V2"}, {"BASIN1"}))
        # outra conta ou arquivo ausente: sem cobertura (nada a excluir por SKU)
        self.assertEqual(r.cobertura_do_vitrine("amazon01", arq)["skus"], set())
        self.assertEqual(r.cobertura_do_vitrine("amazon02", os.path.join(d, "nao_existe.json"))["skus"], set())
        # campanha geral que anuncia um SKU do Vitrine entra na exclusão; a que não anuncia, não
        cobertas = r.campanhas_cobertas({"10": {"skus": {"SKU-V1", "OUTRO"}, "asins": set()},
                                         "11": {"skus": {"OUTRO"}, "asins": set()},
                                         "12": {"skus": set(), "asins": {"BASIN1"}}}, cob)
        self.assertEqual(cobertas, {"10", "12"})
        m = dict(M, campanhas={"prefixos": [""], "ids_extra": [], "excluir_ids": sorted(cobertas)})
        self.assertFalse(r.campanha_do_mandato(m, "Geral Auto", "10"))
        with self.assertRaises(r.ErroCerca): r.checar_acao(m, self.acao(campanha="Geral Auto", campanha_id="10"))
        self.assertTrue(r.checar_acao(m, self.acao(campanha="Outra", campanha_id="11")))

    def test_fruteira_pausada_na_campanha_geral_nao_exclui_a_campanha(self):
        from agentes.ads import coleta
        cob = {"skus": {"SKU-V1"}, "asins": set(), "prefixo": "VITRINE |"}
        produtos = [{"campaignId": 1, "sku": "SKU-V1", "state": "PAUSED"}, {"campaignId": 1, "sku": "OUTRO", "state": "ENABLED"},      # geral: fruteira pausada
                    {"campaignId": 2, "sku": "SKU-V1", "state": "ENABLED"},                                                          # fruteira ATIVA
                    {"campaignId": 3, "sku": "SKU-V1", "state": "ARCHIVED"}]                                                         # arquivada
        ativos = coleta.agrupar_skus_ativos(produtos)
        self.assertEqual(r.campanhas_cobertas(ativos, cob), {"2"})        # só a campanha com a fruteira ATIVA fica de fora
        self.assertNotIn("3", ativos)

    def test_tipos_proibidos(self):
        for tipo in ("subir_lance", "ligar_campanha", "criar_campanha", "mudar_preco", "aumentar_orcamento"):
            with self.assertRaises(r.ErroCerca): r.checar_acao(M, self.acao(tipo=tipo))

    def test_nunca_sobe_lance(self):
        with self.assertRaises(r.ErroCerca): r.checar_acao(M, self.acao(tipo="baixar_lance", lance_atual=0.8, lance_novo=0.9))
        with self.assertRaises(r.ErroCerca): r.checar_acao(M, self.acao(tipo="baixar_lance", lance_atual=0.8, lance_novo=0.8))
        self.assertTrue(r.checar_acao(M, self.acao(tipo="baixar_lance", lance_atual=0.8, lance_novo=0.6)))

    def test_negativa_com_virgula_recusada(self):
        with self.assertRaises(r.ErroCerca): r.checar_acao(M, self.acao(termo="arvore 1,80"))

    def test_janela_e_parar(self):
        r.checar_geral(M, hoje=date(2026, 12, 10), parar="/nao/existe")
        with self.assertRaises(r.ErroCerca): r.checar_geral(M, hoje=date(2026, 12, 27), parar="/nao/existe")
        with self.assertRaises(r.ErroCerca): r.checar_geral(M, hoje=date(2026, 12, 1), parar="/nao/existe")
        with tempfile.NamedTemporaryFile() as f:
            with self.assertRaises(r.ErroCerca): r.checar_geral(M, hoje=date(2026, 12, 10), parar=f.name)


class Planejar(unittest.TestCase):
    """Decisão completa com dados sintéticos que reproduzem o caso real de 01/12 (automática 2,10 dourada DBA)."""
    def setUp(self):
        import copy
        from agentes.ads import agente_ads as ag
        self.ag = ag
        self.m = copy.deepcopy(MANDATO_TESTE)
        self.info = {"1": {"nome": "Produto A Automatica", "state": "ENABLED", "orcamento": 30.0},
                     "2": {"nome": "Produto B Palavra-chave", "state": "PAUSED", "orcamento": 20.0}}
        self.sku = {"1": "SKU-A", "2": "SKU-B"}
        self.econ = {"SKU-A": {"acos_teto": 0.0}, "SKU-B": {"acos_teto": 0.0}}
        self.lances = {"keywords": {"k1": {"bid": 1.0, "state": "ENABLED", "grupo": "g1"}},
                       "targets": {"t1": {"bid": None, "state": "ENABLED", "grupo": "g1"}, "t2": {"bid": 0.8, "state": "PAUSED", "grupo": "g1"}},
                       "grupos": {"g1": 0.80}}

    def termo(self, cid, termo, cliques, gasto, pedidos=0):
        return {"campanha_id": cid, "campanha": self.info[cid]["nome"], "grupo_id": "g1", "termo": termo, "cliques": cliques, "gasto": gasto, "pedidos": pedidos, "vendas": 0}

    def plano(self, termos=(), alvos=(), camps=None, neg=(), prot=()):
        return self.ag.planejar(self.m, list(termos), list(alvos), camps or {}, self.info, self.sku, self.econ, self.lances, set(neg), set(prot))

    def test_negativa_termo_ruim_e_poupa_o_que_vende(self):
        acoes, _, _ = self.plano(termos=[self.termo("1", "pisca pisca natal", 34, 76.6), self.termo("1", "arvore de natal", 152, 351, pedidos=2)])
        self.assertEqual([(a["tipo"], a["termo"]) for a in acoes], [("negativar", "pisca pisca natal")])

    def test_ignora_campanha_pausada_e_termo_ja_negativado(self):
        acoes, _, _ = self.plano(termos=[self.termo("2", "natal", 20, 30), self.termo("1", "natal", 25, 71)], neg=[("1", "natal")])
        self.assertEqual(acoes, [])

    def test_virgula_vira_espaco_na_negativa(self):
        acoes, _, _ = self.plano(termos=[self.termo("1", "arvore de natal 1,80", 52, 108.8)])
        self.assertEqual(acoes[0]["termo"], "arvore de natal 1 80")
        self.assertNotIn(",", acoes[0]["termo"])

    def test_baixa_lance_e_pausa_alvo(self):
        al = [{"campanha_id": "1", "campanha": "x", "grupo_id": "g1", "alvo_id": "k1", "alvo": "kw", "cliques": 40, "gasto": 100, "pedidos": 1, "vendas": 700},
              {"campanha_id": "1", "campanha": "x", "grupo_id": "g1", "alvo_id": "t1", "alvo": "complements", "cliques": 118, "gasto": 259, "pedidos": 0, "vendas": 0},
              {"campanha_id": "1", "campanha": "x", "grupo_id": "g1", "alvo_id": "t2", "alvo": "ja pausado", "cliques": 118, "gasto": 259, "pedidos": 0, "vendas": 0}]
        acoes, _, _ = self.plano(alvos=al)
        tipos = {(a["tipo"], a["alvo_id"]) for a in acoes}
        self.assertIn(("baixar_lance", "k1"), tipos)
        self.assertIn(("pausar_alvo", "t1"), tipos)
        self.assertFalse(any(a["alvo_id"] == "t2" for a in acoes))
        baixa = next(a for a in acoes if a["tipo"] == "baixar_lance")
        self.assertLess(baixa["lance_novo"], baixa["lance_atual"])

    def test_toda_acao_planejada_passa_na_cerca(self):
        al = [{"campanha_id": "1", "campanha": "x", "grupo_id": "g1", "alvo_id": "k1", "alvo": "kw", "cliques": 40, "gasto": 100, "pedidos": 1, "vendas": 700}]
        acoes, _, _ = self.plano(termos=[self.termo("1", "natal", 25, 71)], alvos=al)
        self.assertTrue(acoes)
        for a in acoes:
            self.assertTrue(r.checar_acao(self.m, a))

    def test_nao_mexe_de_novo_no_que_acabou_de_mexer(self):
        al = [{"campanha_id": "1", "campanha": "x", "grupo_id": "g1", "alvo_id": "k1", "alvo": "kw", "cliques": 40, "gasto": 100, "pedidos": 1, "vendas": 700}]
        acoes, _, _ = self.plano(alvos=al)
        self.assertTrue(acoes)                                              # sem histórico: baixa
        acoes2, _, _ = self.ag.planejar(self.m, [], al, {}, self.info, self.sku, self.econ, self.lances, set(), set(), recentes={"k1"})
        self.assertEqual(acoes2, [])                                        # mexido há pouco: espera

    def test_recentes_le_o_diario_dentro_do_prazo(self):
        import json
        from datetime import datetime, timedelta
        from agentes.ads import acoes as ac
        d = tempfile.mkdtemp()
        velho, ac.DIARIO = ac.DIARIO, os.path.join(d, "diario.jsonl")
        try:
            with open(ac.DIARIO, "w", encoding="utf-8") as f:
                f.write(json.dumps({"quando": datetime.now().isoformat(timespec="seconds"), "acao": {"alvo_id": "t1"}, "resultado": {"ok": True}}) + "\n")
                f.write(json.dumps({"quando": (datetime.now() - timedelta(days=10)).isoformat(timespec="seconds"), "acao": {"alvo_id": "t2"}, "resultado": {"ok": True}}) + "\n")
                f.write(json.dumps({"quando": datetime.now().isoformat(timespec="seconds"), "acao": {"alvo_id": "t3"}, "resultado": {"ok": False}}) + "\n")
            self.assertEqual(ac.recentes(4), {"t1"})                       # t2 é antigo, t3 deu erro
        finally:
            ac.DIARIO = velho

    def test_limite_de_negativas_por_rodada(self):
        self.m["regras"]["negativar"]["max_por_rodada"] = 3
        ts = [self.termo("1", f"termo ruim {i}", 10, 10 + i) for i in range(10)]
        acoes, _, _ = self.plano(termos=ts)
        self.assertEqual(len(acoes), 3)

    def test_alerta_sem_margem_e_limite_global(self):
        camps = {"1": {"campanha": "x", "cliques": 100, "gasto": 50.0, "pedidos": 1, "vendas": 700, "impressoes": 1000}}
        _, resumo, alertas = self.plano(camps=camps)
        self.assertIn("SEM MARGEM", resumo[0]["veredito"])
        self.assertTrue(any("margem" in a for a in alertas))
        self.info["1"]["orcamento"] = 250.0
        _, _, alertas = self.plano(camps=camps)
        self.assertTrue(any("limite global" in a for a in alertas))

    def test_relatorio_monta_sem_erro(self):
        acoes, resumo, alertas = self.plano(termos=[self.termo("1", "natal", 25, 71)], camps={"1": {"campanha": "x", "cliques": 1, "gasto": 5.0, "pedidos": 0, "vendas": 0, "impressoes": 9}})
        txt = self.ag.montar_relatorio(self.m, "2026-11-25", "2026-12-01", resumo, acoes, [{"ok": True}] * len(acoes), alertas, True, {})
        self.assertIn("SIMULAÇÃO", txt)
        self.assertIn("Negativar termo", txt)


class RegrasDoDono(unittest.TestCase):
    """Regras definidas pelo dono em 02/12: termos em 30 dias, ACoS > 20% = gastão (redução suave), lançamento protegido."""
    def setUp(self):
        import copy
        from agentes.ads import agente_ads as ag
        self.ag = ag
        self.m = copy.deepcopy(MANDATO_TESTE)
        self.m["teto_acos_padrao"] = 20.0
        self.info = {"1": {"nome": "Produto A Auto", "state": "ENABLED", "orcamento": 30.0}}
        self.sku = {"1": "SKU-X"}
        self.lances = {"keywords": {"k1": {"bid": 1.0, "state": "ENABLED", "grupo": "g1"}}, "targets": {}, "grupos": {"g1": 0.8}}

    def termo(self, termo, cliques, gasto, pedidos=0):
        return {"campanha_id": "1", "campanha": "Produto A Auto", "grupo_id": "g1", "termo": termo, "cliques": cliques, "gasto": gasto, "pedidos": pedidos, "vendas": 0}

    def alvo(self, cliques, gasto, pedidos, vendas):
        return {"campanha_id": "1", "campanha": "x", "grupo_id": "g1", "alvo_id": "k1", "alvo": "kw", "cliques": cliques, "gasto": gasto, "pedidos": pedidos, "vendas": vendas}

    def plano(self, termos=(), alvos=(), camps=None, **kw):
        return self.ag.planejar(self.m, list(termos), list(alvos), camps or {}, self.info, self.sku, {}, self.lances, set(), set(), **kw)

    def test_so_negativa_quem_nao_vendeu_em_30_dias(self):
        # o termo gastou nos últimos dias e não vendeu em 30 dias: negativa
        acoes, _, _ = self.plano(termos=[self.termo("pisca pisca", 12, 15)])
        self.assertEqual(len(acoes), 1)
        self.assertIn("30 dias", acoes[0]["motivo"])
        # vendeu em qualquer campanha da conta nos últimos 30 dias: não negativa
        acoes, _, _ = self.plano(termos=[self.termo("pisca pisca", 12, 15)], vendas30={"pisca pisca"})
        self.assertEqual(acoes, [])
        # vendeu nesta campanha em 30 dias: não negativa
        acoes, _, _ = self.plano(termos=[self.termo("pisca pisca", 12, 15, pedidos=1)])
        self.assertEqual(acoes, [])

    def test_acos_acima_de_20_e_gastao_com_alerta(self):
        camps = {"1": {"campanha": "x", "cliques": 100, "gasto": 30.0, "pedidos": 2, "vendas": 100.0, "impressoes": 9}}      # ACoS 30%
        _, resumo, alertas = self.plano(camps=camps)
        self.assertIn("GASTÃO", resumo[0]["veredito"])
        self.assertTrue(any("melhorar a oferta" in a for a in alertas))
        camps["1"]["gasto"] = 15.0                                                                                           # ACoS 15%
        _, resumo, alertas = self.plano(camps=camps)
        self.assertEqual(resumo[0]["veredito"], "ok")
        self.assertEqual(alertas, [])

    def test_reducao_suave_e_forte(self):
        self.m["regras"]["baixar_lance"].update({"acima_do_teto_x": 1.0, "reducao_pct": 10, "forte_x": 1.5, "reducao_forte_pct": 25})
        suave, _, _ = self.plano(alvos=[self.alvo(40, 30, 1, 100)])      # ACoS 30% (1,5x o teto de 20%): forte
        self.assertEqual(suave[0]["lance_novo"], 0.75)
        leve, _, _ = self.plano(alvos=[self.alvo(40, 24, 1, 100)])       # ACoS 24% (1,2x): suave
        self.assertEqual(leve[0]["lance_novo"], 0.90)
        nada, _, _ = self.plano(alvos=[self.alvo(40, 15, 1, 100)])       # ACoS 15%: não mexe
        self.assertEqual(nada, [])

    def test_produto_em_lancamento_nao_e_cortado(self):
        al = [self.alvo(100, 60, 0, 0)]                                  # gastou e não vendeu: em produto maduro seria pausado
        madura, _, _ = self.plano(alvos=al)
        self.assertTrue(madura)
        lanc, _, _ = self.plano(alvos=al, lancamento={"1"})
        self.assertEqual(lanc, [])
        # em lançamento só negativa o claramente irrelevante (tamanho errado)
        self.m["skus"]["SKU-X"] = {"canal": "DBA", "tam": "2,10", "frete": 50.0}
        acoes, _, _ = self.plano(termos=[self.termo("pisca pisca", 30, 40), self.termo("arvore de natal 1,80", 4, 9)], lancamento={"1"})
        self.assertEqual([a["termo"] for a in acoes], ["arvore de natal 1 80"])
        _, resumo, _ = self.plano(camps={"1": {"campanha": "x", "cliques": 9, "gasto": 20.0, "pedidos": 0, "vendas": 0, "impressoes": 9}}, lancamento={"1"})
        self.assertIn("lançamento", resumo[0]["veredito"])

    def test_fase_pela_data_de_criacao(self):
        from datetime import date
        hoje = date(2026, 12, 2)
        self.assertTrue(r.em_lancamento("2026-11-20T10:00:00Z", hoje, 30))
        self.assertFalse(r.em_lancamento("2026-10-05T21:34:04Z", hoje, 30))       # a árvore 2,10: criada em 05/10
        self.assertFalse(r.em_lancamento(None, hoje, 30))
        self.assertFalse(r.em_lancamento("lixo", hoje, 30))
        fases = {"NOVO": "2026-11-25T00:00:00Z", "VELHO": "2026-01-01T00:00:00Z"}
        self.assertTrue(r.campanha_em_lancamento({"NOVO"}, fases, hoje, 30))
        self.assertFalse(r.campanha_em_lancamento({"NOVO", "VELHO"}, fases, hoje, 30))   # mistura conta como madura
        self.assertFalse(r.campanha_em_lancamento(set(), fases, hoje, 30))

    def test_janela_de_30_dias_do_relatorio(self):
        from agentes.ads import pedidos
        self.assertEqual(pedidos.periodo_do_spec(None, "2026-11-25", "2026-12-01"), ("2026-11-25", "2026-12-01"))
        self.assertEqual(pedidos.periodo_do_spec(30, "2026-11-25", "2026-12-01"), ("2026-11-02", "2026-12-01"))


class Pedidos(unittest.TestCase):
    """Separação solicitar/interpretar e aprendizado dos tempos (sem rede)."""
    def setUp(self):
        from agentes.ads import pedidos
        self.p = pedidos
        self.dir = tempfile.mkdtemp()
        self._d, self._t = r.DADOS, pedidos.TEMPOS
        r.DADOS = self.dir
        pedidos.TEMPOS = os.path.join(self.dir, "tempos.jsonl")

    def tearDown(self):
        r.DADOS, self.p.TEMPOS = self._d, self._t

    def lote(self, criado="2026-12-02T08:00:00"):
        rel = {k: {"id": k + "1", "tipo": v[1], "pedido_em": criado, "status": "PENDING", "url": None} for k, v in self.p.SPECS.items()}
        return {"modo": "rodada", "conta": "amazon01", "periodo": ["2026-11-25", "2026-12-01"], "n_campanhas": 19, "criado": criado, "relatorios": rel}

    def test_sem_historico_usa_padrao(self):
        self.assertEqual(self.p.estimativa("spSearchTerm"), (self.p.PADRAO_SEG, self.p.PADRAO_SEG * 2, 0))
        self.assertIn("sem histórico", self.p.resumo_tempos())

    def test_aprende_com_o_historico_por_tipo(self):
        import json
        with open(self.p.TEMPOS, "w", encoding="utf-8") as f:
            for seg in (300, 600, 900, 1500):
                f.write(json.dumps({"tipo": "spSearchTerm", "segundos": seg, "hora": 6}) + "\n")
            f.write(json.dumps({"tipo": "spCampaigns", "segundos": 60, "hora": 6}) + "\n")
        p50, p90, n = self.p.estimativa("spSearchTerm")
        self.assertEqual(n, 4)
        self.assertLess(p50, p90)
        self.assertEqual(self.p.estimativa("spCampaigns")[2], 1)
        self.assertIn("spSearchTerm", self.p.resumo_tempos())

    def test_previsao_usa_o_relatorio_mais_lento(self):
        import json
        from datetime import datetime
        with open(self.p.TEMPOS, "w", encoding="utf-8") as f:
            f.write(json.dumps({"tipo": "spSearchTerm", "segundos": 1800, "hora": 6}) + "\n")
            f.write(json.dumps({"tipo": "spCampaigns", "segundos": 60, "hora": 6}) + "\n")
        prev = self.p.prevista_pronto(self.lote("2026-12-02T08:00:00"))
        self.assertGreaterEqual((prev - datetime(2026, 12, 2, 8, 0)).total_seconds(), 1800)

    def test_ciclo_do_pedido_e_consumo(self):
        lote = self.lote()
        self.p._gravar(lote)
        self.assertEqual(self.p.pendente("rodada", "amazon01")["conta"], "amazon01")
        self.assertFalse(self.p.todos_prontos(lote))
        for x in lote["relatorios"].values():
            x["status"] = "COMPLETED"
        self.assertTrue(self.p.todos_prontos(lote))
        lote["relatorios"]["termos"]["status"] = "FAILURE"
        self.assertEqual(self.p.falhou(lote), ["termos"])
        self.p.consumir(lote)
        self.assertIsNone(self.p.pendente("rodada", "amazon01"))

    def test_pedido_duplicado_reaproveita_o_relatorio_existente(self):
        msg = 'POST /reporting/reports: HTTP 425 {"code":"425","detail":"The Request is a duplicate of : cfff6a62-b73d-4115-9903-a008a073c157"}'
        self.assertEqual(self.p.id_duplicado(msg), "cfff6a62-b73d-4115-9903-a008a073c157")
        self.assertIsNone(self.p.id_duplicado("POST /reporting/reports: HTTP 429 limite de chamadas"))
        self.assertIsNone(self.p.id_duplicado("HTTP 425 sem id"))

    def test_specs_tem_colunas_que_a_analise_usa(self):
        for chave in ("termos", "alvos", "camps"):
            cols = self.p.SPECS[chave][2]
            for c in ("campaignId", "campaignName", "clicks", "cost", "purchases14d", "sales14d"):
                self.assertIn(c, cols)
        self.assertIn("searchTerm", self.p.SPECS["termos"][2])
        self.assertIn("keywordId", self.p.SPECS["alvos"][2])


class ResumoTelegram(unittest.TestCase):
    def setUp(self):
        from agentes.ads import agente_ads
        self.ag = agente_ads

    def test_resumo_curto_conta_acoes_e_limita_alertas(self):
        acoes = [{"tipo": "negativar"}] * 3 + [{"tipo": "baixar_lance"}]
        res = [{"ok": True}] * 3 + [{"ok": False}]
        alertas = [f"alerta {i}" for i in range(6)]
        t = self.ag.resumo_curto({"conta": "amazon01"}, acoes, res, alertas, False)
        self.assertIn("4 ação(ões), 3 ok", t)
        self.assertIn("3 negativas", t)
        self.assertIn("1 lances baixados", t)
        self.assertIn("alerta 3", t)
        self.assertNotIn("alerta 4", t)                       # só os 4 primeiros
        self.assertIn("+2 alerta(s) no e-mail", t)
        self.assertIn("Relatório completo no e-mail", t)

    def test_telegram_desligado_por_padrao_nao_executa_nada(self):
        import subprocess
        chamou = []
        orig = subprocess.run
        subprocess.run = lambda *a, **k: chamou.append(1)
        try:
            self.assertFalse(self.ag._telegram({}, "oi"))
            self.assertFalse(self.ag._telegram({"telegram": {"ativo": False}}, "oi"))
        finally:
            subprocess.run = orig
        self.assertEqual(chamou, [])

    def test_falha_do_telegram_nao_derruba_a_rodada(self):
        self.assertFalse(self.ag._telegram({"telegram": {"ativo": True, "dir": "/pasta/que/nao/existe"}}, "oi"))


class Destinatarios(unittest.TestCase):
    """O e-mail do agente vai SÓ para quem o mandato lista (nunca para a lista de outro agente)."""
    def setUp(self):
        from agentes.ads import agente_ads
        self.ag = agente_ads

    def test_usa_so_a_lista_do_mandato(self):
        self.assertEqual(self.ag.destinatarios({"email_destinatarios": ["a@x.com"]}), ["a@x.com"])

    def test_sem_lista_recusa_em_vez_de_adivinhar(self):
        for m in ({}, {"email_destinatarios": []}, {"email_destinatarios": ["semarroba"]}):
            with self.assertRaises(ValueError):
                self.ag.destinatarios(m)

    def test_modelo_de_mandato_tem_um_so_destinatario(self):
        import json
        caminho = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agentes", "ads", "mandato.exemplo.json")
        with open(caminho, encoding="utf-8") as f:
            m = json.load(f)
        self.assertEqual(len(self.ag.destinatarios(m)), 1)                    # um único destinatário no modelo

    def test_envio_sem_destinatario_nao_chama_smtp(self):
        import smtplib
        chamou = []
        orig = smtplib.SMTP
        smtplib.SMTP = lambda *a, **k: chamou.append(1)
        try:
            self.assertFalse(self.ag._enviar({}, "assunto", "texto"))
        finally:
            smtplib.SMTP = orig
        self.assertEqual(chamou, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
