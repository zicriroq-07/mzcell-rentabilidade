import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentes.consultas import ads_telegram, faturamento, reposicao_fba  # noqa: E402

BRT = timezone(timedelta(hours=-3))


class Faturamento(unittest.TestCase):
    def test_janela_7_dias_fechados_termina_ontem(self):
        ini, fim, desc = faturamento.janela("7d", datetime(2026, 12, 2, 16, 0, tzinfo=BRT))
        self.assertEqual((ini.day, ini.month, fim.day), (25, 11, 2))          # 25/11 00:00 até 02/12 00:00
        self.assertIn("25/11 a 01/12", desc)

    def test_janela_hoje_vai_ate_agora(self):
        ini, fim, desc = faturamento.janela("hoje", datetime(2026, 12, 2, 16, 13, tzinfo=BRT))
        self.assertEqual((ini.hour, fim.hour, fim.minute), (0, 16, 13))
        self.assertIn("até 16:13", desc)

    def test_ml_conta_so_pedido_pago(self):
        pedidos = [{"status": "paid", "total_amount": 100, "order_items": [{"quantity": 2}]},
                   {"status": "cancelled", "total_amount": 500},
                   {"status": "payment_required", "total_amount": 300},
                   {"status": "partially_refunded", "total_amount": 50, "order_items": [{"quantity": 1}]}]
        self.assertEqual(faturamento.soma_pedidos_ml(pedidos), (150.0, 2, 3))

    def test_amazon_soma_buckets(self):
        b = [{"totalSales": {"amount": "10.50"}, "orderCount": 2, "unitCount": 3}, {"totalSales": {"amount": "4.5"}, "orderCount": 1, "unitCount": 1}]
        self.assertEqual(faturamento.soma_buckets_amazon(b), (15.0, 3, 4))

    def test_formato_brl(self):
        self.assertEqual(faturamento.brl(1234567.8), "R$ 1.234.567,80")

    def test_fonte_fora_do_ar_nao_derruba_o_total_e_avisa(self):
        res = [("meli01", "Mercado Livre", (1000.0, 10, 12), None, 800.0), ("amazon01", "Amazon", (200.0, 2, 2), None, 250.0),
               ("shopee", "Shopee", None, "ErroShopee: sem autorização", None)]
        txt = faturamento.formatar("7d", "25/11 a 01/12", res)
        self.assertIn("Mercado Livre: R$ 1.000,00 (10 pedidos) ▲ +25,0%", txt)
        self.assertIn("Amazon: R$ 200,00 (2 pedidos) ▼ -20,0%", txt)
        self.assertIn("Shopee: indisponível", txt)
        self.assertIn("TOTAL (sem Magalu): R$ 1.200,00 ▲ +14,3%", txt)
        self.assertIn("▲▼ = contra os 7 dias anteriores", txt)
        self.assertIn("1 fonte(s) indisponível(is): o total está incompleto", txt)
        self.assertIn("Magalu: sem integração", txt)

    def test_seta(self):
        self.assertEqual(faturamento.seta(110, 100), " ▲ +10,0%")
        self.assertEqual(faturamento.seta(90, 100), " ▼ -10,0%")
        self.assertEqual(faturamento.seta(100.5, 100), " ▬ estável")
        self.assertEqual(faturamento.seta(50, 0), " ▲ novo")
        self.assertEqual(faturamento.seta(50, None), "")

    def test_base_7d_e_a_semana_anterior(self):
        ini = datetime(2026, 11, 25, tzinfo=BRT)
        fim = datetime(2026, 12, 2, tzinfo=BRT)
        chamadas = []
        fn = lambda i, f: chamadas.append((i, f)) or (700.0, 1, 1)   # noqa: E731
        self.assertEqual(faturamento.valor_base("7d", fn, ini, fim), 700.0)
        self.assertEqual(chamadas, [(datetime(2026, 11, 18, tzinfo=BRT), ini)])

    def test_base_de_hoje_e_a_media_dos_7_dias_no_mesmo_horario(self):
        ini = datetime(2026, 12, 2, 0, 0, tzinfo=BRT)
        fim = datetime(2026, 12, 2, 16, 13, tzinfo=BRT)
        janelas = []
        def fn(i, f):
            janelas.append((i, f))
            return (100.0 * len(janelas), 1, 1)                  # 100, 200, ... 700 -> média 400
        self.assertEqual(faturamento.valor_base("hoje", fn, ini, fim), 400.0)
        self.assertEqual(len(janelas), 7)
        self.assertEqual((janelas[0][0].day, janelas[0][1].hour, janelas[0][1].minute), (1, 16, 13))   # ontem 00:00 a 16:13
        self.assertEqual(janelas[6][0].day, 25)

    def test_sem_base_mostra_valor_sem_seta(self):
        res = [("meli01", "Mercado Livre", (1000.0, 10, 12), None, None)]
        txt = faturamento.formatar("hoje", "hoje 02/12 até 16:13", res)
        self.assertIn("Mercado Livre: R$ 1.000,00 (10 pedidos)\n", txt)
        self.assertIn("no mesmo horário", txt)

    def test_modulo_so_le_nunca_escreve_em_plataforma(self):
        with open(faturamento.__file__, encoding="utf-8") as f:
            src = f.read()
        for proibido in (".post(", ".put(", ".delete(", ".patch("):
            self.assertNotIn(proibido, src.replace("http.get(", ""))


