from datetime import date


def norm(s) -> str:
    """Trim and collapse repeated spaces."""
    return " ".join(str(s if s is not None else "").split())


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))