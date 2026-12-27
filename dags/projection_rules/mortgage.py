"""Portuguese-style mortgage simulation: French amortization (constant installments) with
several interest-rate periods and early principal repayments (0.5% fee on each repayment).

Standalone: no project imports, so it can also be run on its own:
    python -m projection_rules.mortgage

Conventions
- Payment 1 falls in the month `initial_payment_offset` months after the downpayment month
  (`start_month` of `start_year`). With the defaults that is May of `start_year`.
- Calendar-year offsets: a year offset N means calendar year `start_year + N`.
- A rate in `interest_rates` with `start_year_offset` N applies from the first payment of that calendar
  year (offset 0 applies from the first payment).
- Early repayments are `(year_offset, amount)` or `(year_offset, amount)` tuples. Each is paid in January
  of `start_year + year_offset`, just before that month's installment. Repayments in the same year are summed.
- An early repayment reduces the outstanding principal. The fee (0.5% of the repayment) is paid on top and
  does not reduce the principal. A repayment larger than the outstanding principal is capped to it: the loan
  is cleared that January and the schedule ends there (installments and insurance included).
- After a repayment the installment is recalculated over the remaining payments, so the maturity date does
  not change. The installment is also recalculated whenever the rate changes.
- Values are Decimal internally. Only the DataFrames are rounded (to 2 decimal places).
"""

import decimal
import functools
from decimal import Decimal

import pandas as pd

FEE_RATE = Decimal('0.005')
PAYMENTS_PER_YEAR = 12
PRECISION = 50
CENT = Decimal('0.01')

MONTHLY_COLUMNS = [
    'month_number', 'year_offset', 'annual_interest_rate', 'opening_balance', 'early_repayment',
    'early_repayment_fee', 'monthly_installment', 'interest', 'principal_amortization',
    'closing_balance', 'total_monthly_payment',
]
YEARLY_COLUMNS = [
    'year', 'total_installments', 'total_principal_amortized', 'total_interest_paid',
    'total_early_repayments', 'total_early_repayment_fees', 'ending_balance', 'total_paid',
]


