# -*- coding: utf-8 -*-
"""Isolines through the two-phase region, the tracer and the mixture dome."""
import numpy as np
import pytest

CoolProp = pytest.importorskip("CoolProp")
from CoolProp.CoolProp import PropsSI  # noqa: E402

from coolplot.core.floats import is_zero, same_numbers  # noqa: E402
from coolplot.thermo import (DiagramType, Fluid, compute_isoline, compute_quality_line,  # noqa: E402
                             get_tp_limits, resolve_tp_box)

TS = DiagramType.parse("Ts")
PH = DiagramType.parse("ph")


@pytest.fixture(scope="module")
def r290():
    return Fluid("HEOS::R290")


@pytest.fixture(scope="module")
def blend():
    return Fluid("HEOS::R32[0.7]&R125[0.3]")


def test_isobar_runs_horizontally_through_the_dome(r290):
    box = resolve_tp_box(r290, get_tp_limits("ACHP"))
    p_Pa = 5e5
    curve = compute_isoline(r290, TS, "p", p_Pa, box, points=50)
    assert curve.n_inserted == 2 and curve.n_failed == 0
    T_sat_K = PropsSI("T", "P", p_Pa, "Q", 0, "R290")
    s_liq, s_vap = (PropsSI("S", "P", p_Pa, "Q", q, "R290") for q in (0, 1))
    i = int(np.argmin(np.abs(curve.x - s_liq)))
    j = int(np.argmin(np.abs(curve.x - s_vap)))
    # The bubble and dew states are on the line, exactly, with the tie line
    # between them at the saturation temperature
    assert curve.x[i] == pytest.approx(s_liq, rel=1e-9) and curve.x[j] == pytest.approx(s_vap, rel=1e-9)
    assert j > i + 1 and curve.y[i:j + 1] == pytest.approx(T_sat_K, rel=1e-9)
    # T rises monotonically along the isobar; s too
    assert np.all(np.diff(curve.y) >= -1e-9) and np.all(np.diff(curve.x) > 0.0)


def test_isotherm_in_ph_has_its_kinks_on_the_dome(r290):
    box = resolve_tp_box(r290, get_tp_limits("ACHP"))
    curve = compute_isoline(r290, PH, "T", 280.0, box, points=30)
    assert curve.n_inserted == 2
    h_liq, h_vap = (PropsSI("H", "T", 280.0, "Q", q, "R290") for q in (0, 1))
    for h in (h_liq, h_vap):
        assert np.min(np.abs(curve.x - h)) < 1e-6 * h


def test_isenthalp_meets_the_bubble_line_exactly(r290):
    box = resolve_tp_box(r290, get_tp_limits("ACHP"))
    h = 3e5
    curve = compute_isoline(r290, TS, "h", h, box, points=40)
    assert curve.n_inserted >= 1
    # Some point lies on the bubble line: its (T, s) is a saturated liquid state
    s_liq = np.array([PropsSI("S", "T", T, "Q", 0, "R290") for T in curve.y if 170.0 < T < 369.0])
    s_line = np.array([s for s, T in zip(curve.x, curve.y) if 170.0 < T < 369.0])
    assert np.min(np.abs(s_line - s_liq)) < 1e-6 * np.max(s_liq)


def test_tracer_agrees_with_flash_and_is_faster(blend):
    import time
    from coolplot.thermo.isolines import _LineSolver
    box = resolve_tp_box(blend, get_tp_limits("ACHP"))
    t0 = time.perf_counter()
    traced = compute_isoline(blend, TS, "h", 4e5, box, points=25, solver="tracer")
    t1 = time.perf_counter()
    flashed = compute_isoline(blend, TS, "h", 4e5, box, points=25, solver="flash")
    t2 = time.perf_counter()
    assert traced.method == "tracer" and flashed.method == "flash"
    assert traced.n_valid >= 20 and flashed.n_valid >= 20
    assert (t1 - t0) < (t2 - t1)
    # The two lines step the pressure differently, so compare the two ways
    # of computing a point at the same pressures: inside and outside the dome
    tracer = _LineSolver(blend, "h", 4e5, "p", TS, None, "tracer")
    flash = _LineSolver(blend, "h", 4e5, "p", TS, None, "flash")
    compared = 0
    for p_Pa in np.geomspace(1e5, 3e6, 7):
        a, b = tracer.sample(p_Pa), flash.sample(p_Pa)
        assert a is not None and a.extra[-1] == "tracer"
        if b is None:
            continue   # CoolProp's H-p flash of a mixture refuses some two-phase states (CoolProp master)
        compared += 1
        assert (a.x, a.y) == pytest.approx((b.x, b.y), rel=1e-8)
    assert compared >= 5


