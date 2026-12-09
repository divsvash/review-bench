"""Controlled benchmark execution (Milestone 4): case loading, reviewer
adapter contract + baselines, seeded scheduling, and the coordinator
that joins reviewer output to the frozen evaluator, the private oracle
campaign, and immutable run records.

Trust boundary (stated honestly): adapters receive only ``CaseInput``.
No private paths or data are given to them, but in-process Python
adapters are trusted components — the Protocol does not prevent
filesystem access and is not a sandbox.
"""
