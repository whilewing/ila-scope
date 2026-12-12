"""Fixed validity margins shared by the two offline matched-filter paths."""
from __future__ import annotations
import math


def symbol_margins(group_delay_samples, sps, input_edge_samples=0):
    """Exclude missing FIR history and resampler/linear-interpolator edges.

    After causal FIR output is shifted by its group delay, the right-hand
    group-delay samples are already absent. The left side still needs a full
    group delay, plus resampler support and one interpolation sample. Keep the
    historical 20-symbol acquisition and 50-symbol measurement guards where
    those are longer; never choose margins from EVM scores or signal quality.
    """
    valid_head = math.ceil((group_delay_samples + input_edge_samples + 1) / sps)
    valid_tail = math.ceil((input_edge_samples + 1) / sps)
    return max(20, valid_head), max(50, valid_head), max(50, valid_tail)
