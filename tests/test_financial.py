import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from app import main
from app.services.financial_exports import build_financial_pdf, build_financial_xlsx


def sample_financial_data():
    return {
        "barbearia_nome": "BlackBarber",
        "periodo_label": "07/2026",
        "faturamento_servicos": 1500,
        "faturamento_produtos": 300,
        "faturamento_total": 1800,
        "comissoes": 600,
        "custos_produtos": 120,
        "despesas_total": 400,
        "lucro_liquido": 680,
        "margem_liquida": 37.777,
        "atendimentos": 2,
        "atendimentos_detalhes": [
            {
                "data_hora": datetime(2026, 7, 10, 10),
                "cliente_nome": "Cliente Teste",
                "servico": "Corte",
                "barbeiro_nome": "Mateus",
                "preco": Decimal("50"),
                "comissao": Decimal("20"),
            }
        ],
        "vendas_detalhes": [
            {
                "criado_em": datetime(2026, 7, 10, 11, tzinfo=timezone.utc),
                "produto_nome": "Pomada",
                "quantidade": 2,
                "preco_unitario": Decimal("30"),
                "total_venda": Decimal("60"),
                "total_custo": Decimal("24"),
            }
        ],
        "despesas": [
            {
                "data": date(2026, 7, 5),
                "descricao": "Energia",
                "categoria_label": "Energia",
                "valor": Decimal("400"),
                "recorrente": True,
                "observacao": "",
            }
        ],
    }


class FinancialCalculationTests(unittest.TestCase):
    @patch("app.main.all_rows")
    @patch("app.main.one")
    def test_custom_commission_includes_saturday_and_scopes_both_queries(self, one, rows):
        one.side_effect = [{"nome": "Central"}, {"nome": "João"}]
        rows.side_effect = [[{"preco": Decimal("30"), "comissao": Decimal("12")},
                             {"preco": Decimal("45"), "comissao": Decimal("18"), "pagamento_pendente": True}], []]
        monday, saturday = date(2025, 12, 29), date(2026, 1, 3)
        result = main.financial_data(7, 1, None, 5, "personalizado", monday, saturday)
        self.assertEqual(result["comissoes"], 30)
        self.assertEqual(result["atendimentos"], 2)
        self.assertEqual(result["periodo_label"], "29/12/2025 a 03/01/2026")
        self.assertEqual(result["profissional"], "João")
        self.assertEqual(rows.call_count, 2)
        for call in rows.call_args_list:
            sql, args = call.args
            self.assertIn("a.data_hora>=%s AND a.data_hora<%s", sql)
            self.assertIn("a.status IN ('concluido','realizado')", sql)
            self.assertIn("a.barbeiro_id=%s", sql)
            self.assertEqual(args, (7, monday, date(2026, 1, 4), 5))

    @patch("app.main.all_rows", return_value=[])
    @patch("app.main.one", return_value={"nome": "Central"})
    def test_single_day_and_empty_team_including_expenses(self, one, rows):
        day = date(2026, 1, 31)
        result = main.financial_data(7, 1, None, None, "personalizado", day, day)
        self.assertEqual(result["comissoes"], 0)
        self.assertEqual(rows.call_count, 3)
        for call in rows.call_args_list:
            self.assertEqual(call.args[1], (7, day, date(2026, 2, 1)))

    def test_invalid_range_cannot_fall_back_to_month(self):
        day = date(2026, 1, 1)
        for start, end in [(None, day), (day, None), (date(2026, 1, 2), day), (day, date.max)]:
            with self.subTest(start=start, end=end), self.assertRaises(main.HTTPException) as error:
                main.financial_data(7, 1, 2026, None, "personalizado", start, end)
            self.assertEqual(error.exception.status_code, 422)

    @patch("app.main.all_rows", return_value=[])
    @patch("app.main.one", return_value={"nome": "Central"})
    def test_month_and_year_keep_exclusive_end(self, one, rows):
        for period, month in [("mensal", 12), ("anual", 1)]:
            result = main.financial_data(7, 12, 2026, periodo=period)
            self.assertEqual(result["inicio"], date(2026, month, 1))
            self.assertEqual(result["fim"], date(2027, 1, 1))

    @patch("app.main.all_rows")
    @patch("app.main.one", return_value={"nome": "BlackBarber"})
    def test_net_profit_deducts_commissions_costs_and_expenses(self, _shop, rows):
        rows.side_effect = [
            [{"preco": Decimal("1000"), "comissao": Decimal("400")}],
            [{"total_venda": Decimal("200"), "total_custo": Decimal("80")}],
            [{"valor": Decimal("300"), "categoria": "energia"}],
        ]
        result = main.financial_data(7, 7, 2026)
        self.assertEqual(result["faturamento_total"], 1200)
        self.assertEqual(result["lucro_liquido"], 420)
        self.assertEqual(result["margem_liquida"], 35)

    @patch("app.main.all_rows")
    @patch("app.main.one", return_value={"nome": "BlackBarber"})
    def test_totals_separate_payment_methods_and_unrecorded_appointments(self, _shop, rows):
        services = [{"preco": Decimal(amount), "comissao": Decimal(0), "forma_pagamento": method}
                    for amount, method in [("15.50", "pix"), ("10", "pix"), ("20", "dinheiro"),
                                           ("35", "cartao"), ("40", None)]]
        services.append({"preco": Decimal("30"), "comissao": Decimal(0), "pagamento_pendente": True})
        rows.side_effect = [
            services,
            [{"total_venda": Decimal("19"), "total_custo": Decimal(0)}],
            [],
        ]
        result = main.financial_data(7, 7, 2026)
        self.assertEqual(result["recebimentos_servicos"],
                         {"pix": Decimal("25.50"), "dinheiro": 20, "cartao": 35,
                          "sem_registro": 40, "pendente": 30})
        self.assertEqual(sum(result["recebimentos_servicos"].values()), result["faturamento_servicos"])

    @patch.dict("os.environ", {"APP_TIMEZONE": "America/Fortaleza"})
    @patch("app.main.local_now", return_value=datetime(2026, 12, 4, 12))
    @patch("app.main.all_rows")
    def test_daily_cash_separates_pending_and_scopes_paid_interval_to_local_day(self, rows, _now):
        paid = {"id": 11, "preco": Decimal("25.50"), "forma_pagamento": "pix", "pagamento_pendente": False}
        pending = {"id": 12, "preco": Decimal("50"), "forma_pagamento": None, "pagamento_pendente": True}
        rows.return_value = [paid, pending]
        result = main.daily_cash({"barbearia_id": 7, "barbeiro_id": 3})
        self.assertEqual(result, {"data": date(2026, 12, 4), "recebido": Decimal("25.50"),
            "a_receber": 50, "por_forma": {"pix": Decimal("25.50"), "dinheiro": 0, "cartao": 0},
            "recebimentos": [paid], "pendencias": [pending]})
        sql, (shop, start, end, barber) = rows.call_args.args
        self.assertEqual((shop, barber), (7, 3))
        self.assertEqual(start.astimezone(timezone.utc), datetime(2026, 12, 4, 3, tzinfo=timezone.utc))
        self.assertEqual(end.astimezone(timezone.utc), datetime(2026, 12, 5, 3, tzinfo=timezone.utc))
        self.assertIn("COALESCE(a.pago_em,a.concluido_em) >= %s", sql)
        self.assertIn("COALESCE(a.pago_em,a.concluido_em) < %s", sql)
        self.assertIn("AND a.barbeiro_id=%s", sql)


    @patch.dict("os.environ", {"APP_TIMEZONE": "America/Fortaleza"})
    @patch("app.main.all_rows", return_value=[])
    def test_selected_cash_day_preserves_local_boundaries_and_access_scope(self, rows):
        selected = date(2026, 11, 30)
        result = main.daily_cash({"barbearia_id": 7, "barbeiro_id": 3}, data=selected)
        self.assertEqual(result["data"], selected)
        sql, params = rows.call_args.args
        self.assertEqual(params[0], 7)
        self.assertEqual(params[-1], 3)
        self.assertEqual(params[1].astimezone(timezone.utc), datetime(2026, 11, 30, 3, tzinfo=timezone.utc))
        self.assertEqual(params[2].astimezone(timezone.utc), datetime(2026, 12, 1, 3, tzinfo=timezone.utc))
        self.assertIn("a.pagamento_pendente OR", sql)



