"""Testes da cerca do agente Vitrine (sem rede, sem disco)."""
import unittest
from datetime import date

from agentes.vitrine import cerca
from agentes.vitrine.cerca import Recusa

M = {"conta": "amazon02", "inicio": "2026-11-26", "fim": "2026-12-10", "limite_variacao_preco_dia": 0.15,
     "ads": {"prefixo": "VITRINE | ", "teto_dia": 100.0, "teto_total": 1500.0, "reserva_atraso": 100.0, "lance_max": 3.0},
     "produtos": [{"nome": "A", "asin": "B0DHK7NPMN", "skus": ["FRT-ARM-FBA", "FRUT-OND-PRETO"], "cmv": 15.76,
                   "imposto_pct": 0.1072, "comissao_pct": 0.12, "tarifa_fba": 5.85, "preco_piso": 28.0, "preco_teto": 69.9}]}


def oferta(*precos):
    return [{"marketplace_id": "X", "currency": "BRL", "our_price": [{"schedule": [{"value_with_tax": precos[0]}]}],
             "discounted_price": [{"schedule": [{"value_with_tax": p} for p in precos[1:]]}]}]


class Geral(unittest.TestCase):
    def test_parar_bloqueia(self):
        with self.assertRaises(Recusa):
            cerca.checar_geral(M, date(2026, 11, 30), parar=True)

    def test_fora_da_janela(self):
        with self.assertRaises(Recusa):
            cerca.checar_geral(M, date(2026, 12, 11), parar=False)
        with self.assertRaises(Recusa):
            cerca.checar_geral(M, date(2026, 11, 25), parar=False)
        cerca.checar_geral(M, date(2026, 12, 10), parar=False)


class Listing(unittest.TestCase):
    def test_sku_fora(self):
        with self.assertRaises(Recusa):
            cerca.checar_listing(M, "ESC-FRES-PRETO", [{"op": "replace", "path": "/attributes/item_name", "value": []}])

    def test_atributo_proibido(self):
        for attr in ("brand", "fulfillment_availability", "list_price", "merchant_shipping_group"):
            with self.assertRaises(Recusa):
                cerca.checar_listing(M, "FRT-ARM-FBA", [{"op": "replace", "path": f"/attributes/{attr}", "value": []}])

    def test_imagem_e_texto_permitidos(self):
        cerca.checar_listing(M, "FRT-ARM-FBA", [{"op": "replace", "path": "/attributes/main_product_image_locator", "value": []},
                                                {"op": "replace", "path": "/attributes/bullet_point", "value": []}])

    def test_preco_piso_teto_e_variacao(self):
        p = lambda *v: [{"op": "replace", "path": "/attributes/purchasable_offer", "value": oferta(*v)}]
        cerca.checar_listing(M, "FRT-ARM-FBA", p(35.99, 31.0), preco_atual=35.99)
        with self.assertRaises(Recusa):      # promocional abaixo do piso
            cerca.checar_listing(M, "FRT-ARM-FBA", p(35.99, 27.0), preco_atual=35.99)
        with self.assertRaises(Recusa):      # acima do teto
            cerca.checar_listing(M, "FRT-ARM-FBA", p(79.9), preco_atual=69.9)
        with self.assertRaises(Recusa):      # mais de 15% num dia
            cerca.checar_listing(M, "FRT-ARM-FBA", p(29.9), preco_atual=35.99)

    def test_apagar_oferta_proibido(self):
        with self.assertRaises(Recusa):
            cerca.checar_listing(M, "FRT-ARM-FBA", [{"op": "delete", "path": "/attributes/purchasable_offer"}])


class Ads(unittest.TestCase):
    def test_prefixo(self):
        with self.assertRaises(Recusa):
            cerca.checar_campanha_nova(M, "Fruteira auto", 30, "2026-12-10", 0)
        cerca.checar_campanha_nova(M, "VITRINE | A auto", 30, "2026-12-10", 0)

    def test_teto_dia(self):
        with self.assertRaises(Recusa):
            cerca.checar_campanha_nova(M, "VITRINE | A", 40, "2026-12-10", 70)
        cerca.checar_orcamento(M, 30, 70)

    def test_fim_da_campanha(self):
        with self.assertRaises(Recusa):
            cerca.checar_campanha_nova(M, "VITRINE | A", 30, "2026-12-31", 0)
        with self.assertRaises(Recusa):
            cerca.checar_campanha_nova(M, "VITRINE | A", 30, None, 0)

    def test_teto_total_com_reserva(self):
        cerca.checar_gasto(M, 1399.0)
        with self.assertRaises(Recusa):
            cerca.checar_gasto(M, 1400.0)

    def test_lance(self):
        cerca.checar_lance(M, 1.2)
        with self.assertRaises(Recusa):
            cerca.checar_lance(M, 3.5)


