import importlib.util
import io
import logging
import pathlib
import sys
import unittest
from datetime import datetime
from decimal import Decimal
from unittest import mock

from ofxstatement.exceptions import ParseError
from ofxstatement.ofx import OfxWriter
from ofxstatement.ui import UI


def _load_paypal_module():
    path = (
        pathlib.Path(__file__).resolve().parent.parent
        / "src"
        / "ofxstatement"
        / "plugins"
        / "paypal.py"
    )
    spec = importlib.util.spec_from_file_location("paypal_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["paypal_under_test"] = module
    spec.loader.exec_module(module)
    return module


_paypal = _load_paypal_module()
PayPalParser = _paypal.PayPalParser
DEFAULT_ACCOUNT_ID = _paypal.DEFAULT_ACCOUNT_ID

# Synthetic fixtures below intentionally use static Balance=90,00 across rows,
# which trips the real balance-consistency sanity check. Silence the plugin's
# logger so the test output stays clean; actual parse behaviour is still
# exercised.
logging.getLogger(_paypal.__name__).setLevel(logging.CRITICAL)


ENGLISH_HEADER = [
    "Date",
    "Time",
    "Time Zone",
    "Description",
    "Currency",
    "Gross",
    "Fee",
    "Net",
    "Balance",
    "Transaction ID",
    "From Email Address",
    "Name",
    "Bank Name",
    "Bank Account",
    "Deliver And Handling Fees",
    "Sales Tax",
    "Invoice Number",
    "Reference Txn ID",
]

GERMAN_HEADER = [
    "Datum",
    "Uhrzeit",
    "Zeitzone",
    "Beschreibung",
    "Waehrung",
    "Brutto",
    "Entgelt",
    "Netto",
    "Guthaben",
    "Transaktionscode",
    "Absender E-Mail-Adresse",
    "Name",
    "Name der Bank",
    "Bankkonto",
    "Versand- und Bearbeitungsgebuehr",
    "Umsatzsteuer",
    "Rechnungsnummer",
    "Zugehoeriger Transaktionscode",
]


def _row(**overrides):
    defaults = {
        "Date": "02/01/2025",
        "Time": "10:00:00",
        "Time Zone": "UTC",
        "Description": "Synthetic payment",
        "Currency": "EUR",
        "Gross": "-10,00",
        "Fee": "0,00",
        "Net": "-10,00",
        "Balance": "90,00",
        "Transaction ID": "TXN0000000000001",
        "From Email Address": "payer@example.invalid",
        "Name": "Example Merchant",
        "Bank Name": "",
        "Bank Account": "",
        "Deliver And Handling Fees": "0,00",
        "Sales Tax": "0,00",
        "Invoice Number": "INV-1",
        "Reference Txn ID": "",
    }
    defaults.update(overrides)
    cells = [f'"{defaults[c]}"' for c in ENGLISH_HEADER]
    return ",".join(cells)


def _csv(*rows, header=None):
    header = header if header is not None else ENGLISH_HEADER
    header_line = ",".join(f'"{c}"' for c in header)
    return "\n".join([header_line, *rows]) + "\n"


def _parser(csv_text, date_format="%d/%m/%Y", account="ACC1", currency="EUR"):
    return PayPalParser(io.StringIO(csv_text), date_format, account, currency)


def _parse_and_validate(parser):
    # Statement.assert_valid() sums every line.amount regardless of currency.
    # If the plugin leaves non-statement-currency rows in stmt.lines, that
    # sum diverges from start/end_balance and the CLI rejects the OFX.
    # Running it here pins the cross-currency invariant at unit-test time
    # rather than at runtime.
    stmt = parser.parse()
    stmt.assert_valid()
    return stmt


class HeaderValidationTests(unittest.TestCase):

    def test_empty_file_raises(self):
        parser = _parser("")
        with self.assertRaises(ParseError) as ctx:
            parser.parse()
        self.assertIn("empty", str(ctx.exception).lower())

    def test_too_few_columns_raises(self):
        short_header = ",".join(f'"{c}"' for c in ENGLISH_HEADER[:5])
        parser = _parser(short_header + "\n")
        with self.assertRaises(ParseError) as ctx:
            parser.parse()
        msg = str(ctx.exception).lower()
        self.assertIn("expected", msg)
        self.assertIn("columns", msg)

    def test_too_many_columns_raises(self):
        long_header = ",".join(f'"{c}"' for c in ENGLISH_HEADER + ["Extra"])
        parser = _parser(long_header + "\n")
        with self.assertRaises(ParseError):
            parser.parse()

    def test_localized_header_accepted(self):
        parser = _parser(_csv(header=GERMAN_HEADER))
        stmt = _parse_and_validate(parser)
        self.assertEqual(len(stmt.lines), 0)


class ParseRecordTests(unittest.TestCase):

    def test_parse_logs_plugin_version_first(self):
        # First INFO line lets the user verify which checkout / install is
        # actually running without resorting to `pip show`.
        parser = _parser(_csv(_row()))
        with self.assertLogs(_paypal.__name__, level="INFO") as cm:
            parser.parse()
        first = cm.records[0]
        self.assertIn("ofxstatement-paypal-2 version", first.getMessage())

    def test_single_payment_parses(self):
        parser = _parser(_csv(_row()))
        stmt = _parse_and_validate(parser)
        self.assertEqual(len(stmt.lines), 1)
        line = stmt.lines[0]
        self.assertEqual(line.id, "TXN0000000000001")
        self.assertEqual(line.date, datetime(2025, 1, 2))
        self.assertEqual(line.amount, Decimal("-10.00"))
        self.assertEqual(line.fee, Decimal("0.00"))
        self.assertEqual(line.currency.symbol, "EUR")
        self.assertEqual(line.refnum, "INV-1")

    def test_negative_amount_is_payment(self):
        parser = _parser(_csv(_row(Net="-10,00")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].trntype, "PAYMENT")

    def test_positive_amount_is_directdep(self):
        parser = _parser(_csv(_row(Net="25,50", Gross="25,50", Balance="125,50")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].trntype, "DIRECTDEP")

    def test_bank_transaction_is_xfer(self):
        parser = _parser(
            _csv(
                _row(
                    **{
                        "Bank Name": "Example Bank",
                        "Bank Account": "DE00 0000 0000 0000",
                    }
                )
            )
        )
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].trntype, "XFER")

    def test_comma_decimal_separator(self):
        parser = _parser(_csv(_row(Net="-1234,56", Fee="-1,23")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].amount, Decimal("-1234.56"))
        self.assertEqual(stmt.lines[0].fee, Decimal("-1.23"))

    def test_nbsp_stripped_from_amount(self):
        parser = _parser(_csv(_row(Net="-1\xa0234,56")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].amount, Decimal("-1234.56"))

    def test_european_dot_thousands_separator(self):
        parser = _parser(_csv(_row(Net="-1.090,00", Balance="-1.090,00")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].amount, Decimal("-1090.00"))

    def test_us_comma_thousands_separator(self):
        parser = _parser(_csv(_row(Net="-1,234.56", Balance="-1,234.56")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].amount, Decimal("-1234.56"))

    def test_amount_without_thousands_separator(self):
        parser = _parser(_csv(_row(Net="-1234,56")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].amount, Decimal("-1234.56"))

    def test_start_balance_derived_from_first_row(self):
        row = _row(Net="-10,00", Balance="90,00")
        parser = _parser(_csv(row))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.start_balance, Decimal("100.00"))
        self.assertEqual(stmt.start_date, datetime(2025, 1, 2))

    def test_end_balance_accumulates(self):
        rows = [
            _row(
                Net="-10,00",
                Balance="90,00",
                **{"Transaction ID": "TXN001", "Date": "02/01/2025"},
            ),
            _row(
                Net="5,00",
                Gross="5,00",
                Balance="95,00",
                **{"Transaction ID": "TXN002", "Date": "03/01/2025"},
            ),
        ]
        parser = _parser(_csv(*rows))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.start_balance, Decimal("100.00"))
        self.assertEqual(stmt.end_balance, Decimal("95.00"))
        self.assertEqual(stmt.end_date, datetime(2025, 1, 3))

    def test_memo_contains_populated_fields_only(self):
        parser = _parser(
            _csv(
                _row(
                    Name="Example Merchant",
                    Description="Synthetic payment",
                    **{"Invoice Number": "INV-1", "From Email Address": ""},
                )
            )
        )
        stmt = _parse_and_validate(parser)
        memo = stmt.lines[0].memo
        # Name is in payee, not memo, to avoid Beschreibung/Buchungstext duplication.
        self.assertNotIn("Name:", memo)
        self.assertIn("Description:Synthetic payment", memo)
        self.assertIn("Invoice Number:INV-1", memo)
        self.assertNotIn("From Email Address:", memo)

    def test_payee_uses_name_when_populated(self):
        parser = _parser(
            _csv(
                _row(
                    Name="Example Merchant",
                    Description="Zahlung im Einzugsverfahren mit Zahlungsrechnung",
                )
            )
        )
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].payee, "Example Merchant")

    def test_payee_falls_back_to_description_when_name_empty(self):
        parser = _parser(
            _csv(
                _row(
                    Name="",
                    Description="Bankgutschrift auf PayPal-Konto",
                )
            )
        )
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].payee, "Bankgutschrift auf PayPal-Konto")

    def test_description_not_duplicated_in_memo_when_used_as_payee(self):
        parser = _parser(
            _csv(
                _row(
                    Name="",
                    Description="Bankgutschrift auf PayPal-Konto",
                )
            )
        )
        stmt = _parse_and_validate(parser)
        # Description is in payee as the fallback; shouldn't also appear in memo.
        self.assertNotIn("Description:", stmt.lines[0].memo)

    def test_dot_date_format_via_config(self):
        parser = _parser(_csv(_row(Date="02.01.2025")), date_format="%d.%m.%Y")
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.lines[0].date, datetime(2025, 1, 2))

    def test_empty_statement_does_not_crash(self):
        parser = _parser(_csv())
        stmt = _parse_and_validate(parser)
        self.assertEqual(len(stmt.lines), 0)
        self.assertIsNone(stmt.end_date)