def test_auto_solver_traces_mixtures_only(r290, blend):
    box = resolve_tp_box(r290, get_tp_limits("ACHP"))
    assert compute_isoline(r290, TS, "p", 5e5, box, points=10).method == "flash"
    box = resolve_tp_box(blend, get_tp_limits("ACHP"))
    assert compute_isoline(blend, TS, "p", 5e5, box, points=10).method == "tracer"
    with pytest.raises(ValueError):
        compute_isoline(blend, TS, "p", 5e5, box, points=10, solver="newton")


def test_mixture_dome_from_the_phase_envelope(blend):
    bubble = compute_quality_line(blend, PH, 0.0)
    dew = compute_quality_line(blend, PH, 1.0)
    assert bubble.method == dew.method == "envelope"
    assert bubble.n_failed == 0 and dew.n_failed == 0
    # The dome closes: the bubble line starts where the dew line ends
    assert same_numbers((bubble.x[0], bubble.y[0]), (dew.x[-1], dew.y[-1]))
    # Every point is an envelope state: in a T-rho chart the bubble line
    # runs through the envelope's temperatures and bulk densities (CoolProp
    # keeps the bulk phase in the "vap" fields on both branches)
    state = CoolProp.AbstractState("HEOS", "R32&R125")
    state.set_mole_fractions([0.7, 0.3])
    state.build_phase_envelope("veryfine")
    data = state.get_phase_envelope_data()
    on_bubble = np.array(data.Q) < 0.5   # Q is 0 on the bubble branch, 1 on the dew branch
    trho = compute_quality_line(blend, DiagramType.parse("Trho"), 0.0)
    assert trho.y[1:] == pytest.approx(np.array(data.T)[on_bubble], rel=1e-12)
    assert trho.x[1:] == pytest.approx(np.array(data.rhomolar_vap)[on_bubble] * state.molar_mass(), rel=1e-12)
    assert bubble.y[1:] == pytest.approx(np.array(data.p)[on_bubble], rel=1e-12)
    # The bulk on the bubble line is liquid: at the same temperature the
    # bubble state agrees with a QT flash (away from the critical point)
    i = len(bubble.x) * 3 // 4
    T_K = trho.y[i]
    blend.update("T", T_K, "Q", 0.0)
    assert (blend.get("h"), blend.get("p")) == pytest.approx((bubble.x[i], bubble.y[i]), rel=1e-4)


def test_tabular_backend_draws_the_dome_with_its_equation_of_state():
    try:
        tabular = Fluid("BICUBIC&HEOS::R290")
    except Exception:
        pytest.skip("tabular backends are not available")
    reference = compute_quality_line(Fluid("HEOS::R290"), PH, 1.0, points=40)
    curve = compute_quality_line(tabular, PH, 1.0, points=40)
    assert curve.x == pytest.approx(reference.x, rel=1e-9, nan_ok=True)


def test_gaps_count_only_inside_the_line():
    from coolplot.thermo import Curve
    nan = float("nan")
    assert Curve([nan, 1, 2, nan, 4, nan, nan], [nan, 1, 2, nan, 4, nan, nan], n_failed=4).n_gaps == 1
    assert Curve([1, 2, nan], [1, 2, nan]).n_gaps == 0