class Margem(unittest.TestCase):
    def test_margem_fruteira_a(self):
        p = M["produtos"][0]
        r = cerca.margem(p, 35.99)
        self.assertAlmostEqual(r["mc"], 35.99 - 35.99 * 0.1072 - 35.99 * 0.12 - 5.85 - 15.76, places=2)
        self.assertAlmostEqual(cerca.margem(p, cerca.piso_zero_a_zero(p))["mc"], 0, delta=0.01)
        self.assertGreater(cerca.piso_zero_a_zero(p, 0.10), cerca.piso_zero_a_zero(p))


class CapaSoDaFotoReal(unittest.TestCase):
    def _patch(self, url):
        return [{"op": "replace", "path": "/attributes/main_product_image_locator",
                 "value": [{"marketplace_id": "A2Q3Y263D00KWC", "media_location": url}]}]

    def test_capa_gerada_recusada(self):
        with self.assertRaises(Recusa):
            cerca.checar_listing(M, "FRT-ARM-FBA", self._patch("https://x/amazon02/vitrine/B0DHK7NPMN/capa_v2_1.jpg"))

    def test_capa_da_foto_aceita(self):
        cerca.checar_listing(M, "FRT-ARM-FBA", self._patch("https://x/amazon02/vitrine/B0DHK7NPMN/capa_real_v1_1.jpg"))


class LimitesDoDia(unittest.TestCase):
    """Teto de ações confirmadas por dia e 1 mudança de preço por SKU por dia (lidos do diário)."""

    def setUp(self):
        import json
        import os
        import tempfile
        from agentes.vitrine import escrita
        self.escrita, self.json = escrita, json
        self.tmp = tempfile.mkdtemp()
        self.antigo = escrita.DIARIO
        escrita.DIARIO = os.path.join(self.tmp, "diario.jsonl")
        self.dia = escrita.hoje().isoformat()

    def tearDown(self):
        self.escrita.DIARIO = self.antigo

    def _gravar(self, entradas):
        with open(self.escrita.DIARIO, "w", encoding="utf-8") as f:
            for e in entradas:
                f.write(self.json.dumps(e) + "\n")

    def _preco(self, sku):
        return {"tipo": "listing", "sku": sku, "patches": [{"op": "replace", "path": "/attributes/purchasable_offer"}]}

    def test_teto_de_acoes(self):
        ok = {"quando": self.dia + "T10:00:00-03:00", "tipo": "ajustar_campanha", "confirmado": True, "resultado": {}}
        n = self.escrita.MAX_CONFIRMADAS_DIA
        self._gravar([ok] * (n - 1) + [{**ok, "recusado": "x"}, {**ok, "confirmado": False}])
        self.escrita.checar_limites_do_dia({"tipo": "ajustar_campanha"})      # n-1 válidas: ainda pode
        self._gravar([ok] * n)
        with self.assertRaises(Recusa):
            self.escrita.checar_limites_do_dia({"tipo": "ajustar_campanha"})

    def test_um_preco_por_sku(self):
        e = {"quando": self.dia + "T08:30:00-03:00", "tipo": "listing", "confirmado": True, "resultado": {},
             "acao": self._preco("FRT-ARM-FBA")}
        ontem = {**e, "quando": "2000-01-01T08:30:00-03:00"}
        self._gravar([ontem])
        self.escrita.checar_limites_do_dia(self._preco("FRT-ARM-FBA"))
        self._gravar([e])
        with self.assertRaises(Recusa):
            self.escrita.checar_limites_do_dia(self._preco("FRT-ARM-FBA"))
        self.escrita.checar_limites_do_dia(self._preco("FRTCLK-FBA"))           # outro SKU pode
        self.escrita.checar_limites_do_dia({"tipo": "listing", "sku": "FRT-ARM-FBA",
                                            "patches": [{"op": "replace", "path": "/attributes/item_name"}]})

class RelatorioDuplicado(unittest.TestCase):
    def test_425_devolve_id_do_pendente(self):
        from agentes.vitrine import ads_cliente as A
        e = A.ErroAds(425, 'POST /reporting/reports: HTTP 425 {"code":"425","detail":"The Request is a duplicate of : 89bd9973-45dd-452f-b5d7-ba1dfd632c85"}')
        self.assertEqual(A._id_duplicado(e), "89bd9973-45dd-452f-b5d7-ba1dfd632c85")

    def test_outro_erro_nao_vira_duplicado(self):
        from agentes.vitrine import ads_cliente as A
        self.assertIsNone(A._id_duplicado(A.ErroAds(400, "bad request")))


