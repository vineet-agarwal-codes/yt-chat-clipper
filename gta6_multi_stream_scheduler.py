"""
Backwards-compatible alias for MultiStreamClipper.
Use multi_stream_scheduler.MultiStreamClipper for new integrations.
"""

from multi_stream_scheduler import MultiStreamClipper

GTA6MultiStreamClipper = MultiStreamClipper

__all__ = ["MultiStreamClipper", "GTA6MultiStreamClipper"]
