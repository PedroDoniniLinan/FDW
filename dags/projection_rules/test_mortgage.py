"""Unit tests for projection_rules.mortgage. Run from dags/:
    python -m unittest projection_rules.test_mortgage
"""

import unittest
from decimal import Decimal

from projection_rules.mortgage import (
    MONTHLY_COLUMNS,
    YEARLY_COLUMNS,
    calculate_installment,
    report,
    simulate,
    to_dataframes,
)

START = 2027
ONE_RATE = [{'annual_rate': 0.0295, 'start_year_offset': 0}]


def close(a, b, tol=Decimal('0.000001')):
    return abs(Decimal(a) - Decimal(b)) <= tol


class InstallmentTests(unittest.TestCase):
    def test_matches_closed_form_annuity(self):
        # 288,000 at 2.95% nominal over 480 monthly payments: known annuity value 1022.71
        value = calculate_installment(288000, Decimal('0.0295') / 12, 480)
        self.assertEqual(round(value, 2), Decimal('1022.71'))

    def test_zero_rate_is_principal_over_months(self):
        self.assertEqual(calculate_installment(120000, 0, 120), Decimal('1000'))

    def test_rejects_non_positive_remaining_months(self):
        with self.assertRaises(ValueError):
            calculate_installment(1000, Decimal('0.01'), 0)

    def test_float_inputs_use_decimal_string_form(self):
        # 0.0295 must not pick up float noise: the installment should match the Decimal input
        from_float = calculate_installment(288000, 0.0295 / 12, 480)
        from_decimal = calculate_installment(288000, Decimal('0.0295') / 12, 480)
        self.assertTrue(close(from_float, from_decimal, Decimal('0.0000001')))


class RateTransitionTests(unittest.TestCase):
    def test_installment_is_constant_within_one_rate(self):
        rows = simulate(100000, 10, ONE_RATE, start_year=START)
        installments = {r['monthly_installment'].quantize(Decimal('0.0001')) for r in rows[:-1]}
        self.assertEqual(len(installments), 1)

    def test_installment_recalculated_at_rate_change(self):
        rates = [{'annual_rate': 0.02, 'start_year_offset': 0},
                 {'annual_rate': 0.05, 'start_year_offset': 1}]
        rows = simulate(100000, 10, rates, start_year=START)
        # first payment of calendar year START+1 is January, payment 9 (index 8)
        change = rows[8]
        self.assertEqual(change['year_offset'], 1)
        self.assertEqual(change['annual_interest_rate'], Decimal('0.05'))
        expected = calculate_installment(change['opening_balance'], Decimal('0.05') / 12, 120 - 8)
        self.assertTrue(close(change['monthly_installment'], expected))
        self.assertGreater(change['monthly_installment'], rows[7]['monthly_installment'])

    def test_multiple_rate_changes_and_non_fixed_periods(self):
        rates = [{'annual_rate': 0.01, 'start_year_offset': 0},
                 {'annual_rate': 0.03, 'start_year_offset': 3},
                 {'annual_rate': 0.02, 'start_year_offset': 7}]
        rows = simulate(100000, 10, rates, start_year=START)
        seen = {r['year_offset']: r['annual_interest_rate'] for r in rows}
        self.assertEqual(seen[0], Decimal('0.01'))
        self.assertEqual(seen[2], Decimal('0.01'))
        self.assertEqual(seen[3], Decimal('0.03'))
        self.assertEqual(seen[7], Decimal('0.02'))

    def test_rates_are_sorted_before_use(self):
        rates = [{'annual_rate': 0.05, 'start_year_offset': 4},
                 {'annual_rate': 0.02, 'start_year_offset': 0}]
        rows = simulate(100000, 10, rates, start_year=START)
        self.assertEqual(rows[0]['annual_interest_rate'], Decimal('0.02'))

    def test_zero_interest_period(self):
        rows = simulate(12000, 1, [{'annual_rate': 0, 'start_year_offset': 0}], start_year=START)
        self.assertTrue(all(r['interest'] == 0 for r in rows))
        self.assertTrue(close(rows[0]['principal_amortization'], Decimal('12000') / 12))
        self.assertEqual(rows[-1]['closing_balance'], 0)

    def test_zero_interest_then_positive_rate(self):
        rates = [{'annual_rate': 0, 'start_year_offset': 0},
                 {'annual_rate': 0.03, 'start_year_offset': 1}]
        rows = simulate(100000, 10, rates, start_year=START)
        self.assertEqual(rows[0]['interest'], 0)
        self.assertGreater(rows[9]['interest'], 0)
        self.assertEqual(rows[-1]['closing_balance'], 0)