def _precise(func):
    """Run `func` with PRECISION digits of Decimal arithmetic, without changing the caller's context.

    Needed everywhere Decimals are added or multiplied, not only inside the loop: the default context
    keeps 28 digits, which can leave a tiny residue on the balance.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with decimal.localcontext() as ctx:
            ctx.prec = PRECISION
            return func(*args, **kwargs)
    return wrapper


def _d(x):
    """Decimal from an int, float or string. Floats go through str() so 0.0295 stays 0.0295."""
    if isinstance(x, Decimal):
        return x
    return Decimal(str(x))


@_precise
def calculate_installment(principal, monthly_rate, remaining_months):
    """French amortization installment: constant payment that repays `principal` in `remaining_months`."""
    principal = _d(principal)
    monthly_rate = _d(monthly_rate)
    if remaining_months < 1:
        raise ValueError('remaining_months must be at least 1')
    if monthly_rate == 0:
        return principal / remaining_months
    growth = (1 + monthly_rate) ** remaining_months
    return principal * monthly_rate * growth / (growth - 1)


def _validate_rates(interest_rates, total_years):
    """Returns the rate periods sorted by start_year_offset, with Decimal rates. Raises ValueError."""
    if not interest_rates:
        raise ValueError('at least one interest rate is required')
    rates = []
    for r in interest_rates:
        rate = _d(r['annual_rate'])
        offset = int(r['start_year_offset'])
        if rate < 0:
            raise ValueError(f'interest rate must be non-negative, got {rate}')
        if offset < 0 or offset >= total_years:
            raise ValueError(f'rate offset {offset} is outside the mortgage term ({total_years} years)')
        rates.append({'annual_rate': rate, 'start_year_offset': offset})
    rates.sort(key=lambda r: r['start_year_offset'])
    if rates[0]['start_year_offset'] != 0:
        raise ValueError('the first interest rate must start at year offset 0')
    offsets = [r['start_year_offset'] for r in rates]
    if len(set(offsets)) != len(offsets):
        raise ValueError('two interest rates start at the same year offset')
    return rates


def _rate_for(rates, year_offset):
    """Annual rate in effect for a payment in calendar year offset `year_offset`."""
    current = rates[0]['annual_rate']
    for r in rates:
        if r['start_year_offset'] <= year_offset:
            current = r['annual_rate']
    return current


@_precise
def _sum_repayments(early_repayments, total_years):
    """Repayments by year offset (summed). Raises ValueError for bad offsets or amounts."""
    by_year = {}
    for item in early_repayments:
        year_offset, amount = int(item[0]), _d(item[1])
        if amount <= 0:
            raise ValueError(f'early repayment amount must be positive, got {amount}')
        if year_offset < 1:
            raise ValueError(f'early repayment offset {year_offset} is before the first payment '
                             '(January of the start year comes before the loan)')
        if year_offset >= total_years:
            raise ValueError(f'early repayment offset {year_offset} is outside the mortgage term')
        by_year[year_offset] = by_year.get(year_offset, Decimal('0')) + amount
    return by_year


@_precise
def simulate(principal, total_years, interest_rates, early_repayments=(), start_year=2027,
             start_month=4, initial_payment_offset=1, payments_per_year=PAYMENTS_PER_YEAR,
             fee_rate=FEE_RATE):
    """Monthly schedule as a list of dicts (Decimal values, full precision).

    Stops when the loan is fully repaid, so the list can be shorter than the full term.
    Each dict has the MONTHLY_COLUMNS keys plus `calendar_year` and `calendar_month`.
    """
    if payments_per_year != PAYMENTS_PER_YEAR:
        raise ValueError('only monthly payments (payments_per_year=12) are supported')
    principal = _d(principal)
    if principal <= 0:
        raise ValueError('principal must be positive')
    if int(total_years) < 1:
        raise ValueError('total_years must be at least 1')
    total_years = int(total_years)
    fee_rate = _d(fee_rate)
    n_payments = total_years * payments_per_year
    if int(initial_payment_offset) < 1:
        raise ValueError('initial_payment_offset must be at least 1')

    rates = _validate_rates(interest_rates, total_years)
    repayments = _sum_repayments(early_repayments, total_years)

    first_month = start_year * 12 + (start_month - 1) + int(initial_payment_offset)
    applied = set()
    rows = []
    balance = principal
    installment = None
    current_rate = None

    with decimal.localcontext() as ctx:
        ctx.prec = PRECISION
        for i in range(n_payments):
            month_index = first_month + i
            calendar_year, calendar_month = divmod(month_index, 12)
            calendar_month += 1
            year_offset = calendar_year - start_year
            remaining = n_payments - i
            annual_rate = _rate_for(rates, year_offset)
            monthly_rate = annual_rate / PAYMENTS_PER_YEAR

            # 1. rate change: recalculate over the remaining payments
            if annual_rate != current_rate:
                current_rate = annual_rate
                installment = calculate_installment(balance, monthly_rate, remaining)

            # 2. early repayment in January, before the installment
            early = Decimal('0')
            fee = Decimal('0')
            opening = balance
            if calendar_month == 1 and year_offset in repayments and year_offset not in applied:
                # a repayment above the outstanding principal is capped to it: the loan is cleared this month
                early = min(repayments[year_offset], balance)
                applied.add(year_offset)
                balance -= early
                fee = early * fee_rate
                if balance == 0:
                    rows.append(_row(i + 1, year_offset, annual_rate, opening, early, fee,
                                     Decimal('0'), Decimal('0'), Decimal('0'), balance,
                                     calendar_year, calendar_month))
                    break
                installment = calculate_installment(balance, monthly_rate, remaining)

            # 3. interest and principal for this payment
            interest = balance * monthly_rate
            amortization = min(installment - interest, balance)
            if i == n_payments - 1:
                # last scheduled payment: clear whatever is left (rounding residue)
                amortization = balance
            paid_installment = interest + amortization
            balance -= amortization
            rows.append(_row(i + 1, year_offset, annual_rate, opening, early, fee,
                             paid_installment, interest, amortization, balance,
                             calendar_year, calendar_month))
            if balance == 0:
                break

    unapplied = [y for y in repayments if y not in applied]
    if unapplied:
        year = start_year + min(unapplied)
        raise ValueError(f'early repayment for {year} falls after the loan is repaid')
    return rows


def _row(month_number, year_offset, annual_rate, opening, early, fee, installment, interest,
         amortization, closing, calendar_year, calendar_month):
    return {
        'month_number': month_number,
        'year_offset': year_offset,
        'annual_interest_rate': annual_rate,
        'opening_balance': opening,
        'early_repayment': early,
        'early_repayment_fee': fee,
        'monthly_installment': installment,
        'interest': interest,
        'principal_amortization': amortization,
        'closing_balance': closing,
        'total_monthly_payment': installment + early + fee,
        'calendar_year': calendar_year,
        'calendar_month': calendar_month,
    }


def _q(x):
    return float(Decimal(x).quantize(CENT, rounding=decimal.ROUND_HALF_UP))


@_precise
def to_dataframes(rows):
    """(monthly, yearly) DataFrames with the spec's columns, rounded to 2 decimal places."""
    monthly = pd.DataFrame([{c: r[c] for c in MONTHLY_COLUMNS} for r in rows], columns=MONTHLY_COLUMNS)
    money = [c for c in MONTHLY_COLUMNS if c not in ('month_number', 'year_offset', 'annual_interest_rate')]
    monthly_out = monthly.copy()
    monthly_out['annual_interest_rate'] = [float(r) for r in monthly['annual_interest_rate']]
    for c in money:
        monthly_out[c] = [_q(v) for v in monthly[c]]

    years = {}
    for r in rows:
        years.setdefault(r['calendar_year'], []).append(r)
    yearly_rows = []
    for year, items in years.items():
        yearly_rows.append({
            'year': year,
            'total_installments': _q(_sum(items, 'monthly_installment')),
            'total_principal_amortized': _q(_sum(items, 'principal_amortization')),
            'total_interest_paid': _q(_sum(items, 'interest')),
            'total_early_repayments': _q(_sum(items, 'early_repayment')),
            'total_early_repayment_fees': _q(_sum(items, 'early_repayment_fee')),
            'ending_balance': _q(items[-1]['closing_balance']),
            'total_paid': _q(_sum(items, 'total_monthly_payment')),
        })
    yearly = pd.DataFrame(yearly_rows, columns=YEARLY_COLUMNS)
    return monthly_out, yearly


