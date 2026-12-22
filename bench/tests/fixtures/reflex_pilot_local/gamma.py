"""Gamma module for the local-stage pilot fixture."""

from beta import Base


def make_base():
    return Base()


class Derived(Base):
    pass


def error_type():
    return ValueError
