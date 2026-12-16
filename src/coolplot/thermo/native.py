# -*- coding: utf-8 -*-
"""Lines computed by CoolProp's own copy of these numerics (``CoolProp.Plot``).

CoolProp carries a C++ port of :mod:`coolplot.thermo.isolines`,
:mod:`coolplot.thermo.tracer` and :mod:`coolplot.thermo.stepping` as
``CoolProp::Plot`` (src/CoolPropPlot.cpp), exposed to Python as
``CoolProp.CoolProp.Plot`` (the legacy ``CoolProp.Plots`` package is the
old plotting code, not this). When the installed CoolProp has it, the engine computes
its isolines there: the same algorithm, point for point, with the GIL
released while it runs (the time of a chart is mostly CoolProp's own
solvers, so the gain is the Python overhead: half of a pure-fluid chart,
a tenth of a blend's). Without it, or with the native mode "off"
(:func:`coolplot.core.implementation.set_native_mode`, or the environment variable
``COOLPLOT_NATIVE=0``), the Python modules do the work. Both give the same
curves up to the noise of CoolProp's solvers; the Python copy stays the
reference the tests check.

What the port does not cover is left to Python here: fluids with binary
interaction parameters changed on the state (they cannot be named in a
fluid string; a mixture given as an AbstractState or a predefined blend
carries CoolProp's own values, which count as unchanged), fraction bases
other than mole (mass for incompressibles), and axes the port does not
know. The lines of constant quality of a tabular backend (BICUBIC, TTSE)
are drawn with the equation of state the tables came from, as in
:mod:`coolplot.thermo.isolines`.

The mode is read when a line is computed, and the engine's curve cache
keys curves by it, so the two implementations never share an entry.
Change the mode before building a chart, not while one is being computed.
CoolProp's released wheels have the port from 8.1.0 on, but only the
port of 8.2.0 and later is used (:data:`PORT_VERSION`): the port of 8.1
lacks the fixes of CoolProp issue 3586 and places some points
differently. With an older CoolProp the tests that need the port skip.
"""
from __future__ import annotations

import importlib
import threading
from collections import OrderedDict
from typing import Any, Dict, Optional, Tuple

import numpy as np

from ..core.implementation import native_mode
from ..core.floats import same_number
from .isolines import Curve, _base_backend_fluid

# Looked up by name rather than imported: CoolProp's type stubs declare
# Plot from 8.1 on, and the type check has to pass with 8.0 too
_Plot: Any = None
try:
    import CoolProp
    _Plot = getattr(importlib.import_module("CoolProp.CoolProp"), "Plot", None)
except Exception:   # no CoolProp at all
    _Plot = None

# Quantity keys of coolplot mapped to CoolProp's parameters
_KEYS = {}
if _Plot is not None:
    _KEYS = {"T": CoolProp.iT, "p": CoolProp.iP, "h": CoolProp.iHmass, "s": CoolProp.iSmass,
             "rho": CoolProp.iDmass, "u": CoolProp.iUmass, "Q": CoolProp.iQ}


#: The first CoolProp release whose port steps and checks states as the
#: Python numerics do: with the step floored at MIN_STEP, and two-phase
#: states of a mixture refused when they miss the mass balance (CoolProp
#: issue 3586, fixed by CoolProp pull request 3589 for 8.2.0).
PORT_VERSION = (8, 2, 0)


def port_is_current(version: str) -> bool:
    """Whether a CoolProp version string names a release from PORT_VERSION on.

    A development build ("8.2.0dev") does not count: it may predate a fix
    of its own version number.
    """
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdecimal() for part in parts):
        return False
    return tuple(int(part) for part in parts) >= PORT_VERSION


def available() -> bool:
    """Whether the installed CoolProp carries a ``CoolProp.CoolProp.Plot`` that is used."""
    return (_Plot is not None and hasattr(_Plot, "PropertyPlot")
            and port_is_current(str(getattr(CoolProp, "__version__", ""))))


def enabled() -> bool:
    """Whether the engine uses the port: it is available and the native mode is not "off".

    See :func:`coolplot.core.implementation.set_native_mode`.
    """
    return available() and native_mode() != "off"


# The default binary interaction parameters of a mixture: (i, j, name) -> value, by (backend, components)
_DEFAULT_INTERACTIONS: Dict[Tuple[str, Tuple[str, ...]], Dict[Tuple[int, int, str], float]] = {}