class ReposicaoFull(unittest.TestCase):
    def foto(self, estoque, v7, v30, vel, un_ads=0, dias=0, transito=0):
        return {"estoque_fba": {"disponivel": estoque - transito, "em_transito": transito, "estoque_valido": estoque},
                "vendas": {"vendido_7d": v7, "vendido_30d": v30, "velocidade": vel},
                "ads_desde_inicio": {"un_ads": un_ads, "por_dia": {f"d{i}": {} for i in range(dias)}}}

    def test_fruteira_a_de_hoje_precisa_repor(self):
        from agentes.vitrine.vitrine import previsao_reposicao
        x = previsao_reposicao(self.foto(12, 3, 4, 0.251, un_ads=3, dias=4))
        self.assertTrue(x["precisa"])
        self.assertEqual(x["velocidade"], 0.75)               # a média desde o Ads vence o padrão subestimado
        self.assertEqual(x["qtd"], 11)                        # 0,75 x (10 + 20) - 12 = 10,5 -> 11
        self.assertFalse(x["urgente"])                        # 16 dias > 10 de prazo

    def test_estoque_folgado_nao_avisa(self):
        from agentes.vitrine.vitrine import previsao_reposicao
        x = previsao_reposicao(self.foto(24, 1, 1, 0.077, un_ads=1, dias=4))
        self.assertFalse(x["precisa"])
        self.assertEqual(x["qtd"], 0)

    def test_urgente_quando_acaba_antes_de_um_envio_chegar(self):
        from agentes.vitrine.vitrine import previsao_reposicao
        x = previsao_reposicao(self.foto(5, 7, 10, 0.9))
        self.assertTrue(x["precisa"] and x["urgente"])

    def test_sem_venda_nao_divide_por_zero(self):
        from agentes.vitrine.vitrine import previsao_reposicao
        x = previsao_reposicao(self.foto(12, 0, 0, 0.0))
        self.assertFalse(x["precisa"])
        self.assertIsNone(x["cobertura_dias"])

    def test_em_transito_conta_como_estoque(self):
        from agentes.vitrine.vitrine import previsao_reposicao
        sem = previsao_reposicao(self.foto(12, 7, 7, 1.0))
        com = previsao_reposicao(self.foto(40, 7, 7, 1.0, transito=28))
        self.assertTrue(sem["precisa"])
        self.assertFalse(com["precisa"])


class PorteiroDeIA(unittest.TestCase):
    def foto(self, v7=3, fba=11, problemas=None, preco=35.99, camp="ENABLED", gasto=50.0, erros=None, dias=("a", "b")):
        return {"gasto_acumulado": gasto, "erros": erros or [], "campanhas": [{"campaignId": 1, "estado": camp, "orcamento": 12.0}],
                "produtos": {"X": {"vendas": {"vendido_7d": v7, "vendido_30d": 4}, "estoque_fba": {"disponivel": fba, "em_transito": 0},
                                   "anuncios": {"S": {"preco": preco, "problemas": problemas or []}},
                                   "ads_desde_inicio": {"por_dia": {d: {} for d in dias}}}}}

    def motivos(self, atual, antes, pend=(), hora=12, alertas=()):
        from agentes.vitrine.vitrine import decidir_ia, metricas
        return decidir_ia(metricas(atual), metricas(antes) if antes is not None else None, list(pend), hora, "2026-11-30", list(alertas))

    def test_sem_mudanca_dispensa_a_ia(self):
        self.assertEqual(self.motivos(self.foto(), self.foto()), [])

    def test_sem_referencia_chama_a_ia(self):
        self.assertTrue(self.motivos(self.foto(), None))

    def test_venda_nova_chama_a_ia(self):
        self.assertTrue(any("vendas 7d" in m for m in self.motivos(self.foto(v7=4), self.foto())))

    def test_estoque_problema_preco_campanha_e_ads_novo_chamam(self):
        for atual in (self.foto(fba=10), self.foto(problemas=[{"code": "100581"}]), self.foto(preco=37.9),
                      self.foto(camp="PAUSED"), self.foto(dias=("a", "b", "c"))):
            self.assertTrue(self.motivos(atual, self.foto()), atual)

    def test_gasto_pequeno_nao_chama_mas_salto_chama(self):
        self.assertEqual(self.motivos(self.foto(gasto=55.0), self.foto(gasto=50.0)), [])
        self.assertTrue(self.motivos(self.foto(gasto=61.0), self.foto(gasto=50.0)))

    def test_pendencia_so_acorda_na_hora(self):
        pend = [{"id": 1, "texto": "conferir título", "hora": 16, "dia": None, "feito": False}]
        self.assertEqual(self.motivos(self.foto(), self.foto(), pend, hora=12), [])
        self.assertTrue(self.motivos(self.foto(), self.foto(), pend, hora=16))
        pend[0]["feito"] = True
        self.assertEqual(self.motivos(self.foto(), self.foto(), pend, hora=16), [])

    def test_pendencia_de_outro_dia_espera(self):
        pend = [{"id": 2, "texto": "julgar pacote", "hora": None, "dia": "2026-12-02", "feito": False}]
        self.assertEqual(self.motivos(self.foto(), self.foto(), pend), [])

    def test_acao_recusada_chama_a_ia(self):
        self.assertTrue(self.motivos(self.foto(), self.foto(), alertas=["ajustar_palavras X: erro"]))

    def test_erro_novo_na_coleta_chama_mas_o_mesmo_erro_nao_repete(self):
        self.assertTrue(self.motivos(self.foto(erros=["vendas X: 429"]), self.foto()))
        self.assertEqual(self.motivos(self.foto(erros=["vendas X: 429"]), self.foto(erros=["vendas X: 429"])), [])


if __name__ == "__main__":
    unittest.main()
