def exact_tadpole_defect(flux: int, n_branes: int) -> int:
    """Return exact integer defect against K3xT2 tadpole cancellation (flux + n = 24)."""
    return (flux + n_branes) - 24
