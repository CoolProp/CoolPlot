# -*- coding: utf-8 -*-
"""
The region around a cycle: TpLimits.around
==========================================

A propane (R290) heat pump, evaporating at 0 deg C and condensing at
50 deg C with 5 K of superheat, on two p-h charts with the same lines.
The left chart computes its lines over the default region, the whole
fluid from the triple point up; the cycle takes a small part of it and
the round values of the isotherms come every 50 K. The right chart uses
:meth:`coolplot.TpLimits.around` with the cycle: the region reaches 40 K
below its coldest and above its hottest state, and from half its lowest
to twice its highest pressure. The lines stay where the cycle is and
come every 10 K.

``dT_margin_K`` and ``p_factor`` set the margin. The region is fixed once
it is set: moving a state of the cycle outside it does not widen it.

Run with:  python examples/limits_around_cycle.py
Writes limits_around_cycle.png.
"""
import matplotlib
matplotlib.use("Agg")   # this example only writes a file
import matplotlib.pyplot as plt

from coolplot import PropertyDiagram, TpLimits
from coolplot.render.mpl import MatplotlibRenderer
from coolplot.thermo.cycles import simple_compression

cycle = simple_compression("R290", T_evap_C=0.0, T_cond_C=50.0, dT_sh_K=5.0)
limits = TpLimits.around(cycle)
print("Region around the cycle: {0:.1f} to {1:.1f} deg C, {2:.2f} to {3:.2f} bar".format(
    limits.T_min - 273.15, limits.T_max - 273.15, limits.p_min / 1e5, limits.p_max / 1e5))

fig, axes = plt.subplots(1, 2, figsize=(14, 6), layout="constrained")
charts = [("Default region", "DEF"), ("TpLimits.around(cycle)", limits)]
for (title, tp_limits), ax in zip(charts, axes):
    diagram = PropertyDiagram("R290", "ph", units="engineering", tp_limits=tp_limits)
    diagram.title = "R290 heat pump, " + title
    diagram.set_default_lines(rounding=True)
    diagram.add_cycle(cycle)
    diagram.draw(MatplotlibRenderer(ax=ax))
fig.savefig("limits_around_cycle.png", dpi=110)
plt.close(fig)   # the file is the result; the gallery shows it once