class EarlyRepaymentTests(unittest.TestCase):
    def setUp(self):
        self.base = simulate(100000, 10, ONE_RATE, start_year=START)
        self.rows = simulate(100000, 10, ONE_RATE, [(2, 5000)], start_year=START)
        # January of START+2 is payment index 20 (payment number 21)
        self.jan = next(r for r in self.rows if r['early_repayment'] > 0)

    def test_repayment_happens_in_january_of_the_offset_year(self):
        self.assertEqual(self.jan['year_offset'], 2)
        self.assertEqual(self.jan['month_number'], 21)

    def test_repayment_reduces_principal_by_exact_amount(self):
        repaid_principal = self.jan['opening_balance'] - self.jan['closing_balance'] \
            - self.jan['principal_amortization']
        self.assertEqual(repaid_principal, Decimal('5000'))

    def test_fee_is_half_percent_and_not_from_principal(self):
        self.assertEqual(self.jan['early_repayment_fee'], Decimal('25'))
        self.assertTrue(close(self.jan['total_monthly_payment'],
                              self.jan['monthly_installment'] + Decimal('5000') + Decimal('25')))

    def test_installment_is_lower_after_repayment_and_term_is_unchanged(self):
        before = self.base[self.jan['month_number'] - 1]['monthly_installment']
        self.assertLess(self.jan['monthly_installment'], before)
        expected = calculate_installment(self.jan['opening_balance'] - Decimal('5000'),
                                         Decimal('0.0295') / 12,
                                         120 - self.jan['month_number'] + 1)
        self.assertTrue(close(self.jan['monthly_installment'], expected))
        self.assertEqual(len(self.rows), len(self.base))
        self.assertEqual(self.rows[-1]['closing_balance'], 0)

    def test_several_repayments_in_same_year_are_summed(self):
        rows = simulate(100000, 10, ONE_RATE, [(2, 3000), (2, 2000)], start_year=START)
        jan = next(r for r in rows if r['early_repayment'] > 0)
        self.assertEqual(jan['early_repayment'], Decimal('5000'))
        self.assertEqual(sum(1 for r in rows if r['early_repayment'] > 0), 1)

    def test_repayment_in_rate_change_year_uses_new_rate(self):
        rates = [{'annual_rate': 0.02, 'start_year_offset': 0},
                 {'annual_rate': 0.04, 'start_year_offset': 2}]
        rows = simulate(100000, 10, rates, [(2, 5000)], start_year=START)
        jan = next(r for r in rows if r['early_repayment'] > 0)
        self.assertEqual(jan['annual_interest_rate'], Decimal('0.04'))
        expected = calculate_installment(jan['opening_balance'] - Decimal('5000'),
                                         Decimal('0.04') / 12, 120 - jan['month_number'] + 1)
        self.assertTrue(close(jan['monthly_installment'], expected))

    def test_repayment_larger_than_balance_is_capped_and_ends_loan(self):
        base = simulate(100000, 10, ONE_RATE, start_year=START)
        rows = simulate(100000, 10, ONE_RATE, [(2, 200000)], start_year=START)
        last = rows[-1]
        # the repayment is January of year 2 (payment 21): the balance left at that point is what is repaid
        self.assertEqual(last['month_number'], 21)
        self.assertEqual(last['closing_balance'], 0)
        self.assertEqual(last['monthly_installment'], 0)
        self.assertEqual(last['early_repayment'], last['opening_balance'])
        self.assertLess(last['early_repayment'], Decimal('200000'))
        self.assertTrue(close(last['early_repayment_fee'], last['early_repayment'] * Decimal('0.005')))
        self.assertLess(len(rows), len(base))

    def test_repayment_at_offset_zero_raises(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, ONE_RATE, [(0, 5000)], start_year=START)

    def test_repayment_outside_term_raises(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, ONE_RATE, [(10, 5000)], start_year=START)

    def test_non_positive_repayment_raises(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, ONE_RATE, [(2, 0)], start_year=START)

    def test_repayment_after_loan_paid_off_raises(self):
        # repay everything in year 1, then try again in year 5
        with self.assertRaises(ValueError):
            simulate(100000, 10, ONE_RATE, [(1, 99000), (5, 1000)], start_year=START)


