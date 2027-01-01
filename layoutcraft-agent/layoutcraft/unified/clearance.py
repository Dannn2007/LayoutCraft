"""Fixed 0.14 mm track and 0.56/0.30 mm via profile, distances in mm."""


def local_mm(pad):
    # Use the stricter override if a footprint and pad both specify a gap.
    parent = pad.GetParentFootprint()
    return max(0, pad.GetLocalClearance() or 0, parent.GetLocalClearance() or 0) / 1e6


def radii(hole, local):
    """Polygon to track/via centre, including 0.004 mm discretization margin."""
    gap = max(0.20, float(local))
    if hole:
        # The via must also keep the two drill edges at least 0.50 mm apart.
        return max(0.33, gap) + 0.074, max(0.654, gap + 0.284)
    return gap + 0.074, gap + 0.284
