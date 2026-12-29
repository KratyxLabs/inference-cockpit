"""Compatibility interface: request tracking now owns lane lifecycles."""

if __package__:
    from .request_tracker import RequestTracker as LaneTracker, get_tracker as get_lane_tracker
else:  # Direct checkout: python3 dashboard.py
    from request_tracker import RequestTracker as LaneTracker, get_tracker as get_lane_tracker