class PayoffTests(unittest.TestCase):
    def test_full_repayment_stops_schedule_before_maturity(self):
        # repay exactly the balance outstanding in January of year 1 (payment 9)
        balance = simulate(100000, 10, ONE_RATE, start_year=START)[8]['opening_balance']
        rows = simulate(100000, 10, ONE_RATE, [(1, balance)], start_year=START)
        self.assertLess(len(rows), 120)
        last = rows[-1]
        self.assertEqual(last['closing_balance'], 0)
        self.assertEqual(last['monthly_installment'], 0)
        self.assertEqual(last['early_repayment'], balance)
        self.assertTrue(close(last['early_repayment_fee'], balance * Decimal('0.005')))

    def test_final_installment_is_smaller_or_equal_and_balance_ends_at_zero(self):
        rows = simulate(288000, 40, ONE_RATE, [(2, 5000), (5, 10000)], start_year=START)
        standard = rows[0]['monthly_installment']
        self.assertLessEqual(rows[-1]['monthly_installment'], standard)
        self.assertEqual(rows[-1]['closing_balance'], 0)
        self.assertTrue(all(r['closing_balance'] >= 0 for r in rows))

    def test_balance_never_negative_with_tiny_loan(self):
        rows = simulate(Decimal('0.03'), 1, ONE_RATE, start_year=START)
        self.assertTrue(all(r['closing_balance'] >= 0 for r in rows))
        self.assertEqual(rows[-1]['closing_balance'], 0)

    def test_payoff_without_repayments_has_full_term(self):
        rows = simulate(100000, 10, ONE_RATE, start_year=START)
        self.assertEqual(len(rows), 120)


