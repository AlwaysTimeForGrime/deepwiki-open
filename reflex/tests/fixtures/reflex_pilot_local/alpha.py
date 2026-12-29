"""Alpha module for the local-stage pilot fixture."""

import beta
from beta import helper


def caller_one(x):
    return helper(x) + beta.helper(x)


def caller_two():
    return caller_one(1)


def describe_helper():
    return helper