class FinancialExportTests(unittest.TestCase):
    @patch("app.main.require_plan")
    @patch("app.main.all_rows", return_value=[])
    @patch("app.main.one", return_value={"nome": "Leonardo"})
    def test_range_export_names_and_scope(self, one, rows, plan):
        filters = dict(periodo="personalizado", mes=1, ano=None, barbeiro_id=5,
                       data_inicio=date(2025, 12, 29), data_fim=date(2026, 1, 3))
        for format_name, export in [("xlsx", main.export_financial_xlsx), ("pdf", main.export_financial_pdf)]:
            response = export(filters, {"barbearia_id": 7})
            self.assertIn(f"financeiro-2025-12-29-a-2026-01-03.{format_name}", response.headers["Content-Disposition"])
            if format_name == "xlsx":
                with ZipFile(BytesIO(response.body)) as workbook:
                    strings = workbook.read("xl/sharedStrings.xml").decode()
                    self.assertIn("29/12/2025 a 03/01/2026 — Leonardo", strings)
            else:
                self.assertTrue(response.body.startswith(b"%PDF"))
        self.assertEqual(plan.call_count, 2)

    def test_xlsx_contains_expected_financial_sheets(self):
        content = build_financial_xlsx(sample_financial_data())
        self.assertTrue(content.startswith(b"PK"))
        with ZipFile(BytesIO(content)) as archive:
            workbook_xml = archive.read("xl/workbook.xml").decode("utf-8")
        for name in ("Resumo", "Atendimentos", "Produtos", "Despesas"):
            self.assertIn(f'name="{name}"', workbook_xml)

    def test_pdf_is_generated_with_financial_summary(self):
        content = build_financial_pdf(sample_financial_data())
        self.assertTrue(content.startswith(b"%PDF"))
        self.assertGreater(len(content), 2000)


if __name__ == "__main__":
    unittest.main()
