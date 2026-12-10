# /marketmirror/loans.py
from dataclasses import dataclass
from math import expm1, log1p


@dataclass(frozen=True)
class Loan:
    principal: float
    annual_mi: float
    upfront_fee: float
    minimum_down: float
    duration: int

    def insurance(self, balance, price, month):
        # Monthly mortgage insurance applies only while a balance and coverage remain.
        return balance * self.annual_mi / 12 if balance > 0 and month <= self.duration else 0.0


class Conventional:
    def build(self, price, down, term):
        # The prototype uses an illustrative insurance rate below twenty percent down.
        insurance_rate = .005 if down / price < .2 else 0
        return Loan(price - down, insurance_rate, 0, .03, term * 12)


class FHA:
    def build(self, price, down, term):
        # These illustrative FHA costs do not represent a complete HUD schedule.
        principal = price - down
        loan_to_value = principal / price
        fee = principal * .0175
        insurance_rate = (.004 if loan_to_value <= .9 else .007) if term == 15 else (.005 if loan_to_value <= .95 else .0055)
        duration = 132 if loan_to_value <= .9 else term * 12
        return Loan(principal + fee, insurance_rate, fee, .035, duration)


class VA:
    def build(self, price, down, term):
        # The prototype uses an illustrative first-use funding fee and no monthly insurance.
        fraction = down / price
        fee_rate = .0125 if fraction >= .1 else .015 if fraction >= .05 else .0215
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
