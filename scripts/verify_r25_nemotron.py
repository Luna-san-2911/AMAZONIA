"""Collect R25 responses using the frozen R14 Home configuration."""
from verify_r14_nemotron import collect


if __name__ == "__main__":
    collect(max_cases=5)
