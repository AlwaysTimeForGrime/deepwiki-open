"""Pilot fixture module."""

import json


def helper(x):
    return x + 1


def multiline(a, b):
    total = helper(a)
    payload = json.dumps({"total": total})
    return payload


def plain(x):
    return x * 2


class Greeter:
    def greet(self, name):
        return f"hi {name}"