class AutoDetectionTests(unittest.TestCase):

    def _auto_parser(self, csv_text, date_format=None, currency=None, account=None):
        return PayPalParser(io.StringIO(csv_text), date_format, account, currency)

    def test_detects_dot_dmy_format(self):
        parser = self._auto_parser(_csv(_row(Date="02.01.2025")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(parser.date_format, "%d.%m.%Y")
        self.assertEqual(stmt.lines[0].date, datetime(2025, 1, 2))

    def test_detects_iso_format(self):
        parser = self._auto_parser(_csv(_row(Date="2025-01-02")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(parser.date_format, "%Y-%m-%d")
        self.assertEqual(stmt.lines[0].date, datetime(2025, 1, 2))

    def test_detects_slash_dmy_when_day_gt_12(self):
        rows = [
            _row(Date="01/01/2025", **{"Transaction ID": "T1"}),
            _row(Date="13/06/2025", Balance="80,00", **{"Transaction ID": "T2"}),
        ]
        parser = self._auto_parser(_csv(*rows))
        parser.parse()
        self.assertEqual(parser.date_format, "%d/%m/%Y")

    def test_detects_slash_mdy_when_second_slot_gt_12(self):
        rows = [
            _row(Date="01/01/2025", **{"Transaction ID": "T1"}),
            _row(Date="06/13/2025", Balance="80,00", **{"Transaction ID": "T2"}),
        ]
        parser = self._auto_parser(_csv(*rows))
        parser.parse()
        self.assertEqual(parser.date_format, "%m/%d/%Y")

    def test_slash_ambiguous_defaults_to_dmy(self):
        parser = self._auto_parser(_csv(_row(Date="01/02/2025")))
        parser.parse()
        self.assertEqual(parser.date_format, "%d/%m/%Y")

    def test_ambiguous_slash_with_usd_currency_picks_mdy(self):
        parser = self._auto_parser(_csv(_row(Date="01/02/2025", Currency="USD")))
        parser.parse()
        self.assertEqual(parser.date_format, "%m/%d/%Y")

    def test_ambiguous_slash_with_non_usd_currency_stays_dmy(self):
        parser = self._auto_parser(_csv(_row(Date="01/02/2025", Currency="GBP")))
        parser.parse()
        self.assertEqual(parser.date_format, "%d/%m/%Y")

    def test_unambiguous_dmy_beats_usd_currency_hint(self):
        rows = [
            _row(Date="01/01/2025", Currency="USD", **{"Transaction ID": "T1"}),
            _row(
                Date="13/06/2025",
                Currency="USD",
                Balance="80,00",
                **{"Transaction ID": "T2"},
            ),
        ]
        parser = self._auto_parser(_csv(*rows))
        parser.parse()
        self.assertEqual(parser.date_format, "%d/%m/%Y")

    def test_ini_override_beats_autodetect(self):
        parser = self._auto_parser(
            _csv(_row(Date="06/13/2025")),
            date_format="%m/%d/%Y",
        )
        stmt = _parse_and_validate(parser)
        self.assertEqual(parser.date_format, "%m/%d/%Y")
        self.assertEqual(stmt.lines[0].date, datetime(2025, 6, 13))

    def test_detects_single_currency(self):
        parser = self._auto_parser(_csv(_row(Currency="USD")))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.currency, "USD")

    def test_multiple_currencies_without_filter_raises(self):
        rows = [
            _row(Currency="EUR", **{"Transaction ID": "T1"}),
            _row(Currency="EUR", **{"Transaction ID": "T2"}),
            _row(Currency="USD", **{"Transaction ID": "T3"}),
        ]
        parser = self._auto_parser(_csv(*rows))
        with self.assertRaises(ParseError) as ctx:
            parser.parse()
        msg = str(ctx.exception)
        self.assertIn("multiple currencies", msg)
        self.assertIn("EUR=2", msg)
        self.assertIn("USD=1", msg)
        self.assertIn("default_currency", msg)

    def test_filter_keeps_only_target_currency(self):
        rows = [
            _row(Currency="EUR", **{"Transaction ID": "T1"}),
            _row(Currency="EUR", **{"Transaction ID": "T2"}),
            _row(Currency="USD", **{"Transaction ID": "T3"}),
        ]
        parser = self._auto_parser(_csv(*rows), currency="USD")
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.currency, "USD")
        self.assertEqual([line.id for line in stmt.lines], ["T3"])

    def test_filter_currency_not_in_file_warns(self):
        rows = [
            _row(Currency="EUR", **{"Transaction ID": "T1"}),
            _row(Currency="USD", **{"Transaction ID": "T2"}),
        ]
        parser = self._auto_parser(_csv(*rows), currency="GBP")
        with self.assertLogs(_paypal.__name__, level="WARNING") as cm:
            stmt = _parse_and_validate(parser)
        self.assertEqual(len(stmt.lines), 0)
        self.assertTrue(
            any("default_currency=GBP is not present" in msg for msg in cm.output),
            cm.output,
        )

    def test_missing_currency_raises(self):
        parser = self._auto_parser(_csv(_row(Currency="")))
        with self.assertRaises(ParseError) as ctx:
            parser.parse()
        self.assertIn("currency", str(ctx.exception).lower())

    def test_configured_currency_beats_autodetect(self):
        parser = self._auto_parser(_csv(_row(Currency="USD")), currency="GBP")
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.currency, "GBP")

    def test_default_account_id_when_not_configured(self):
        parser = self._auto_parser(_csv(_row()))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.account_id, DEFAULT_ACCOUNT_ID)

    def test_configured_account_beats_default(self):
        parser = self._auto_parser(_csv(_row()), account="MyPayPal")
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.account_id, "MyPayPal")