def test_blend_lines_meet_the_dome_near_the_critical_point(blend):
    # The saturation flash of the blend fails above about 340 K, so these
    # crossings can only come from the phase envelope
    box = resolve_tp_box(blend, get_tp_limits("ACHP"))
    isochore = compute_isoline(blend, PH, "rho", 300.0, box, points=40)
    assert isochore.n_inserted == 1
    isotherm = compute_isoline(blend, PH, "T", 340.0, box, points=40)
    assert isotherm.n_inserted == 2
    # The two inserted states of the isotherm sit at 340 K on the envelope.
    # The reference is a cubic fitted to the envelope points around 340 K,
    # which follows the curved dome: a straight line between two points is
    # off by 2e-4 here. On some platforms the bubble flash still converges
    # at 340 K and gives the exact state; both pass.
    envelope = blend.phase_envelope()
    T_env, p_env = envelope.values("T"), envelope.values("p")
    below_top = p_env < envelope.top("p")   # past its top the envelope runs back to 340 K at about 10 MPa
    for quality in (0.0, 1.0):
        branch = ((envelope.Q > 0.5) == (quality > 0.5)) & below_top   # Q is 0 or 1: pick the branch by side
        # Sorted by temperature, each point once: CoolProp's envelope repeats
        # some, with differences in the last digits only
        order = np.argsort(T_env[branch])
        T_K, p_Pa = T_env[branch][order], p_env[branch][order]
        new = np.concatenate(([True], np.diff(T_K) > 1e-6))
        T_K, p_Pa = T_K[new], p_Pa[new]
        near = np.argsort(np.abs(T_K - 340.0))[:4]
        p_sat = np.polyval(np.polyfit(T_K[near] - 340.0, p_Pa[near], 3), 0.0)
        assert np.min(np.abs(isotherm.y - p_sat)) < 1e-5 * p_sat
    assert envelope is not None and len(envelope) > 100
    assert np.all(np.isfinite(envelope.values("h")))


def test_envelope_crossings_follow_the_curved_dome(blend):
    """Interpolated on the envelope, a crossing agrees with the exact flash where the flash converges.

    At 339 K, 5 K below the critical point of R32/R125, the bubble flash
    still works; a straight line between two envelope points would be off
    by 7e-4 there.
    """
    from coolplot.thermo.isolines import _envelope_crossings
    from coolplot.thermo.stepping import Metric
    envelope = blend.phase_envelope()
    metric = Metric((0.0, 1.0), (0.0, 1.0))
    crossings = _envelope_crossings(envelope, PH, "T", 339.0, "h", metric)
    bubble = [sample for _, quality, sample in crossings if quality < 0.5]
    assert len(bubble) == 1
    state = CoolProp.AbstractState("HEOS", "R32&R125")
    state.set_mole_fractions([0.7, 0.3])
    state.update(CoolProp.QT_INPUTS, 0.0, 339.0)
    assert bubble[0].y == pytest.approx(state.p(), rel=1e-5)
    # The enthalpy bends more steeply near the critical point: about 4e-4 here, 1.4e-3 on a straight line
    assert bubble[0].x == pytest.approx(state.hmass(), rel=1e-3)


def test_pure_fluids_have_no_envelope(r290):
    assert r290.phase_envelope() is None


def test_a_straight_line_across_the_chart_gets_about_half_the_resolution():
    # The documented meaning of Settings.calc.points: a straight line that
    # crosses the whole chart gets about points / 2 points
    from coolplot.thermo.stepping import Metric, Sample, trace
    metric = Metric((0.0, 1.0), (0.0, 1.0))
    for points in (100, 250, 500):
        line = trace(lambda u, careful: Sample(u, 0.5), metric, points)
        n = len([s for s in line.samples if s is not None])
        assert abs(n - points / 2) <= 0.1 * points / 2


