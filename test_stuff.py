
def test_func1(something):
    return test_func2(something + 5)

def test_func2(something):
    return test_func1(something - 5)


