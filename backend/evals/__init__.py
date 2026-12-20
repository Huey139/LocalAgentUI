"""Evals for the acceptance system (V2.22.0.0).

Each case is a deliverable (correct, or with a defect seen in a real project run) and the
contract checks or QA verdict the system applies to it. The suite measures two rates:
missed defects (a wrong deliverable accepted) and false alarms (a right one rejected).

Run: python -m backend.evals.run
"""