def _interactions_are_default(backend: str, components, interactions) -> bool:
    """Whether the binary interaction parameters of a model are the ones CoolProp gives the mixture itself.

    A model made from an AbstractState or a predefined blend snapshots every
    parameter CoolProp reports; only a changed one keeps the model out of
    the port.
    """
    key = (backend, tuple(components))
    defaults = _DEFAULT_INTERACTIONS.get(key)
    if defaults is None:
        try:
            state = CoolProp.AbstractState(backend, "&".join(components))
            defaults = {}
            for i, j, name, _ in interactions:
                try:
                    defaults[(i, j, name)] = float(state.get_binary_interaction_double(i, j, name))
                except Exception:
                    pass
        except Exception:
            defaults = {}
        _DEFAULT_INTERACTIONS[key] = defaults
    # Exactly the default, not close to it: the native module would ignore a
    # parameter that differs in the last digit.  The same bits, or both zero.
    return all((i, j, name) in defaults and same_number(defaults[(i, j, name)], float(value))
               for i, j, name, value in interactions)


def fluid_string(model) -> Optional[str]:
    """The CoolProp fluid string of a model key, or None when the string cannot carry the model."""
    backend, components, fractions, basis, interactions = model
    if interactions and not _interactions_are_default(backend, components, interactions):
        return None
    expected = "mass" if backend.upper().startswith("INCOMP") else "mole"
    if fractions and basis != expected:
        return None
    if fractions:
        names = "&".join("{0}[{1!r}]".format(c, float(x)) for c, x in zip(components, fractions))
    else:
        names = "&".join(components)
    return "{0}::{1}".format(backend, names) if backend else names


# The plots of the last few charts, by fluid string, the fluid's
# fingerprint (CoolProp's version, configuration and reference state: a
# plot made before set_reference_state keeps the old one), axes and T-p
# box. A PropertyPlot holds the fluid's phase envelope and critical point,
# which take as long to compute as a line of a mixture; the lines of one
# chart share them. The engine computes lines in worker processes when it
# runs in the background, so each process keeps its own. Each thread keeps
# its own as well: a PropertyPlot computes its lines with one CoolProp
# state, and the port releases the interpreter lock, so two threads (a
# background engine with several thread workers, or a script drawing
# while the background computes) would change that state under each other.
_LOCAL = threading.local()
_PLOTS_KEPT = 8


def _plot(name: str, fingerprint, diagram, tp_box):
    """The PropertyPlot of a chart for this thread, made once and kept for its lines."""
    plots = getattr(_LOCAL, "plots", None)
    if plots is None:
        plots = _LOCAL.plots = OrderedDict()
    key = (name, fingerprint, diagram.y, diagram.x, tuple(float(v) for v in tp_box))
    plot = plots.get(key)
    if plot is None:
        T_min_K, T_max_K, p_min_Pa, p_max_Pa = key[4]
        plot = _Plot.PropertyPlot(name, _KEYS[diagram.y], _KEYS[diagram.x], T_min_K, T_max_K, p_min_Pa, p_max_Pa)
        plots[key] = plot
        while len(plots) > _PLOTS_KEPT:
            plots.popitem(last=False)
    return plot


def compute_curve(fluid, diagram, key: str, value_SI: float, tp_box, points: int, solver: str, margin: float,
                  spacing: str) -> Optional[Curve]:
    """One line through ``CoolProp.Plot``, or None when the port cannot compute it.

    The arguments are those of :func:`coolplot.thermo.provider.compute_curve`.
    None means the Python numerics have to do it (an axis or a model the
    port does not take); an error of the port itself is raised as the
    ValueError CoolProp reports.
    """
    if not available():
        return None
    name = port_fluid_string(fluid, key)
    if name is None or key not in _KEYS or diagram.x not in _KEYS or diagram.y not in _KEYS:
        return None
    # The engine's axis ranges (the stepping's measure) are not passed: the
    # port computes them from the corners of the T-p box exactly as
    # coolplot.thermo.limits.property_range_SI does, and clamps the box to
    # the equation of state as resolve_tp_box does.
    try:
        plot = _plot(name, fluid.fingerprint, diagram, tp_box)
        settings = _Plot.CalcSettings()
        settings.points = int(points)
        settings.saturation_points = int(points)
        settings.solver = solver
        settings.critical_margin = float(margin)
        settings.saturation_spacing = spacing
        line = plot.calc_isolines(_KEYS[key], [float(value_SI)], settings)[0]
        return Curve(np.array(line.x, dtype=float), np.array(line.y, dtype=float), n_failed=line.n_failed,
                     n_fallback=line.n_fallback, n_inserted=line.n_inserted, method=line.method, reason=line.reason,
                     n_evaluated=line.n_evaluated, n_outside=line.n_outside)
    except (AttributeError, TypeError):
        return None   # a port of another vintage, without this part of the API: Python does it


def port_fluid_string(fluid, key: str) -> Optional[str]:
    """The fluid string the port gets for a line of constant ``key`` of a Fluid, or None.

    The lines of constant quality of a tabular backend come from the
    equation of state behind the tables.
    """
    if key == "Q":
        fluid = _base_backend_fluid(fluid)
    return fluid_string(fluid.model_key)
