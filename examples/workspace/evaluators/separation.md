---
title: Background rejection at a fixed signal efficiency
inputs:
  signal: The sample to keep
  background: The sample to reject
settings:
  signal_efficiency: Share of the signal to keep, 0 to 1
metrics:
  background_rejection: Share of the background events above the cut
  signal_efficiency: Share of the signal events below the cut
  cut: Upper edge of the accepted values
---
Accepts values of one variable up to a cut: the first bin edge at which enough of the signal events are
kept.

Signal and background are histograms of one dimensionless variable that is low for the signal. There
is no interpolation within a bin, no systematic uncertainty and no independent validation of the cut.

## Uncertainties

The uncertainty of an efficiency is the standard deviation of what the true one may be after the
counted events, so it is not zero where all events passed or none did. For the rejection it also
includes that the cut depends on the signal events: the signal histogram is drawn again from itself
many times (a bootstrap), and the cut is chosen anew each time. The uncertainty of the cut is the
spread of these cuts, zero if all are the same bin edge. If the histogram ends so early that some of
them would lie beyond its last edge, the result is invalid: what they reject is not known.