class ChronologicalSortTests(unittest.TestCase):

    def _parser(self, csv_text, date_format="%d/%m/%Y"):
        return PayPalParser(io.StringIO(csv_text), date_format, "ACC", "EUR")

    def test_reversed_rows_are_sorted(self):
        earliest = _row(
            Date="02/01/2025",
            Time="10:00:00",
            Net="-10,00",
            Balance="90,00",
            **{"Transaction ID": "FIRST"},
        )
        latest = _row(
            Date="10/01/2025",
            Time="10:00:00",
            Net="5,00",
            Gross="5,00",
            Balance="95,00",
            **{"Transaction ID": "SECOND"},
        )
        parser = self._parser(_csv(latest, earliest))
        stmt = _parse_and_validate(parser)
        self.assertEqual([sl.id for sl in stmt.lines], ["FIRST", "SECOND"])

    def test_start_balance_uses_chronologically_earliest_row(self):
        earliest = _row(
            Date="02/01/2025",
            Time="10:00:00",
            Net="-10,00",
            Balance="90,00",
            **{"Transaction ID": "FIRST"},
        )
        latest = _row(
            Date="10/01/2025",
            Time="10:00:00",
            Net="5,00",
            Gross="5,00",
            Balance="95,00",
            **{"Transaction ID": "SECOND"},
        )
        parser = self._parser(_csv(latest, earliest))
        stmt = _parse_and_validate(parser)
        self.assertEqual(stmt.start_balance, Decimal("100.00"))
        self.assertEqual(stmt.start_date, datetime(2025, 1, 2))

    def test_same_day_rows_sorted_by_time(self):
        # Balances follow the chronological order (100 → 90 → 80).
        later_time = _row(
            Date="02/01/2025",
            Time="15:00:00",
            Balance="80,00",
            **{"Transaction ID": "LATER"},
        )
        earlier_time = _row(
            Date="02/01/2025",
            Time="09:00:00",
            Balance="90,00",
            **{"Transaction ID": "EARLIER"},
        )
        parser = self._parser(_csv(later_time, earlier_time))
        stmt = _parse_and_validate(parser)
        self.assertEqual([sl.id for sl in stmt.lines], ["EARLIER", "LATER"])

    def test_already_sorted_rows_preserve_order(self):
        rows = [
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
            _row(Date="03/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
            _row(Date="04/01/2025", Balance="70,00", **{"Transaction ID": "C"}),
        ]
        parser = self._parser(_csv(*rows))
        stmt = _parse_and_validate(parser)
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C"])


class CurrencyConversionTests(unittest.TestCase):
    """PayPal exports a foreign-currency purchase as four rows; the parser
    collapses the redundant foreign zero-conversion and annotates the
    statement-currency merchant-debit row with orig_currency metadata."""

    @staticmethod
    def _conversion_rows(anchor_id="ANCHOR_USD_CHARGE"):
        # USD charge (anchor) — foreign currency, -12.95 USD
        charge = _row(
            Date="02/01/2025",
            Time="10:00:00",
            Currency="USD",
            Gross="-12,95",
            Net="-12,95",
            Balance="-12,95",
            **{
                "Transaction ID": anchor_id,
                "Reference Txn ID": "B-EXT-BILLING-AGREEMENT",
            },
        )
        # USD zero-conversion — same currency, opposite sign, cancels anchor
        zero_usd = _row(
            Date="02/01/2025",
            Time="10:00:01",
            Currency="USD",
            Gross="12,95",
            Net="12,95",
            Balance="0,00",
            **{
                "Transaction ID": "USD_ZERO_CONV",
                "Reference Txn ID": anchor_id,
                "Name": "",
            },
        )
        # EUR bank credit — statement currency, positive (opposite sign of anchor)
        bank_credit = _row(
            Date="02/01/2025",
            Time="10:00:02",
            Currency="EUR",
            Gross="12,98",
            Net="12,98",
            Balance="12,98",
            **{
                "Transaction ID": "EUR_BANK_CREDIT",
                "Reference Txn ID": anchor_id,
                "Name": "",
            },
        )
        # EUR merchant debit — statement currency, negative, no Bank Name
        merchant_debit = _row(
            Date="02/01/2025",
            Time="10:00:03",
            Currency="EUR",
            Gross="-12,98",
            Net="-12,98",
            Balance="0,00",
            **{
                "Transaction ID": "EUR_MERCHANT_DEBIT",
                "Reference Txn ID": anchor_id,
                "Name": "Foreign Merchant",
            },
        )
        return [charge, zero_usd, bank_credit, merchant_debit]

    def test_multi_currency_balance_uses_statement_currency_only(self):
        # Mix: a real EUR expense + an isolated USD charge whose running
        # USD balance would corrupt start/end_balance if not filtered.
        eur_expense = _row(
            Date="03/01/2025",
            Currency="EUR",
            Gross="-5,00",
            Net="-5,00",
            Balance="-5,00",
            **{"Transaction ID": "EUR_REAL"},
        )
        usd_charge = _row(
            Date="04/01/2025",
            Currency="USD",
            Gross="-20,00",
            Net="-20,00",
            Balance="-20,00",
            **{"Transaction ID": "USD_ISOLATED"},
        )
        parser = _parser(_csv(eur_expense, usd_charge), currency="EUR")
        stmt = _parse_and_validate(parser)
        # start_balance derived from the EUR row only: -5 - (-5) = 0
        self.assertEqual(stmt.start_balance, Decimal("0"))
        # end_balance = 0 + (-5 EUR); the USD -20 must NOT be included
        self.assertEqual(stmt.end_balance, Decimal("-5"))

    def test_foreign_conversion_pair_collapses(self):
        rows = self._conversion_rows()
        parser = _parser(_csv(*rows), currency="EUR")
        stmt = _parse_and_validate(parser)
        ids = [sl.id for sl in stmt.lines]
        # Anchor + zero-conversion are both dropped (they cancel in a
        # foreign sub-balance and would corrupt the core's cross-currency
        # amount sum). Only the EUR legs survive; the merchant-debit
        # carries orig_currency so the foreign charge is still visible
        # in the OFX via <ORIGCURRENCY>/<CURRATE>.
        self.assertNotIn("ANCHOR_USD_CHARGE", ids)
        self.assertNotIn("USD_ZERO_CONV", ids)
        self.assertIn("EUR_BANK_CREDIT", ids)
        self.assertIn("EUR_MERCHANT_DEBIT", ids)
        self.assertEqual(len(stmt.lines), 2)

    def test_orig_currency_annotated_on_merchant_debit(self):
        rows = self._conversion_rows()
        parser = _parser(_csv(*rows), currency="EUR")
        stmt = _parse_and_validate(parser)
        merchant_debit = next(sl for sl in stmt.lines if sl.id == "EUR_MERCHANT_DEBIT")
        self.assertIsNotNone(merchant_debit.orig_currency)
        self.assertEqual(merchant_debit.orig_currency.symbol, "USD")
        # OFX CURRATE = statement/symbol = |12.98 EUR| / |12.95 USD|
        self.assertEqual(
            merchant_debit.orig_currency.rate,
            Decimal("12.98") / Decimal("12.95"),
        )
        # The bank-credit leg (also EUR) must not carry orig_currency —
        # only the merchant-debit is annotated.
        bank_credit = next(sl for sl in stmt.lines if sl.id == "EUR_BANK_CREDIT")
        self.assertIsNone(bank_credit.orig_currency)

    def test_multiple_conversion_groups_pass_core_validation(self):
        # Regression for a real 2025 PayPal export that validated at the
        # EUR-only running total (the plugin's own check) but failed the
        # core's cross-currency amount sum: surviving foreign-currency
        # anchor rows from N>1 conversion groups aggregated into a non-
        # zero "total" that the core compared against start==end==0.
        #
        # With two groups, the anchors sum to -25.93 USD. Pre-fix, that
        # sum contaminated stmt.lines and raised ValidationError. This
        # test pins that it no longer does.
        def _group(anchor_id, bank_credit_id, debit_id, date):
            return [
                _row(
                    Date=date,
                    Time="10:00:00",
                    Currency="USD",
                    Gross="-12,95",
                    Net="-12,95",
                    Balance="-12,95",
                    **{"Transaction ID": anchor_id, "Reference Txn ID": "B-EXT"},
                ),
                _row(
                    Date=date,
                    Time="10:00:01",
                    Currency="USD",
                    Gross="12,95",
                    Net="12,95",
                    Balance="0,00",
                    **{
                        "Transaction ID": f"ZERO_{anchor_id}",
                        "Reference Txn ID": anchor_id,
                        "Name": "",
                    },
                ),
                _row(
                    Date=date,
                    Time="10:00:02",
                    Currency="EUR",
                    Gross="12,98",
                    Net="12,98",
                    Balance="12,98",
                    **{
                        "Transaction ID": bank_credit_id,
                        "Reference Txn ID": anchor_id,
                        "Name": "",
                    },
                ),
                _row(
                    Date=date,
                    Time="10:00:03",
                    Currency="EUR",
                    Gross="-12,98",
                    Net="-12,98",
                    Balance="0,00",
                    **{
                        "Transaction ID": debit_id,
                        "Reference Txn ID": anchor_id,
                        "Name": "Foreign Merchant",
                    },
                ),
            ]

        rows = _group("ANCHOR_A", "BANK_A", "DEBIT_A", "02/01/2025") + _group(
            "ANCHOR_B", "BANK_B", "DEBIT_B", "03/01/2025"
        )
        parser = _parser(_csv(*rows), currency="EUR")
        stmt = _parse_and_validate(parser)
        ids = [sl.id for sl in stmt.lines]
        self.assertEqual(
            ids,
            ["BANK_A", "DEBIT_A", "BANK_B", "DEBIT_B"],
            "anchors and zero-conversions from both groups must be dropped",
        )
        self.assertEqual(stmt.start_balance, Decimal("0"))
        self.assertEqual(stmt.end_balance, Decimal("0"))


class MemoFormat(unittest.TestCase):
    """The payee/memo format is pinned.

    If a test here fails, the change is deliberate only with
    MEMO_FORMAT_VERSION bumped, the README section updated and the expected
    values replaced.
    """

    def test_memo_format_version(self):
        self.assertEqual(_paypal.MEMO_FORMAT_VERSION, 1)

    def test_payee_and_memo_are_pinned(self):
        rows = [
            _row(),
            _row(
                **{
                    "Transaction ID": "TXN0000000000002",
                    "Name": "",
                    "Description": "General Payment",
                    "Invoice Number": "",
                    "From Email Address": "",
                    "Gross": "25,00",
                    "Net": "24,30",
                    "Fee": "-0,70",
                    "Balance": "114,30",
                }
            ),
            _row(
                **{
                    "Transaction ID": "TXN0000000000003",
                    "Name": "",
                    "Description": "Bank Deposit to PP Account",
                    "Bank Name": "Example Bank",
                    "Invoice Number": "",
                    "From Email Address": "",
                    "Gross": "50,00",
                    "Net": "50,00",
                    "Balance": "164,30",
                    "Reference Txn ID": "TXN0000000000002",
                }
            ),
        ]
        stmt = _parser(_csv(*rows)).parse()
        self.assertEqual(
            [(sl.payee, sl.memo, sl.id) for sl in stmt.lines],
            [
                (
                    "Example Merchant",
                    "Description:Synthetic payment|From Email Address:payer@example.invalid"
                    "|Gross:-10,00|Fee:0,00|Invoice Number:INV-1",
                    "TXN0000000000001",
                ),
                ("General Payment", "Gross:25,00|Fee:-0,70", "TXN0000000000002"),
                (
                    "Bank Deposit to PP Account",
                    "Gross:50,00|Fee:0,00|Reference Txn ID:TXN0000000000002"
                    "|Bank Name:Example Bank",
                    "TXN0000000000003",
                ),
            ],
        )

    def test_version_log_names_the_memo_format(self):
        with self.assertLogs("paypal_under_test", level="INFO") as logs:
            _parser(_csv(_row())).parse()
        self.assertIn("(memo format 1)", logs.output[0])


class CurrencyRule(unittest.TestCase):
    """One statement per currency; how foreign-currency rows come out (#3).

    One file holds an EUR payment, a standalone USD charge and a USD
    purchase paid from EUR (PayPal's four-row conversion group).
    """

    @staticmethod
    def _file():
        conversion = CurrencyConversionTests._conversion_rows()
        eur_payment = _row(
            Date="03/01/2025",
            Gross="-5,00",
            Net="-5,00",
            Balance="-5,00",
            **{"Transaction ID": "EUR_PAYMENT"},
        )
        usd_charge = _row(
            Date="04/01/2025",
            Currency="USD",
            Gross="-20,00",
            Net="-20,00",
            Balance="-20,00",
            **{"Transaction ID": "USD_CHARGE"},
        )
        return _csv(*conversion, eur_payment, usd_charge)

    def test_eur_statement(self):
        stmt = _parse_and_validate(_parser(self._file(), currency="EUR"))
        # Only EUR rows; the USD purchase is the EUR debit, annotated with
        # its original currency; the conversion's USD rows and the
        # standalone USD charge are not in the EUR statement.
        self.assertEqual(
            [sl.id for sl in stmt.lines],
            ["EUR_BANK_CREDIT", "EUR_MERCHANT_DEBIT", "EUR_PAYMENT"],
        )
        self.assertEqual({sl.currency.symbol for sl in stmt.lines}, {"EUR"})
        debit = stmt.lines[1]
        self.assertEqual(debit.orig_currency.symbol, "USD")
        self.assertEqual(debit.orig_currency.rate, Decimal("12.98") / Decimal("12.95"))

    def test_usd_statement(self):
        # The USD statement of the same file holds the USD rows as PayPal
        # lists them: the charge, its zero conversion and the standalone
        # charge; no EUR row and no ORIGCURRENCY.
        stmt = _parse_and_validate(_parser(self._file(), currency="USD"))
        self.assertEqual(
            [sl.id for sl in stmt.lines],
            ["ANCHOR_USD_CHARGE", "USD_ZERO_CONV", "USD_CHARGE"],
        )
        self.assertEqual({sl.currency.symbol for sl in stmt.lines}, {"USD"})
        self.assertTrue(all(sl.orig_currency is None for sl in stmt.lines))

    def test_mixed_file_needs_a_currency(self):
        with self.assertRaises(ParseError):
            _parser(self._file(), currency=None).parse()


class IdentityAndPeriod(unittest.TestCase):
    """Opt-in identity and period settings (#2); defaults unchanged."""

    def _convert(self, settings, rows=None):
        rows = rows or [_row(Date="05/01/2025", **{"Transaction ID": "A"})]
        settings = {"dataformat": "%d/%m/%Y", **settings}
        settings = {k: v for k, v in settings.items() if v is not None}
        # get_parser() opens the file; give it the CSV in memory.
        csv_file = io.StringIO(_csv(*rows))
        with mock.patch.object(_paypal, "open", create=True, return_value=csv_file):
            parser = _paypal.PayPalPlugin(UI(), settings).get_parser("in.csv")
        return _parse_and_validate(parser)

    def test_defaults_unchanged(self):
        stmt = self._convert({})
        self.assertEqual(stmt.account_id, DEFAULT_ACCOUNT_ID)
        self.assertIsNone(stmt.bank_id)
        self.assertEqual((stmt.start_date, stmt.end_date), (datetime(2025, 1, 5),) * 2)

    def test_bank_id(self):
        self.assertEqual(self._convert({"bank_id": "PAYPAL"}).bank_id, "PAYPAL")

    def test_require_account(self):
        with self.assertRaisesRegex(ParseError, "default_account"):
            self._convert({"require_account": "true"})
        stmt = self._convert({"require_account": "true", "default_account": "PP-1"})
        self.assertEqual(stmt.account_id, "PP-1")

    def test_period_from_the_configuration(self):
        stmt = self._convert({"period_start": "2025-01-01", "period_end": "2025-01-31"})
        self.assertEqual(
            (stmt.start_date, stmt.end_date),
            (datetime(2025, 1, 1), datetime(2025, 1, 31)),
        )

    def test_line_outside_the_period_fails(self):
        with self.assertRaisesRegex(ParseError, "outside the configured period"):
            self._convert({"period_start": "2025-02-01", "period_end": "2025-02-28"})

    def test_out_of_range_row_of_another_currency_fails(self):
        rows = [
            _row(Date="05/01/2025", **{"Transaction ID": "A"}),
            _row(Date="05/03/2025", Currency="USD", **{"Transaction ID": "U"}),
        ]
        with self.assertRaisesRegex(ParseError, "outside the configured period"):
            self._convert(
                {
                    "default_currency": "EUR",
                    "period_start": "2025-01-01",
                    "period_end": "2025-01-31",
                },
                rows,
            )

    def test_out_of_range_conversion_row_fails(self):
        # The foreign zero-conversion row lies outside the period; it is
        # collapsed away later, but the file still is not the period's.
        rows = CurrencyConversionTests._conversion_rows()
        rows[1] = rows[1].replace("02/01/2025", "01/02/2025")
        with self.assertRaisesRegex(ParseError, "outside the configured period"):
            self._convert(
                {
                    "default_currency": "EUR",
                    "period_start": "2025-01-01",
                    "period_end": "2025-01-31",
                },
                rows,
            )

    def test_require_account_must_be_a_boolean(self):
        with self.assertRaisesRegex(ParseError, "true or false"):
            self._convert({"require_account": "treu"})

    def test_period_with_ambiguous_dates_needs_dataformat(self):
        rows = [_row(Date="02/01/2025", **{"Transaction ID": "A"})]
        period = {"period_start": "2025-01-01", "period_end": "2025-01-31"}
        with self.assertRaisesRegex(ParseError, "set dataformat"):
            self._convert({"dataformat": None, **period}, rows)
        # Unambiguous rows, or a configured format, are fine.
        rows.append(_row(Date="13/01/2025", Balance="80,00", **{"Transaction ID": "B"}))
        stmt = self._convert({"dataformat": None, **period}, rows)
        self.assertEqual(stmt.start_date, datetime(2025, 1, 1))

    def test_date_format_is_an_alias_of_dataformat(self):
        # 05/01/2025 is ambiguous: auto-detection reads it DMY (5 January);
        # a configured date_format must be honoured, not ignored.
        stmt = self._convert({"dataformat": None, "date_format": "%m/%d/%Y"})
        self.assertEqual(stmt.lines[0].date, datetime(2025, 5, 1))
        # The canonical name wins when both are set.
        stmt = self._convert({"dataformat": "%d/%m/%Y", "date_format": "%m/%d/%Y"})
        self.assertEqual(stmt.lines[0].date, datetime(2025, 1, 5))
        # Blank means unset: fall back to auto-detection.
        stmt = self._convert({"dataformat": None, "date_format": " "})
        self.assertEqual(stmt.lines[0].date, datetime(2025, 1, 5))

    def test_encoding_is_an_alias_of_charset(self):
        for settings, expected in (
            ({}, "UTF-8"),
            ({"encoding": "utf-8-sig"}, "utf-8-sig"),
            ({"charset": "latin-1", "encoding": "utf-8-sig"}, "latin-1"),
        ):
            csv_file = io.StringIO(_csv(_row(Date="05/01/2025")))
            with mock.patch.object(
                _paypal, "open", create=True, return_value=csv_file
            ) as opened:
                _paypal.PayPalPlugin(UI(), settings).get_parser("in.csv")
            opened.assert_called_once_with("in.csv", "r", encoding=expected)

    def test_period_settings_are_validated(self):
        for settings, message in (
            ({"period_start": "2025-01-01"}, "both"),
            ({"period_start": ""}, "both"),
            ({"period_start": " ", "period_end": " "}, "both"),
            ({"period_start": "2025-01-31", "period_end": "2025-01-01"}, "after"),
            ({"period_start": "01.01.2025", "period_end": "2025-01-31"}, "YYYY-MM-DD"),
        ):
            with self.assertRaisesRegex(ParseError, message):
                self._convert(settings)


class StatedBalances(unittest.TestCase):
    """Both balances are PayPal's own Balance-column figures (#1)."""

    def test_closing_balance_is_the_last_rows_balance_not_computed(self):
        # The lines (-10, -10) do not add up to the stated closing balance
        # (75): the statement carries PayPal's figures and fails validation
        # instead of a computed closing balance hiding the discrepancy.
        rows = [
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
            _row(Date="03/01/2025", Balance="75,00", **{"Transaction ID": "B"}),
        ]
        with self.assertRaisesRegex(ParseError, "reports 75.00"):
            _parser(_csv(*rows)).parse()

    _UNBALANCED = [
        _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
        _row(Date="03/01/2025", Balance="75,00", **{"Transaction ID": "B"}),
    ]

    def _convert(self, settings):
        settings = {"dataformat": "%d/%m/%Y", **settings}
        csv_file = io.StringIO(_csv(*self._UNBALANCED))
        with mock.patch.object(_paypal, "open", create=True, return_value=csv_file):
            parser = _paypal.PayPalPlugin(UI(), settings).get_parser("in.csv")
        return _parse_and_validate(parser)

    def test_balance_check_strict_is_the_default(self):
        for settings in ({}, {"balance_check": ""}, {"balance_check": " Strict "}):
            with self.assertRaisesRegex(ParseError, "reports 75.00"):
                self._convert(settings)

    def test_balance_check_warn_keeps_the_closing_balance(self):
        with self.assertLogs(_paypal.logger, "WARNING") as logs:
            stmt = self._convert({"balance_check": "warn"})
        self.assertIn("difference 5.00", "\n".join(logs.output))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B"])
        self.assertIsNone(stmt.start_balance)
        self.assertEqual(stmt.end_balance, Decimal("75.00"))

    def test_balance_check_warn_keeps_a_consistent_opening_balance(self):
        rows = [
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
            _row(Date="03/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
        ]
        parser = PayPalParser(
            io.StringIO(_csv(*rows)), "%d/%m/%Y", "ACC1", "EUR", balance_check="warn"
        )
        stmt = _parse_and_validate(parser)
        self.assertEqual(
            (stmt.start_balance, stmt.end_balance),
            (Decimal("100.00"), Decimal("80.00")),
        )

    def test_balance_check_rejects_other_values(self):
        with self.assertRaisesRegex(ParseError, "strict or warn"):
            self._convert({"balance_check": "off"})

    def test_a_one_cent_discrepancy_fails_on_a_large_balance(self):
        # ofxstatement's own check (math.isclose) would let this pass.
        rows = [
            _row(
                Date="02/01/2025",
                Gross="-10,00",
                Net="-10,00",
                Balance="19.999.990,00",
                **{"Transaction ID": "A"},
            ),
            _row(
                Date="03/01/2025",
                Gross="-100,00",
                Net="-100,00",
                Balance="19.999.889,99",
                **{"Transaction ID": "B"},
            ),
        ]
        with self.assertRaisesRegex(ParseError, "Balance check failed"):
            _parser(_csv(*rows)).parse()

    def test_non_finite_net_fails(self):
        rows = [
            _row(
                Date="02/01/2025", Net="NaN", Balance="90,00", **{"Transaction ID": "A"}
            ),
        ]
        with self.assertRaisesRegex(ParseError, "no readable Net"):
            _parser(_csv(*rows)).parse()

    def test_tie_order_with_a_blank_balance(self):
        # Newest first, all in one second, the oldest Balance blank.
        rows = [
            _row(Date="02/01/2025", Balance="70,00", **{"Transaction ID": "C"}),
            _row(Date="02/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
            _row(Date="02/01/2025", Balance="", **{"Transaction ID": "A"}),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C"])
        self.assertEqual(
            (stmt.start_balance, stmt.end_balance), (None, Decimal("70.00"))
        )

    def test_ties_in_an_oldest_first_file_keep_their_order(self):
        # An out-of-order row does not make the whole file newest-first.
        rows = [
            _row(Date="05/01/2025", Balance="50,00", **{"Transaction ID": "D"}),
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
            _row(Date="02/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
            _row(
                Date="03/01/2025",
                Balance="60,00",
                Net="-20,00",
                **{"Transaction ID": "C"},
            ),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C", "D"])

    def test_tie_of_equal_credit_and_debit_resolved_by_the_next_row(self):
        # Newest first: +10 → 110 and −10 → 100 in one second fit both orders
        # on their own; the later −5 → 95 tells which one is last.
        rows = [
            _row(
                Date="03/01/2025",
                Gross="-5,00",
                Net="-5,00",
                Balance="95,00",
                **{"Transaction ID": "C"},
            ),
            _row(Date="02/01/2025", Balance="100,00", **{"Transaction ID": "B"}),
            _row(
                Date="02/01/2025",
                Gross="10,00",
                Net="10,00",
                Balance="110,00",
                **{"Transaction ID": "A"},
            ),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C"])
        self.assertEqual(
            (stmt.start_balance, stmt.end_balance),
            (Decimal("100.00"), Decimal("95.00")),
        )

    def test_neighbouring_tie_groups(self):
        # Newest first, two groups of two in one second each: 90, 80 | 70, 60.
        rows = [
            _row(Date="03/01/2025", Balance="60,00", **{"Transaction ID": "D"}),
            _row(Date="03/01/2025", Balance="70,00", **{"Transaction ID": "C"}),
            _row(Date="02/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C", "D"])

    def test_tie_anchor_skips_foreign_currency_rows(self):
        rows = [
            _row(
                Date="04/01/2025",
                Gross="-5,00",
                Net="-5,00",
                Balance="95,00",
                **{"Transaction ID": "C"},
            ),
            _row(
                Date="03/01/2025",
                Currency="USD",
                Balance="-10,00",
                **{"Transaction ID": "U"},
            ),
            _row(Date="02/01/2025", Balance="100,00", **{"Transaction ID": "B"}),
            _row(
                Date="02/01/2025",
                Gross="10,00",
                Net="10,00",
                Balance="110,00",
                **{"Transaction ID": "A"},
            ),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows), currency="EUR"))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C"])

    def test_all_rows_in_one_second_newest_first(self):
        # No time difference: the Balance column tells the order.
        rows = [
            _row(Date="02/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B"])

    def test_consistent_balances_validate(self):
        rows = [
            _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
            _row(Date="03/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual(
            (stmt.start_balance, stmt.end_balance),
            (Decimal("100.00"), Decimal("80.00")),
        )

    def test_unreadable_opening_balance_stays_unset(self):
        # Not assumed to be 0.
        for blank in ("", "NaN"):
            rows = [
                _row(Date="02/01/2025", Balance=blank, **{"Transaction ID": "A"}),
                _row(Date="03/01/2025", Balance="80,00", **{"Transaction ID": "B"}),
            ]
            stmt = _parse_and_validate(_parser(_csv(*rows)))
            self.assertIsNone(stmt.start_balance)
            self.assertEqual(stmt.end_balance, Decimal("80.00"))

    def test_unreadable_closing_balance_fails(self):
        # Not computed from the lines, and not written as an empty amount.
        for blank in ("", "NaN", "Infinity"):
            rows = [
                _row(Date="02/01/2025", Balance="90,00", **{"Transaction ID": "A"}),
                _row(Date="03/01/2025", Balance=blank, **{"Transaction ID": "B"}),
            ]
            with self.assertRaisesRegex(ParseError, "no readable Balance"):
                _parser(_csv(*rows)).parse()

    def test_same_second_rows_of_a_newest_first_export(self):
        # Newest first, with two rows in the same second: 100 → 90 → 80 → 70.
        rows = [
            _row(Date="03/01/2025", Balance="70,00", **{"Transaction ID": "C"}),
            _row(
                Date="02/01/2025",
                Time="10:00:00",
                Balance="80,00",
                **{"Transaction ID": "B"},
            ),
            _row(
                Date="02/01/2025",
                Time="10:00:00",
                Balance="90,00",
                **{"Transaction ID": "A"},
            ),
        ]
        stmt = _parse_and_validate(_parser(_csv(*rows)))
        self.assertEqual([sl.id for sl in stmt.lines], ["A", "B", "C"])
        self.assertEqual(
            (stmt.start_balance, stmt.end_balance),
            (Decimal("100.00"), Decimal("70.00")),
        )

    @staticmethod
    def _funded_purchases():
        # Each purchase is a pair in one second: the payment, then the funding
        # credit that brings the balance back to 0. Each pair chains in both
        # orders on its own, so only the rows around it tell its order.
        rows = []
        for n, (date, time, amount) in enumerate(
            [
                ("14/11/2026", "10:00:00", "10,00"),
                ("18/11/2026", "09:30:00", "25,50"),
                ("23/11/2026", "18:45:00", "7,20"),
            ],
            start=1,
        ):
            pay, fund = f"1AA0000000000000{n}", f"2AA0000000000000{n}"
            rows.append(
                _row(
                    Date=date,
                    Time=time,
                    Gross=f"-{amount}",
                    Net=f"-{amount}",
                    Balance=f"-{amount}",
                    **{"Transaction ID": pay},
                )
            )
            rows.append(
                _row(
                    Date=date,
                    Time=time,
                    Description="Bank Deposit to PP Account",
                    Gross=amount,
                    Net=amount,
                    Balance="0,00",
                    **{"Transaction ID": fund, "Reference Txn ID": pay},
                )
            )
        return rows

    def test_same_second_pairs_newest_first(self):
        rows = self._funded_purchases()
        oldest_first = _parse_and_validate(_parser(_csv(*rows)))
        newest_first = _parse_and_validate(_parser(_csv(*reversed(rows))))
        for stmt in (oldest_first, newest_first):
            self.assertEqual(
                [sl.id for sl in stmt.lines],
                [f"{k}AA0000000000000{n}" for n in (1, 2, 3) for k in (1, 2)],
            )
            self.assertEqual(
                (stmt.start_balance, stmt.end_balance),
                (Decimal("0.00"), Decimal("0.00")),
            )
        self.assertEqual(
            [(sl.id, sl.amount) for sl in newest_first.lines],
            [(sl.id, sl.amount) for sl in oldest_first.lines],
        )

    def test_same_second_pairs_give_the_same_ofx_in_either_order(self):
        rows = self._funded_purchases()
        documents = []
        for ordered in (rows, rows[::-1]):
            writer = OfxWriter(_parse_and_validate(_parser(_csv(*ordered))))
            writer.genTime = datetime(2026, 12, 1)
            documents.append(writer.toxml())
        self.assertEqual(documents[0], documents[1])

    def test_a_missing_row_fails_in_either_order(self):
        rows = self._funded_purchases()
        del rows[3]  # the second purchase's funding credit
        for ordered in (rows, rows[::-1]):
            with self.assertRaisesRegex(ParseError, "Balance check failed"):
                _parser(_csv(*ordered)).parse()

    def test_an_amount_off_by_one_cent_fails_in_either_order(self):
        rows = self._funded_purchases()
        rows[2] = rows[2].replace(
            '"-25,50","0,00","-25,50"', '"-25,51","0,00","-25,51"'
        )
        self.assertIn("-25,51", rows[2])
        for ordered in (rows, rows[::-1]):
            with self.assertRaisesRegex(ParseError, "Balance check failed"):
                _parser(_csv(*ordered)).parse()


if __name__ == "__main__":
    unittest.main()