@_precise
def _sum(rows, key):
    return sum((r[key] for r in rows), Decimal('0'))


def _totals(rows):
    return {
        'principal_repaid': _sum(rows, 'principal_amortization') + _sum(rows, 'early_repayment'),
        'interest_paid': _sum(rows, 'interest'),
        'early_repayments': _sum(rows, 'early_repayment'),
        'early_repayment_fees': _sum(rows, 'early_repayment_fee'),
        'total_paid': _sum(rows, 'total_monthly_payment'),
        'months': len(rows),
    }


@_precise
def report(principal, total_years, interest_rates, early_repayments=(), start_year=2027,
           start_month=4, initial_payment_offset=1):
    """Summary with and without early repayments, as a dict of Decimal values (2 decimals) and ints."""
    kwargs = {'principal': principal, 'total_years': total_years, 'interest_rates': interest_rates,
              'start_year': start_year, 'start_month': start_month,
              'initial_payment_offset': initial_payment_offset}
    with_repayments = _totals(simulate(early_repayments=early_repayments, **kwargs))
    baseline = _totals(simulate(early_repayments=(), **kwargs))
    savings = baseline['total_paid'] - with_repayments['total_paid']
    months_saved = baseline['months'] - with_repayments['months']
    return {
        'principal': _q(_d(principal)),
        'total_principal_repaid': _q(with_repayments['principal_repaid']),
        'total_interest_paid': _q(with_repayments['interest_paid']),
        'total_early_repayments': _q(with_repayments['early_repayments']),
        'total_early_repayment_fees': _q(with_repayments['early_repayment_fees']),
        'total_amount_paid': _q(with_repayments['total_paid']),
        'total_amount_paid_without_early_repayments': _q(baseline['total_paid']),
        'total_savings_vs_no_early_repayments': _q(savings),
        'months_without_early_repayments': baseline['months'],
        'months_with_early_repayments': with_repayments['months'],
        'months_saved': months_saved,
    }


if __name__ == '__main__':
    # Example: EUR 288,000 over 40 years. Rates and repayments are illustrative.
    principal = 288000
    total_years = 40
    interest_rates = [
        {'annual_rate': 0.0295, 'start_year_offset': 0},
        {'annual_rate': 0.03437, 'start_year_offset': 1},
        {'annual_rate': 0.032, 'start_year_offset': 5},
        {'annual_rate': 0.035, 'start_year_offset': 10},
    ]
    early_repayments = [
        (2, 5000),
        (5, 10000),
        (8, 7500),
    ]
    start_year = 2027

    rows = simulate(principal, total_years, interest_rates, early_repayments, start_year=start_year)
    monthly, yearly = to_dataframes(rows)
    pd.set_option('display.width', 200)
    pd.set_option('display.max_columns', None)
    print('Monthly schedule (first 15 and last 3 rows):')
    print(monthly.head(15).to_string(index=False))
    print('...')
    print(monthly.tail(3).to_string(index=False))
    print('\nYearly summary (first 5 and last 2 years):')
    print(yearly.head(5).to_string(index=False))
    print('...')
    print(yearly.tail(2).to_string(index=False))
    print('\nReport:')
    for key, value in report(principal, total_years, interest_rates, early_repayments,
                             start_year=start_year).items():
        print(f'  {key}: {value}')