class ValidationTests(unittest.TestCase):
    def test_negative_rate_raises(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, [{'annual_rate': -0.01, 'start_year_offset': 0}], start_year=START)

    def test_first_rate_must_start_at_offset_zero(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, [{'annual_rate': 0.02, 'start_year_offset': 1}], start_year=START)

    def test_rate_offset_outside_term_raises(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, [{'annual_rate': 0.02, 'start_year_offset': 0},
                                  {'annual_rate': 0.03, 'start_year_offset': 10}], start_year=START)

    def test_duplicate_rate_offsets_raise(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, [{'annual_rate': 0.02, 'start_year_offset': 0},
                                  {'annual_rate': 0.03, 'start_year_offset': 0}], start_year=START)

    def test_only_monthly_payments_supported(self):
        with self.assertRaises(ValueError):
            simulate(100000, 10, ONE_RATE, start_year=START, payments_per_year=4)

    def test_non_positive_principal_raises(self):
        with self.assertRaises(ValueError):
            simulate(0, 10, ONE_RATE, start_year=START)


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.rows = simulate(288000, 40, ONE_RATE, [(2, 5000), (5, 10000)], start_year=START)

    def test_monthly_columns(self):
        monthly, _ = to_dataframes(self.rows)
        self.assertEqual(list(monthly.columns), MONTHLY_COLUMNS)
        self.assertEqual(len(monthly), len(self.rows))

    def test_yearly_columns_and_totals(self):
        monthly, yearly = to_dataframes(self.rows)
        self.assertEqual(list(yearly.columns), YEARLY_COLUMNS)
        self.assertAlmostEqual(yearly['total_paid'].sum(), monthly['total_monthly_payment'].sum(), places=0)
        self.assertAlmostEqual(yearly['total_early_repayments'].sum(), 15000, places=2)

    def test_report_principal_and_fee_consistency(self):
        result = report(288000, 40, ONE_RATE, [(2, 5000), (5, 10000)], start_year=START)
        self.assertEqual(result['total_principal_repaid'], Decimal('288000.00'))
        self.assertEqual(result['total_early_repayment_fees'], Decimal('75.00'))
        self.assertGreater(result['total_savings_vs_no_early_repayments'], 0)
        self.assertEqual(result['months_saved'], 0)

    def test_report_months_saved_when_repayment_pays_off_loan(self):
        balance = simulate(100000, 10, ONE_RATE, start_year=START)[8]['opening_balance']
        result = report(100000, 10, ONE_RATE, [(1, balance)], start_year=START)
        self.assertGreater(result['months_saved'], 0)
        self.assertEqual(result['months_saved'],
                         result['months_without_early_repayments'] - result['months_with_early_repayments'])


class MortgageLeafTests(unittest.TestCase):
    """The `mortgage` leaf in the projection model: where the payments land, and that they match mortgage.py."""

    def setUp(self):
        from projection_rules.model import MODEL
        from projection_rules.projector import build_params
        self.params = build_params()
        self.leaf = next(x for x in MODEL[('Expenses', 'Shared', 'House')] if x['name'] == 'mortgage')

    def test_payments_start_in_may_of_house_year(self):
        from projection_rules.components import EVALUATORS
        n = 12 * 60
        series = EVALUATORS[self.leaf['type']](self.leaf, n, self.params)
        house_year = int(self.params['house_year'])
        may = (house_year - 2024) * 12 + 4          # May is calendar month index 4 (0 = January)
        self.assertEqual(sum(series[:may]), 0)       # nothing before May (April holds the downpayment)
        self.assertGreater(series[may], 0)

    def test_leaf_total_matches_schedule_total(self):
        from projection_rules.components import EVALUATORS
        from projection_rules.mortgage import simulate
        n = 12 * 60
        series = EVALUATORS[self.leaf['type']](self.leaf, n, self.params)
        rows = simulate(
            principal=self.params['mortgage_principal'], total_years=self.params['mortgage_years'],
            interest_rates=self.params['mortgage_rates'],
            early_repayments=self.params['mortgage_early_repayments'],
            start_year=int(self.params['house_year']))
        expected = float(sum(r['total_monthly_payment'] for r in rows))
        self.assertAlmostEqual(sum(series), expected, places=4)


