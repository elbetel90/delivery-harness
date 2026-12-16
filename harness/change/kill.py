"""A run flag that stops the next stage. It does not roll back a payment.
"""


def is_killed(connection, run_id):
    """True when this run's kill flag is set."""
    if not run_id:
        return False
    row = connection.execute(
        "SELECT kill_flag FROM runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        return False
    return int(row["kill_flag"] or 0) == 1


def set_killed(connection, run_id):
    """Set the flag. The current stage is left to finish on its own."""
    if not run_id:
        raise ValueError("missing run_id")
    connection.execute(
        "UPDATE runs SET kill_flag = 1 WHERE run_id = ?",
        (run_id,),
    )
    if connection.isolation_level is not None:
        connection.commit()
