"""Investigation product.

Reads raw execution logs only. It does not import the evaluation judge and it
does not start from a planted root cause. Ranked candidates come from measured
data age, perception execution time, and whether planning.py reproduces the
recorded outputs on the inputs those steps actually consumed.
"""
