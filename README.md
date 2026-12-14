# ofxstatement-paypal

PayPal CSV → OFX converter plugin for [`ofxstatement`](https://github.com/kedder/ofxstatement).

This repository is a maintained fork of the original project, created so the
plugin can continue evolving and staying compatible with recent PayPal exports.

## 1. What this project is for

Use this plugin if you:

- export your account activity from PayPal as CSV,
- want to import it into software that understands OFX,
- already use tools such as GnuCash, HomeBank, Odoo, Tryton, or any other
  application that accepts OFX bank statements.

In short: this plugin reads a PayPal CSV export, parses the transactions, and
produces an OFX statement that downstream finance tools can import.

<details>
<summary><strong>More details: audience, scope, and supported behavior</strong></summary>

### Who this is aimed at

This project is primarily for end users who want to move PayPal transactions
into personal finance or accounting software, and for maintainers who want a
reliable, scriptable CSV → OFX conversion flow.

### What it does

- plugs into `ofxstatement`, the generic bank-statement conversion tool,
- parses PayPal “Bank statements” CSV exports,
- infers the date format when possible,
- infers the statement currency when the CSV contains exactly one currency,
- sorts rows chronologically before processing,
- handles PayPal currency-conversion groups so foreign-currency purchases do
  not break OFX balances.

### What it does not do

- it does not download statements from PayPal for you,
- it does not replace `ofxstatement`; it extends it,
- it does not produce one multi-currency OFX file, because OFX statements are
  single-currency by design.

### Project background

The original project was based on earlier work by gerasiov:
<https://github.com/gerasiov/ofxstatement-paypal/>.

</details>

## 2. Install and configure it minimally

For most users, install the package and run it with no manual configuration:

```bash
pip3 install ofxstatement-paypal-2
ofxstatement convert -t paypal-convert input.csv output.ofx
```

If you already use an `ofxstatement` config file, create a section that points
to this plugin:

```ini
[paypal-convert]
plugin = paypal-convert
```

Then use that section name with `-t`.

<details>
<summary><strong>More details: installation, configuration, auto-detection, and multi-currency exports</strong></summary>

### Install from PyPI

```bash
pip3 install ofxstatement-paypal-2
```

### Install from source

```bash
git clone https://github.com/Alfystar/ofxstatement-paypal-2.git
cd ofxstatement-paypal-2
python3 -m pip install --upgrade build
python3 -m build --sdist --wheel
python3 -m pip install dist/ofxstatement_paypal_2-<version>.tar.gz
```

Replace `<version>` with the version you just built.

### When config is optional

If no `config.ini` is loaded, you can call the plugin directly by its
registered name:

```bash
ofxstatement convert -t paypal-convert input.csv output.ofx
```

If a personal `ofxstatement` config file exists, `-t` is interpreted as a
section name in that file, so the most stable setup is a section such as:

```ini
[paypal-convert]
plugin = paypal-convert
```

### What the plugin auto-detects

When you omit settings, the plugin tries to infer them from the CSV:

| Setting | Inferred from | Fallback |
| --- | --- | --- |
| `dataformat` | Date column: `.` → `%d.%m.%Y`, `-` → `%Y-%m-%d`, `/` → DMY/MDY decided by the file contents | Raises if the separator is not recognized |
| `default_currency` | The CSV's only currency, when there is just one | Raises if there are zero currencies or more than one |
| `default_account` | — | `"PayPal"` |
| `charset` | — | `UTF-8` |

The inferred values are logged at `INFO` level so you can check what the parser
decided.

### Multi-currency exports

PayPal mixes all balances into one CSV, but OFX is single-currency. That means:

- if the CSV contains only one currency, the plugin exports it directly;
- if the CSV contains multiple currencies and `default_currency` is not set,
  parsing stops and asks you to choose one.

To export each currency separately, define one config section per currency:

```ini
[paypal-convert-eur]
plugin = paypal-convert
default_currency = EUR

[paypal-convert-gbp]
plugin = paypal-convert
default_currency = GBP

[paypal-convert-usd]
plugin = paypal-convert
default_currency = USD
```

Then run the conversion once per section:

```bash
ofxstatement convert -t paypal-convert-eur input.csv output.eur.ofx
ofxstatement convert -t paypal-convert-gbp input.csv output.gbp.ofx
ofxstatement convert -t paypal-convert-usd input.csv output.usd.ofx
```

### Balances

Both balances are PayPal's own figures from the CSV's `Balance` column, in
the statement currency: the opening balance is the first row's balance
minus its net amount, the closing balance (`LEDGERBAL`) the last row's
balance. Neither is computed from the transactions; the plugin checks,
exactly, that the transactions add up from one to the other, so a skipped
or misread row fails the conversion instead of going unnoticed.

- An unreadable opening balance (a blank `Balance` cell on the first row) is
  left unset rather than assumed to be 0; the statement still converts,
  without that check.
- An unreadable closing balance (on the last row) stops the conversion: OFX
  requires the closing amount, and computing it from the lines would hide
  exactly the errors the check is for.
- If an export's balances do not add up and you still need to convert it,
  set `balance_check = warn`: the difference is logged as a warning, and the
  statement is written with PayPal's closing balance and no opening balance.

### Overriding inferred settings

Run:

```bash
ofxstatement edit-config
```

Then add a section like:

```ini
[paypal-convert-custom]
plugin = paypal-convert
charset = utf-8
dataformat = %%d/%%m/%%Y
default_currency = EUR
default_account = Paypal Personal
```

Useful fields:

- `dataformat` (alias `date_format`): the `strptime` format matching your
  CSV date column. `config.ini` is read by `configparser`, so every `%` must
  be doubled (`%%d/%%m/%%Y`),
- `charset` (alias `encoding`): the CSV file encoding (default `UTF-8`),
- `default_currency`: target statement currency (`EUR`, `USD`, `GBP`, ...),
- `default_account`: account label written into the OFX output.

Optional, for importers that identify the account and check the period
(without them the output is unchanged):

- `bank_id`: written as the statement's `BANKID` (none by default).
- `require_account = true`: fail instead of falling back to `PayPal` when
  `default_account` is not set, so every statement names its account.
- `period_start`, `period_end` (`YYYY-MM-DD`, both inclusive): the date
  range the CSV was exported for, written as the statement period
  (`DTSTART`/`DTEND`) instead of the first and last transaction's date.
  PayPal's CSV does not record the range it was exported for. Set both or
  neither; a transaction outside the range — in any currency — fails the
  conversion (a wrong file or a wrong range). If `dataformat` is not set
  and the dates read both as day/month and month/day, the conversion asks
  for `dataformat` rather than check the period on a guess. For an export
  without any
  transaction the period is set on the statement, but ofxstatement writes
  no statement (and so no dates) when there are no transactions.

Optional, to let an export whose balances do not add up convert anyway:

- `balance_check = warn` (default `strict`): log the difference instead of
  failing, and write no opening balance (see *Balances*).

Existing configurations that already say `plugin = paypal-convert` keep working
unchanged after upgrade.

</details>

## 3. Use it with the minimal workflow

1. In PayPal, download a CSV from **History → Download → customized → Bank statements**.
2. Open a terminal in the folder that contains the CSV.
3. Convert it:

```bash
ofxstatement convert -t paypal-convert input.csv output.ofx
```

If you use a named config section instead, replace `paypal-convert` with your
section name.

<details>
<summary><strong>More details: where to get the CSV, aliases, anonymizing, and OFX consumers</strong></summary>

### Where to get the CSV in PayPal

From the PayPal web interface, download a CSV of **Bank statements** for the
report period you want.

<img src="BankStatements.png" alt="Bank statements guide" style="zoom:50%;" />

### Optional shell alias

If you want a shorter command, add an alias. Example for `bash`:

```bash
printf '\n# Paypal CSV convert to OFX format\nalias ofxPaypal="ofxstatement convert -t paypal-convert"\n' >> ~/.bash_aliases
```

After reloading your shell, you can run:

```bash
ofxPaypal Paypal.csv Paypal.ofx
```

If your shell does not load `~/.bash_aliases`, make sure your `~/.bashrc`
contains something like:

```bash
if [ -f ~/.bash_aliases ]; then
    . ~/.bash_aliases
fi
```

### Foreign-currency purchases

PayPal often exports a foreign-currency purchase as a four-row group. The
plugin collapses the redundant rows and annotates the statement-currency leg
with its original currency, so OFX consumers can still display the original
amount.

#### The currency rule

One OFX statement holds **one currency**, the statement currency
(`default_currency`, or the file's only currency):

- **Every line is in the statement currency.** Rows in any other currency
  are not in the statement; they belong to that currency's statement
  (convert the same file again with that `default_currency`).
- **A purchase in another currency paid from the statement currency**
  (PayPal's four rows: the foreign charge, its foreign zero conversion, the
  statement-currency conversion credit and the statement-currency debit)
  comes out as the two statement-currency rows; the foreign rows are left
  out. The debit carries the original currency and the exact rate
  (the debit's `Gross` / the foreign charge's `Gross`, both unsigned) as its
  `orig_currency`. How that is
  written depends on ofxstatement: 0.9.4 and later write
  `<ORIGCURRENCY>` with `<CURRATE>` rounded to four decimals (`1.0023` for
  12.98 EUR / 12.95 USD); 0.9.3 and earlier write `<ORIG_CURRENCY>` and round
  it to two (`1.00`).
- **The other currency's statement** of the same file holds its rows as
  PayPal lists them (the foreign charge and its zero conversion, and any
  standalone charge in that currency), without `<ORIGCURRENCY>`.
- A file with several currencies and no `default_currency` is not converted
  (see *Multi-currency exports*).

`tests/test_paypal.py` (`CurrencyRule`) pins this with a file holding a
statement-currency payment, a standalone foreign charge and a conversion
group.

### Payee and memo format (memo format 1)

Each statement line keeps PayPal's own `Transaction ID` as its `FITID`. The
payee and memo are written in a fixed format, versioned as
`MEMO_FORMAT_VERSION` (currently **1**, logged with the plugin version on
every conversion), so tools that compare or show the memo of a transaction
they already imported see it unchanged; any change bumps the version and is
noted in the CHANGELOG.

- `NAME` (payee): the `Name` column, or `Description` when `Name` is empty.
- `MEMO`: `Column:value` pairs joined with `|`, in this order, for the columns
  that are not empty: `Description` (left out when it is already the payee),
  `From Email Address`, `Gross`, `Fee`, `Invoice Number`, `Reference Txn ID`,
  `Bank Name`. Column names are always the English ones, whatever the CSV's
  language; values are written as they appear in the CSV (`Gross:-10,00`).

### Anonymizing a PayPal CSV before sharing it

If you need to attach a real CSV to a bug report, you can scrub it with:

```bash
python3 scripts/anonymize_paypal.py input.csv output.csv [--seed N]
```

The script removes personally identifying data while preserving the structure,
locale, arithmetic, and transaction cross-references that the parser needs.

### What to do with the generated OFX file

Once you have the OFX file, you can import it into software that accepts OFX.
One good open-source option is [HomeBank](http://homebank.free.fr/en/index.php),
which works well with the generated files.

</details>

## 4. For maintainers

<details>
<summary><strong>Release packages to PyPI</strong></summary>

If you are publishing a new release:

1. Update the version in `pyproject.toml`.
2. Run tests and any checks you want before release.
3. Remove old build artifacts.
4. Build the package.
5. Optionally validate the artifacts with `twine check`.
6. Upload them to PyPI.

### With Pipenv

```bash
pipenv install --dev
pipenv run python -m unittest discover -s tests
rm -rf dist/
pipenv run python -m build
pipenv run python -m twine check dist/*
pipenv run python -m twine upload dist/*
```

### With a plain virtualenv

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m unittest discover -s tests
rm -rf dist/
.venv/bin/python -m build
.venv/bin/python -m twine check dist/*
.venv/bin/python -m twine upload dist/*
```

### TestPyPI first

```bash
pipenv run python -m twine upload --repository testpypi dist/*
```

`twine` authentication is usually handled via an API token stored in the
environment or in `~/.pypirc`.

</details>