class ReposicaoFba(unittest.TestCase):
    def r(self, itens):
        return {"conta": "amazon01", "meta_dias": 30.0, "itens": itens}

    def test_lista_so_sku_e_quantidade_de_quem_precisa_repor(self):
        itens = [{"sku": "A-FBA", "sugestao": 40, "situacao": "REPOR"}, {"sku": "B-FBA", "sugestao": 0, "situacao": "OK"},
                 {"sku": "C-FBA", "sugestao": 12, "situacao": "RUPTURA"}]
        txt = reposicao_fba.formatar(self.r(itens))
        self.assertIn("A-FBA → 40 un", txt)
        self.assertIn("C-FBA → 12 un", txt)
        self.assertNotIn("B-FBA", txt)
        self.assertIn("meta 30 dias", txt)
        self.assertIn("7d×60% + 30d×40%", txt)
        self.assertIn("2 SKUs a repor, 52 unidades", txt)
        self.assertIn("ruptura agora: 1", txt)

    def test_asin_com_dois_skus_fba_mostra_o_principal_e_avisa_o_irmao(self):
        item = {"sku": "KIT-FACA6-amadeirado + FAC6AMAD-FBA", "skus": ["FAC6AMAD-FBA", "KIT-FACA6-amadeirado"], "sugestao": 8, "situacao": "REPOR"}
        txt = reposicao_fba.formatar(self.r([item]))
        self.assertIn("FAC6AMAD-FBA (mesmo ASIN: KIT-FACA6-amadeirado) → 8 un", txt)

    def test_nada_a_repor(self):
        self.assertIn("Nada a repor", reposicao_fba.formatar(self.r([{"sku": "A", "sugestao": 0, "situacao": "OK"}])))

    def test_meta_padrao_e_30(self):
        self.assertEqual(reposicao_fba.META_PADRAO, 30)


class AdsTelegram(unittest.TestCase):
    def test_resumo_curto_leva_cabecalho_e_top_termos_e_avisa_do_email(self):
        texto = "\n".join(["LEITURA GERAL - amazon01 - últimos 7 dias - SOMENTE LEITURA, nada foi gravado",
                           "Campanhas lidas: 10 | gasto R$ 100,00", "", "... corpo longo ...",
                           "TERMOS QUE MAIS GASTARAM SEM VENDER (candidatos a negativar)"] + [f"- termo{i}" for i in range(9)])
        r = ads_telegram.resumo(texto)
        self.assertIn("📊 LEITURA GERAL - amazon01", r)
        self.assertNotIn("SOMENTE LEITURA", r)
        self.assertIn("- termo4", r)
        self.assertNotIn("- termo5", r)
        self.assertIn("e-mail", r)
        self.assertNotIn("corpo longo", r)


if __name__ == "__main__":
    unittest.main()