def test_a_line_that_jumps_between_two_roots_reaches_its_end():
    """A solver that returns one of two roots depending on the last bits of
    its input (CoolProp 8.1 does this on some lines of constant quality of
    R436A between 97 and 155 K) makes the line jump back and forth. The step
    shrinks by a factor of four at every such turn, below MIN_STEP, until the
    parameter stops moving and the whole evaluation budget goes into one
    point. The step is now floored at MIN_STEP, as in CoolProp's port
    (https://github.com/CoolProp/CoolProp/issues/3586)."""
    import struct
    from coolplot.thermo.stepping import MIN_STEP, Metric, Sample, trace

    def evaluate(u, careful):
        # One root or the other by the parity of the bits of u: a different
        # choice for neighbouring floats, as CoolProp makes it
        parity = bin(struct.unpack("<Q", struct.pack("<d", u))[0]).count("1") & 1
        jumps = 0.3 < u < 0.5     # a band of two roots in an otherwise straight line
        return Sample(u, 0.5 + 0.002 * parity * jumps)

    found = trace(evaluate, Metric((0.0, 1.0), (0.0, 1.0)), 100)
    assert found.stopped == "the end of the range"
    # The band is crossed in steps of MIN_STEP; a rejected step halves once below it
    u = np.array([s.x for s in found.samples if s is not None])
    assert np.min(np.diff(u)) >= 0.5 * MIN_STEP * (1.0 - 1e-9)


def test_a_line_of_many_points_keeps_steps_finer_than_min_step():
    """The floor of the step follows the nominal step of a line of more
    than 1/MIN_STEP points: a fixed floor of MIN_STEP would give such a
    line about 1/MIN_STEP points, whatever it asked for."""
    from coolplot.thermo.stepping import MIN_STEP, Metric, Sample, trace
    many = 50000
    found = trace(lambda u, careful: Sample(u, u), Metric((0.0, 1.0), (0.0, 1.0)), many)
    u = np.array([s.x for s in found.samples if s is not None])
    assert len(u) > many / 2
    assert np.max(np.diff(u)[1:-1]) < 0.5 * MIN_STEP   # the first step and the clamped last one aside
    assert u[-1] == 1.0


class _TwoPhaseState:
    """A stand-in for a two-phase state of a binary mixture z = (0.6, 0.4)."""

    def __init__(self, x, y, Q=0.5):
        self.x, self.y, self.quality = x, y, Q

    def Q(self):
        return self.quality

    def mole_fractions_liquid(self):
        return list(self.x)

    def mole_fractions_vapor(self):
        return list(self.y)

    def get_mole_fractions(self):
        return [0.6, 0.4]

    def saturated_liquid_keyed_output(self, key):
        return 10000.0

    def saturated_vapor_keyed_output(self, key):
        return 100.0


def test_wrong_mixture_roots_are_refused():
    """A two-phase state counts only if its phases add up to the mixture:
    (1 - Q) x + Q y = z. CoolProp 8.0 and, at some temperatures, 8.1 return
    states that miss that by 1e-2 for R436A."""
    from coolplot.thermo.isolines import _is_saturation_state
    assert _is_saturation_state(_TwoPhaseState((0.5, 0.5), (0.7, 0.3)))
    assert _is_saturation_state(_TwoPhaseState((0.5, 0.5), (0.7 + 1e-7, 0.3 - 1e-7)))
    assert not _is_saturation_state(_TwoPhaseState((0.5, 0.5), (0.7 + 2e-5, 0.3 - 2e-5)))   # misses by 1e-5
    assert not _is_saturation_state(_TwoPhaseState((0.5, 0.5), (0.72, 0.28)))
    assert not _is_saturation_state(_TwoPhaseState((0.5, 0.5), (0.7, 0.3), Q=0.6))
    assert not _is_saturation_state(_TwoPhaseState((0.5, float("nan")), (0.7, 0.3)))
    assert not _is_saturation_state(_TwoPhaseState((0.5, 0.5), (0.7, 0.3), Q=float("nan")))
    collapsed = _TwoPhaseState((0.6, 0.4), (0.6, 0.4))
    collapsed.saturated_vapor_keyed_output = lambda key: 10000.0
    assert not _is_saturation_state(collapsed)     # the trivial solution is still refused


