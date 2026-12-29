def helper(value):
    return value + 1


def outer(flag):
    def nested_name():
        return helper(1)

    if flag:
        xé = helper(
            flag,
        )
    else:
        xé = 0
    return xé


def duplicate_one():
    def same():
        return helper(2)

    return same()


def duplicate_two():
    def same():
        return helper(3)

    return same()
