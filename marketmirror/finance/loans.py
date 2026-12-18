# /marketmirror/finance/loans.py
from dataclasses import dataclass
from math import expm1, log1p

# HUD Mortgagee Letter 2023-05 (case numbers endorsed on or after March 20, 2023).
FHA_UPFRONT_RATE = .0175  # report value; the active value comes from Settings > Calculations
FHA_HIGH_BALANCE = 726200
from marketmirror.finance import calc_settings as cs


@dataclass(frozen=True)
class Loan:
    principal: float
    annual_mi: float
    upfront_fee: float
    minimum_down: float
    duration: int
    basis: str = 'none'  # 'original' (conventional PMI) or 'annual_average' (FHA MIP)

    def insurance(self, month, schedule):
        """Monthly mortgage insurance for loan month 1..N.

        schedule[k] is the scheduled balance at the start of loan month k+1.
        Conventional PMI is charged on the original loan amount (Table 13).
        FHA annual MIP is charged on the average scheduled balance for the
        loan year containing this month (HUD ML 2023-05).
        """
        if self.annual_mi <= 0 or month > self.duration or month > len(schedule) or schedule[month - 1] <= 0:
            return 0.0
        if self.basis == 'original':
            return self.principal * self.annual_mi / 12
        start = (month - 1) // 12 * 12
        year = [b for b in schedule[start:start + 12] if b > 0]
        return (sum(year) / len(year)) * self.annual_mi / 12 if year else 0.0


class Conventional:
    def build(self, price, down, term):
        # The prototype uses an illustrative insurance rate below twenty percent down.
        insurance_rate = cs.value('conventional_pmi') if down / price < cs.value('conventional_pmi_threshold') else 0
        return Loan(price - down, insurance_rate, 0, cs.value('conventional_min_down'), term * 12, 'original')


def fha_annual_rate(base_loan, loan_to_value, term):
    """Annual MIP rate and duration in months from HUD ML 2023-05."""
    high = base_loan > cs.value('fha_high_balance')
    if term > 15:
        rate = (.0070 if loan_to_value <= .95 else .0075) if high else (.0050 if loan_to_value <= .95 else .0055)
        duration = 132 if loan_to_value <= .90 else term * 12
    else:
        if high:
            rate = .0015 if loan_to_value <= .78 else .0040 if loan_to_value <= .90 else .0065
        else:
            rate = .0015 if loan_to_value <= .90 else .0040
        duration = 132 if loan_to_value <= .90 else term * 12
    return rate, duration


class FHA:
    def build(self, price, down, term):
        base = price - down
        loan_to_value = base / price
        fee = base * cs.value('fha_upfront')
        rate, duration = fha_annual_rate(base, loan_to_value, term)
        return Loan(base + fee, rate, fee, cs.value('fha_min_down'), duration, 'annual_average')


class VA:
    def build(self, price, down, term):
        # First-use VA funding fee by down payment; no monthly mortgage insurance.
        fraction = down / price
        fee_rate = cs.value('va_fee_high') if fraction >= .1 else cs.value('va_fee_mid') if fraction >= .05 else cs.value('va_fee_low')
        principal = price - down
        fee = principal * fee_rate
        return Loan(principal + fee, 0, fee, 0, 0)


def strategy(name):
    return {'conventional': Conventional, 'fha': FHA, 'va': VA}[name]()


def payment(principal, annual_rate, months):
    # Fixed payment equals principal times monthly rate divided by one minus the discount factor.
    monthly_rate = annual_rate / 1200
    if monthly_rate == 0:
        return principal / months
    discount_denominator = -expm1(-months * log1p(monthly_rate))
    return principal * monthly_rate / discount_denominator


def schedule(principal, annual_rate, months, monthly_payment=None):
    """Scheduled balance at the start of each loan month (payments assumed current)."""
    monthly_payment = payment(principal, annual_rate, months) if monthly_payment is None else monthly_payment
    out = []
    balance = principal
    for _ in range(months):
        out.append(balance)
        interest = balance * annual_rate / 1200
        balance = max(0., balance + interest - min(monthly_payment, balance + interest))
    return out