class MortgageInsuranceTests(unittest.TestCase):
    """The `mortgage_insurance` leaf: starts at the initial monthly amount, rises each loan year, and
    averages the given yearly amount over the loan. Paid only while the loan is outstanding."""

    INITIAL = 100          # monthly, first loan year -> 1200 a year
    AVERAGE = 2400         # yearly average over the loan -> last loan year must be 3600 a year (300 a month)

    def setUp(self):
        from projection_rules.components import EVALUATORS
        from projection_rules.model import MODEL
        from projection_rules.projector import build_params
        self.leaf = next(x for x in MODEL[('Expenses', 'Shared', 'House')] if x['name'] == 'mortgage_insurance')
        self.params = build_params({'mortgage_insurance_initial': self.INITIAL,
                                    'mortgage_insurance_average': self.AVERAGE})
        self.n = 12 * 60
        self.series = EVALUATORS[self.leaf['type']](self.leaf, self.n, self.params)
        self.first_k = next(k for k, v in enumerate(self.series) if v > 0)

    def test_first_loan_year_costs_initial_monthly_amount(self):
        self.assertTrue(all(abs(v - self.INITIAL) < 1e-9 for v in self.series[self.first_k:self.first_k + 12]))

    def test_starts_with_the_first_installment(self):
        from projection_rules.components import EVALUATORS
        mortgage = next(x for x in MODEL_HOUSE() if x['name'] == 'mortgage')
        installments = EVALUATORS['mortgage'](mortgage, self.n, self.params)
        self.assertEqual(self.first_k, next(k for k, v in enumerate(installments) if v > 0))

    def test_last_loan_year_is_set_so_the_average_matches(self):
        last_k = max(k for k, v in enumerate(self.series) if v > 0)
        self.assertEqual(last_k - self.first_k, 12 * 40 - 1)      # full 40-year term, no early payoff
        last_year = self.series[last_k - 11:last_k + 1]
        self.assertTrue(all(abs(v - 300) < 1e-9 for v in last_year))   # 2 x 2400 - 1200 = 3600 a year

    def test_cost_rises_once_a_year_and_never_falls(self):
        yearly = [sum(self.series[self.first_k + 12 * y:self.first_k + 12 * (y + 1)]) for y in range(40)]
        self.assertTrue(all(b >= a for a, b in zip(yearly, yearly[1:])))
        self.assertTrue(all(b > a for a, b in zip(yearly, yearly[1:])))   # strictly rising each year
        self.assertAlmostEqual(yearly[0], self.INITIAL * 12, places=6)
        self.assertAlmostEqual(yearly[-1], 2 * self.AVERAGE - self.INITIAL * 12, places=6)

    def test_average_annual_cost_over_the_loan_equals_input(self):
        yearly = [sum(self.series[self.first_k + 12 * y:self.first_k + 12 * (y + 1)]) for y in range(40)]
        self.assertAlmostEqual(sum(yearly) / 40, self.AVERAGE, places=6)

    def test_average_below_half_the_first_year_cost_raises(self):
        from projection_rules.components import EVALUATORS
        params = dict(self.params, mortgage_insurance_average=500)    # 500 < 1200 / 2
        with self.assertRaises(ValueError):
            EVALUATORS[self.leaf['type']](self.leaf, self.n, params)

    def test_stops_when_loan_is_repaid(self):
        from projection_rules.components import EVALUATORS
        from projection_rules.mortgage import simulate
        balance = simulate(self.params['mortgage_principal'], 40, self.params['mortgage_rates'],
                           start_year=2027)[8]['opening_balance']
        params = dict(self.params, mortgage_early_repayments=[(1, balance)])
        series = EVALUATORS[self.leaf['type']](self.leaf, self.n, params)
        last_k = max(k for k, v in enumerate(series) if v > 0)
        self.assertLess(last_k - self.first_k, 12 * 40 - 1)
        self.assertTrue(all(v == 0 for v in series[last_k + 1:]))

    def test_oversized_repayment_ends_insurance_with_the_loan(self):
        from projection_rules.components import EVALUATORS
        params = dict(self.params, mortgage_early_repayments=[(1, 10 ** 9)])    # far above the balance
        series = EVALUATORS[self.leaf['type']](self.leaf, self.n, params)
        last_k = max(k for k, v in enumerate(series) if v > 0)
        self.assertLess(last_k - self.first_k, 12 * 40 - 1)
        self.assertTrue(all(v == 0 for v in series[last_k + 1:]))

    def test_leaf_is_in_house_category(self):
        self.assertIn(self.leaf, MODEL_HOUSE())


def MODEL_HOUSE():
    from projection_rules.model import MODEL
    return MODEL[('Expenses', 'Shared', 'House')]


if __name__ == '__main__':
    unittest.main()