def test_a_wide_glide_blend_gets_whole_lines_of_constant_quality():
    """R436A (propane/isobutane, about 7 K of glide): on CoolProp 8.1 the
    lines of intermediate quality ran out of their evaluation budget below
    155 K, where the flash alternates between the right root and a wrong one
    3 % lower in pressure. The wrong roots are now left out, so the pressure
    rises along the line up to its last point, the top of the phase envelope
    (the cricondentherm, a little lower in pressure than the state before)."""
    fluid = Fluid("HEOS::R436A.mix")
    envelope = fluid.phase_envelope()
    for quality in (0.2, 0.4, 0.6, 0.8):
        curve = compute_quality_line(fluid, PH, quality)
        assert curve.reason == ""
        p = curve.y[np.isfinite(curve.y)]
        assert len(p) >= 50
        assert np.all(np.diff(p[:-1]) > 0.0)
        assert curve.y[-1] == envelope.top("p") and curve.x[-1] == envelope.top("h")
        # No point repeats (a walk stuck in place would)
        assert len(np.unique(curve.x[np.isfinite(curve.x)])) == len(p)


def test_a_line_where_no_state_can_be_computed_says_so(r290):
    """A failed look while scanning outside counts as outside, so the reason
    has to come from the evaluations that worked: here none did."""
    box = resolve_tp_box(r290, get_tp_limits("ACHP"))
    curve = compute_isoline(r290, PH, "T", -50.0, box, points=20)
    assert np.count_nonzero(np.isfinite(curve.x)) == 0
    assert curve.reason.startswith("none of the")


def test_states_computed_outside_the_axes_are_reported_as_such():
    """A failed evaluation followed by states that lie outside the axes: the
    reason says where the states are, not that none could be computed."""
    from types import SimpleNamespace
    from coolplot.thermo.isolines import _Line
    from coolplot.thermo.stepping import Metric, Sample, trace

    def evaluate(u, careful):
        if is_zero(u):
            return None                          # the first, careful look fails
        return Sample(u, 2.0, inside=False)      # the rest lie above the chart

    metric = Metric((0.0, 1.0), (0.0, 1.0))
    found = trace(evaluate, metric, 20)
    assert found.n_failed >= 1 and found.n_outside_ok >= 1
    assert not [s for s in found.samples if s is not None]

    solver = SimpleNamespace(n_fallback=0, method="flash")
    line = _Line(None, PH, "T", 300.0, None, metric, 20, solver)
    line._count(found)
    assert "lie in the area the axes show" in line.curve().reason


def test_a_quality_residual_that_is_not_a_number_stops_the_solver():
    from coolplot.thermo.tracer import IsoLineTracer
    tracer = object.__new__(IsoLineTracer)        # only the regula falsi is exercised
    tracer._quality_residual = lambda quality, bracket: float("nan")
    with pytest.raises(ValueError, match="not a number"):
        tracer._bracketed_quality({}, -1.0, 1.0, 2.0)


def test_a_saturation_density_that_is_not_a_number_leaves_the_root_undecided():
    """A NaN vapour density made the inside-the-dome test false, so a root
    inside the dome was taken as outside it."""
    from coolplot.thermo.tracer import IsoLineTracer

    class NanVapour:
        quality = 0.0
        def update(self, pair, quality, T):
            self.quality = quality
        def rhomolar(self):
            return 10000.0 if is_zero(self.quality) else float("nan")
        def p(self):
            return 1e6

    tracer = object.__new__(IsoLineTracer)        # only the dome check is exercised
    tracer._dome_T_limit = None
    tracer._sat = NanVapour()
    tracer._is_plausible_saturation = lambda T, p: True
    tracer._far_from_the_dome = lambda T, rhomolar: False
    with pytest.raises(ValueError, match="not a number"):
        tracer._check_outside_the_dome(300.0, 5000.0)


