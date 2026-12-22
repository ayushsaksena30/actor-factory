def leaderboard(entries, top=None, lower_is_better=False):
    """Rank players and return (rank, name, score) rows.

    Returns at most `top` rows. Ties keep their input order and get
    consecutive ranks. Players without a score are left out.
    """
