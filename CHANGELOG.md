# Changelog

## [Unreleased]

### Changed
- Move plugin module from `ofxstatement.plugins.paypal` to
  `ofxstatement_paypal_2.paypal` (entry point `paypal-convert` unchanged) so
  the package no longer ships `ofxstatement/plugins/__init__.py` or collides
  with `ofxstatement` core / legacy `ofxstatement-paypal`, and works with
  `--user` installs alongside a system `ofxstatement`.

## [3.5.1] - 2026-12-14

### Fixed
- `date_format` and `encoding` in `config.ini` are accepted as aliases of
  `dataformat` and `charset`; they were silently ignored, so a configured
  date format had no effect (and the README example used `encoding`).
  The canonical name wins when both are set; a blank value means unset.

## [3.5.0] - 2026-12-09

### Changed
- **Balances are PayPal's stated figures.** The closing balance is the last
  statement-currency row's `Balance` instead of the opening balance plus the
  sum of the lines, and the lines are checked exactly against PayPal's
  figures: a mismatch, previously only a warning, fails the conversion.
  An unreadable opening balance stays unset instead of defaulting to 0; an
  unreadable closing balance (or `Net` amount) fails the conversion. (#6)
- Rows that share a timestamp are put in the order their `Balance` column
  runs (a newest-first export lists them backwards), since the opening and
  closing balance depend on it. (#6)

### Added
- `balance_check = strict|warn` (default `strict`): with `warn`, balances
  that do not add up are logged instead of failing the conversion, and the
  statement is written with PayPal's closing balance and no opening balance. (#6)

## [3.4.0] - 2026-12-09

### Changed
- Python 3.11 or newer is required, as for ofxstatement 0.9.4.

### Added
- `MEMO_FORMAT_VERSION` (currently 1): the payee/memo format is documented
  in the README, logged with the plugin version, and pinned by a golden test,
  so a change to it is always a deliberate, versioned one. (#5)
- Optional settings for account identity and period, all off by default:
  `bank_id` (written as `BANKID`), `require_account` (fail without
  `default_account` instead of falling back to `PayPal`), and
  `period_start`/`period_end` (the export's date range as the statement
  period; a transaction outside it fails). Boolean settings accept the
  same spellings as ofxstatement (`true`/`false`, `yes`/`no`, `on`/`off`,
  `1`/`0`). (#8)

### Documentation
- README *The currency rule*: one currency per statement, how a foreign
  charge and a currency conversion come out; pinned by tests. (#7)

### Developer tooling
- Ruff's rule selection is pinned in `pyproject.toml`, so a new ruff release
  no longer changes what CI enforces (#9, #10).
- CI also runs on Python 3.14.

## [3.3.0] - 2026-05-04

### Changed
- **Multi-currency CSVs without `default_currency` now error.** Previously the
  parser silently picked the most frequent currency and dropped the rest,
  masking real account activity (a PayPal account can hold balances in
  several currencies). Single-currency CSVs are unchanged. To export every
  currency from a mixed file, define one config section per currency and
  run the converter once per section — see README *"Multi-currency &
  foreign-currency purchases"* for the migration recipe.
- When `default_currency` is set explicitly, it now acts as an explicit
  filter. If the chosen currency is not present in the file, the parser
  warns (rather than silently producing an empty OFX with no signal).

### Fixed
- Mixed-currency files no longer fail core's `Statement.assert_valid()`
  cross-currency sum. Foreign-currency rows (e.g. an isolated USD charge,
  or the foreign-currency anchor of a 4-row conversion group) are filtered
  out of `stmt.lines` before the sum runs; the foreign amount remains
  preserved on the statement-currency merchant-debit leg via
  `<ORIGCURRENCY>`.

### Developer tooling
- Test suite now invokes `Statement.assert_valid()` after every parse via
  a `_parse_and_validate` helper, pinning the cross-currency invariant at
  unit-test time rather than at runtime.
- `pyproject.toml` now configures `pytest-cov` (term-missing report,
  `--no-cov-on-fail`) so coverage shows on every test run.

## [3.2.0] - 2026-04-12

### Fixed
- Empty CSV files no longer crash with `max() over empty sequence` — the
  parser now raises `ParseError(0, ...)` with a clear message.
- `_normalize_amount` strips NBSP (U+00A0) before decimal conversion, so
  German-locale exports with `-1\xa0234,56` parse correctly.
- European thousands separator (`-1.090,00`) parses correctly; previously
  `.replace(',', '.')` collapsed to `-1.090.00`. Rewritten as a locale-
  aware heuristic based on the last `,` vs last `.` position.
- Start balance now derived from the *chronologically earliest* row.
  Previously exports that arrived newest-first produced a wrong start.

### Added
- **Currency-aware balance math.** Running totals, `start_balance`, and
  the balance-consistency check now filter rows by the statement
  currency. Foreign-currency rows (e.g. a USD charge on an EUR
  statement) no longer corrupt the EUR running total.
- **Foreign-currency conversion pair-collapse.** PayPal records a
  foreign purchase as four rows; the parser now detects this pattern,
  drops the redundant foreign zero-conversion row, and annotates the
  statement-currency merchant-debit leg with `orig_currency` (a
  `Currency(symbol=<foreign>, rate=|local|/|foreign|)`), so OFX
  consumers render `<CURRENCY>EUR</CURRENCY><ORIGCURRENCY>USD</ORIGCURRENCY>`
  per OFX 2.2 §5.2 CURRATE semantics. Validated against real exports:
  19/548 groups collapsed in an EUR sample, 46/184 in a CDF sample.
- **Auto-detection of config settings.** `config.ini` is now optional:
  - `dataformat` inferred from the Date column separator (`.` → DMY dots,
    `-` → ISO, `/` → DMY/MDY disambiguated by any day > 12 in the file).
    USD-majority files break the `/`-ambiguous tie toward MDY.
  - `default_currency` inferred via majority vote over the Currency column.
  - `default_account` defaults to `"PayPal"` if unset.
  Any ini-provided value still overrides auto-detection, and every
  inferred value is logged at `INFO` level.
- **Header validation** with a clear `ParseError(1, ...)` when the column
  count doesn't match PayPal's export shape.
- **Chronological sort** of rows before parsing, so exports that arrive
  newest-first are handled correctly.
- **German locale headers** (`Datum`, `Brutto`, `Netto`, …) accepted
  alongside English headers.
- **Balance consistency sanity check** post-parse: warns if
  `start_balance + Σ amounts` diverges from the last row's `Balance`
  column, which catches silent amount-parsing drift, skipped rows, or
  PayPal column-layout changes.
- 37 unit tests covering header validation, locale-aware amount parsing,
  auto-detection, and chronological sorting.

### Changed
- **Renamed plugin entry point `paypal-convert` → `paypal`.** Users with
  an existing `[section]` in `config.ini` that sets `plugin = paypal-convert`
  must update it to `plugin = paypal`. With no config.ini, the CLI can
  now be invoked as `ofxstatement convert -t paypal input.csv output.ofx`
  since ofxstatement falls back to plugin-name lookup.
- Added a docstring on `PayPalPlugin` so `ofxstatement list-plugins`
  shows a description next to the plugin name.
- Migrated packaging from `setup.py` to PEP 621 `pyproject.toml`; removed
  stale `requirements.txt`.
- Replaced generic `ValueError` with ofxstatement's framework
  `ParseError` for format-mismatch errors.
- Full type annotations across `paypal.py` (parameters, returns, class
  attributes).
- Added module-level `logger` with `INFO` messages tracing auto-detected
  settings and parse summary.

### Developer tooling
- Added `Makefile` with `test`, `mypy`, `black`, `ruff`, `coverage` targets.
- Added GitHub Actions CI (`.github/workflows/test.yml`) with a Python
  3.11 / 3.12 / 3.13 matrix running pytest, mypy, black, and ruff, plus
  an `all-checks` aggregation job for branch protection.
- Added `[tool.mypy]` and `[tool.ruff]` configuration to `pyproject.toml`;
  `pip install -e ".[dev]"` now pulls `pytest`, `mypy`, `black`, `ruff`.

## [3.0.1]

### Fixed
- Docstring formatting in `split_records`.

## [3.0.0]

### Changed
- Fork of `gerasiov/ofxstatement-paypal` under the new name
  `ofxstatement-paypal-2`.