def test_a_crossing_that_does_not_converge_is_no_crossing(r290, monkeypatch):
    """Saturation states that come back NaN inside the bracket never converge;
    the solver used to return its last iterate (at a NaN sweep value) as the crossing."""
    import coolplot.thermo.isolines as isolines
    ends = {300.0: (-1.0, 0.0, 0.0, 300.0, 1e6, 1.0), 310.0: (1.0, 0.0, 0.0, 310.0, 1e6, 1.0)}
    nan_state = (float("nan"),) * 6
    monkeypatch.setattr(isolines, "_saturation_state",
                        lambda fluid, key, value, quality, diagram, iso_key: ends.get(value, nan_state))
    assert isolines._solve_crossing(r290, PH, "h", 0.0, "T", 300.0, 310.0, 0.0, None) is None


def test_dome_ends_with_the_same_sweep_value_are_ordered_by_quality():
    from coolplot.thermo.isolines import _dome_end_comes_first, _same_sweep_value
    assert _same_sweep_value(300.0, 300.0 * (1.0 + 1e-15))
    assert not _same_sweep_value(300.0, 300.001)
    w_noisy = 300.0 * (1.0 + 1e-15)                                 # the liquid end, a few bits above the vapour end
    assert _dome_end_comes_first(w_noisy, 0.0, 300.0, 1.0, True)        # sweep in T: liquid first
    assert not _dome_end_comes_first(w_noisy, 0.0, 300.0, 1.0, False)   # sweep in p: vapour first
    assert _dome_end_comes_first(300.0, 1.0, 300.001, 0.0, True)        # distinct sweep values decide


def test_sign_tests_and_cache_keys_without_float_equality():
    from coolplot.core.floats import is_zero, same_bits, sign_of
    assert [sign_of(v) for v in (-2.0, 0.0, -0.0, 3.0)] == [-1, 0, 0, 1]
    assert sign_of(np.float64(-1e-300)) == -1          # numpy scalars from the envelope arrays
    assert same_bits(300.0, 300.0) and same_bits(np.float64(300.0), 300.0)
    assert not same_bits(300.0, np.nextafter(300.0, 400.0))
    assert not same_bits(0.0, -0.0)
    assert same_bits(float("nan"), float("nan"))      # the same failed input is the same cache entry
    assert is_zero(0.0) and is_zero(-0.0) and is_zero(np.float64(0.0))
    assert not is_zero(5e-324) and not is_zero(float("nan")) and not is_zero(float("inf"))
    from coolplot.core.floats import is_zero_array, same_number, same_numbers
    assert same_number(0.0, -0.0) and same_number(0.5, 0.5) and not same_number(0.5, np.nextafter(0.5, 1.0))
    assert not same_number(float("nan"), float("nan"))       # as with ==: NaN is no number
    assert same_numbers((1.0, 2.0), [1.0, 2.0]) and not same_numbers((1.0, 2.0), (1.0,))
    assert is_zero_array(np.array([0.0, -0.0, 5e-324, np.nan])).tolist() == [True, True, False, False]


def test_a_state_whose_saturated_outputs_fail_is_not_two_phases():
    from coolplot.thermo.tracer import _phases_are_distinct

    class Failing:
        def saturated_liquid_keyed_output(self, key):
            raise ValueError("no saturated states")
        saturated_vapor_keyed_output = saturated_liquid_keyed_output
    assert not _phases_are_distinct(Failing())


def test_a_limit_that_is_not_a_number_is_refused(r290):
    from coolplot.core.limits import Relative, TpLimits
    with pytest.raises(ValueError, match="not a number"):
        resolve_tp_box(r290, TpLimits(float("nan"), 400.0, 1e5, 1e7))
    with pytest.raises(ValueError, match="not a number"):
        resolve_tp_box(r290, TpLimits(Relative(float("nan")), 400.0, 1e5, 1e7))


def test_a_quality_line_without_states_says_why(r290, monkeypatch):
    import coolplot.thermo.isolines as isolines

    def no_states(fluid, diagram, quality, T_K):
        nan = np.full_like(T_K, np.nan)
        return nan, nan.copy(), len(T_K)
    monkeypatch.setattr(isolines, "_saturation_states", no_states)
    curve = compute_quality_line(r290, PH, 0.5, points=10)
    assert curve.reason == "none of the 10 states of the line could be computed"
