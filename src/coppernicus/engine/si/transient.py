"""Native fixed-step transient engine for signal-integrity circuits (spec D1; A1 ``transient.py``).

Method
------
Modified nodal analysis (Ho, Ruehli & Brennan, "The modified nodal approach to network analysis",
IEEE Trans. Circuits Syst. CAS-22(6), 1975). The unknowns ``x`` are the voltages of the non-ground
nodes, then the branch currents the elements ask for (here: voltage sources, inductors and
capacitors, one each). Reactive elements are replaced by the companion models of the integration
rule (Dommel, "Digital computer solution of electromagnetic transients in single- and multiphase
networks", IEEE Trans. PAS-88(4), 1969), so every step solves one linear system

    A_k · x(t + dt) = H_k · x(t) + B · s(t + dt) + r(t + dt)

``k`` is the step kind (trapezoidal at the step h; backward Euler or trapezoidal at h/m around a
jump; either method over the pieces of a sub-step split at a jump, see the policy below); ``A_k``
and ``H_k`` are constant sparse matrices stamped once per kind; ``B · s`` are the known time
functions (source waveforms, sampled at the solve times); ``r`` is what history-based elements add
per step (empty for lumped R, L, C). Each ``A_k`` is LU-factorized once (SciPy SuperLU, partial
pivoting: MNA matrices are indefinite) and reused for every step of that kind; the pieces of a
split sub-step are factorized when their solve comes (costs below).

Companion branch equations, v = v(a) − v(b), i the branch current a → b:

* capacitor C, trapezoidal: i(t+h) − (2C/h) v(t+h) = −(2C/h) v(t) − i(t);
  backward Euler at dt: i(t+dt) − (C/dt) v(t+dt) = −(C/dt) v(t);
* inductor L, trapezoidal: v(t+h) − (2L/h) i(t+h) = −v(t) − (2L/h) i(t);
  backward Euler at dt: v(t+dt) − (L/dt) i(t+dt) = −(L/dt) i(t).

The trapezoidal rule is second order and A-stable; on a linear circuit it equals the implicit
midpoint rule, which conserves the stored energy of a lossless LC network exactly and never
increases that of a passive one (quadratic invariants: Hairer, Lubich & Wanner, *Geometric
Numerical Integration*, 2nd ed., ch. IV). It is not L-stable: a mode of time constant τ with
h/τ > 2 is multiplied by (2 − h/τ)/(2 + h/τ) < 0 each step, so a discontinuity leaves a residual
that alternates in sign ("trapezoidal ringing").

Backward-Euler policy (a declared numerical choice; coordinator ruling 2026-12-02)
-------------------------------------------------------------------------------
BE damps at value discontinuities only, as SPICE resets its integration order at breakpoints and
EMTP's critical damping adjustment takes BE half steps after switchings (Marti & Lin, IEEE Trans.
Power Systems 4(2), 1989):

* A jump is a time where a source's VALUE is discontinuous: an ideal step or pulse edge (zero
  rise or fall time), a PWL with two points at one time (each waveform lists its own, from the
  same float expressions its values use; devices may add theirs).
* Where a jump t_j is taken: on the sub-grid T(i) = k·h + j·h/16. Within 1e-9·h (+ 4 ulp of t_j) of
  a sub-grid time T(i), on either side, it is taken AT T(i): the solve at T(i) samples the source's
  value before the jump (left limit) whatever the float rounding. This includes t = 0: a jump that
  rounds to just below 0 is taken at t = 0 (the operating point uses the value before it).
  Otherwise it lies inside the sub-step (T(i), T(i+1)]:

  - when T(i+1) is not a grid time, that sub-step samples the source's mean over it in place of
    its end value (exact when the source is linear on each side of the jump; a slope corner in the
    same sub-step costs O(dt·Δslope) in the mean, so O(dt²·Δslope) in the sub-step's integral and
    the state), so the jump acts for the right part of the sub-step, not h/16 early;
  - when T(i+1) is a grid time, whose solve is a recorded sample, the sub-step is SPLIT at the
    jump: trapezoidal from T(i) to t_j (BE if an earlier jump's sub-steps cover it), BE from t_j
    to T(i+1) with the source's value there. Each piece is a matrix of its own length (two per
    such jump; costs below); every recorded sample is thus an ordinary solve with the source's
    actual value, never a mean. About one off-grid jump in 16 falls there.

  Jumps a device lists itself (``jumps_s``) are placed the same way (BE sub-steps, split) but not
  sampled by the engine: the device samples its own values. A table's k(t) is not one of these:
  it is an excitation, sampled by the engine like a source (fix round 1 of task 0.1c).
* From the sub-step that holds the jump, :data:`BE_SUBSTEPS` = 16 backward-Euler sub-steps of h/16
  follow; the grid intervals they touch are sub-stepped, their other sub-steps by the trapezoidal
  rule at h/16. A jump on the grid gives exactly one interval of 16 BE sub-steps; one between grid
  points gives two intervals (trapezoidal h/16 before the jump's sub-step and after the 16th BE
  one). The damping after the jump lasts 15 to 16 BE sub-steps (the sub-step holding an off-grid
  jump counts as the first, though the jump acts for only part of it), and then either the full
  step h resumes (the 16th BE sub-step ends on a grid time: jumps on the grid, or inside the first
  sub-step of an interval) or trapezoidal sub-steps of h/16 continue to the next grid time. The
  run stays second order wherever the jump falls (RC 50 Ω / 10 pF, step 31·h + f·h for 24
  offsets f in [0, 1) at h = RC/100 … /800, the h/16 multiples and the last sub-step included:
  capacitor-node errors 0.94–1.00× the on-grid run's, successive orders 1.92–2.06, the source
  node exact; a decimal-time periodic ideal pulse: orders 2.00).
  Placing a jump adds no undershoot or overshoot: behind two reactive elements (far node of a
  2-section RC ladder, τ = h/2 … 10h per section; critically damped R-L-C, ω·h = 0.1 and 0.8), a
  jump in the last sub-step, rising or falling, leaves every recorded sample within the two
  levels (tests). Where the scheme itself overshoots (the trapezoidal residual below), the size
  depends on where the jump falls, a jump on the grid included (measured spread below).
* Slope changes (ramp corners, every PWL point, finite-rise edges) are NOT damped: the trapezoidal
  rule integrates through them (coordinator ruling 2026-12-02), at the grid times (no step is moved
  onto a corner, which would need another factorized matrix). A corner between grid points makes
  that step's local error O(h²) instead of O(h³); with a fixed number of corners the run stays
  second order with a constant that depends on where each corner falls in its step (RC 50 Ω /
  10 pF, ramp with both corners off the grid: max error 2.2e-4 V at h = RC/100, 9× the on-grid
  corners' 2.5e-5 V; successive orders 1.50, 2.45, 2.43, overall 2.13), and a dense table (an
  IBIS waveform) costs no extra solves. Limitation: in a stiff path (h/τ > 2) the jump in slope leaves an
  undamped alternation of the size of the change in the stiff branch's current, decaying by
  |(2 − h/τ)/(2 + h/τ)| per step: a 1 V ramp over 100 ps through 1 mΩ into 10 pF at h = 1 ps
  (C·Δ(dv/dt) = 0.1 A) shows ±0.09 A after its end corner, decaying ×0.96 per step.
* t = 0 gets BE only when a source jumps there. Otherwise the run starts trapezoidal from the
  initial operating point, which is a consistent state: it gives every capacitor's current and
  every inductor's voltage, the history the trapezoidal rule needs. Limitation: initial conditions (``v0_v``,
  ``i0_a``) can put energy in a mode that is not at rest; such a start gets no BE damping (BE
  would dissipate a lossless network's energy), so a mode with h/τ > 2 excited by them alternates
  in sign as it decays (1 V on 10 pF through 1 mΩ at h = 1 ps: factor −0.961 per step). The
  result warns whenever initial conditions are given.
* Why 16 sub-steps of h/16 (scalar checks of these recurrences): the local BE error over the interval
  is h²/(2·16)·|v''|, a sixteenth of one BE step of h, so a fixed number of jumps keeps the
  run second order; a stiff mode with h/τ = 100 is damped by (1 + 100/16)^-16 = 1.7e-14 before
  trapezoidal resumes (one BE step of h: 1e-2; two of h/2: 3.8e-4). Limitation: for
  2 < h/τ < ~30 the residual left after the sub-steps still alternates while it decays by
  |(2 − h/τ)/(2 + h/τ)| per step, so a monotone step response over- or undershoots once the full
  step h resumes. Measured maxima (not a bound for other circuits), ideal 0 → 1 V steps at
  (50 + f)·h, f over [0, 1) in steps of 1/64 plus 1/16 − 1e-6, 15.5/16, 15/16 + 2e-9 and
  1 − 2e-9, h = 1 ps (falling steps are the mirror image of these linear responses):

  - critically damped series R-L-C, ω·h = 0.5 … 32: 2.70 % of the jump with the step on the grid
    (at ω·h = 3.9), 3.13 % at the worst offset (ω·h = 4.0, f = 1/16 − 1e-6);
  - series R-L-C with ζ = 1.5, ω_n·h = 0.5 … 32: 1.49 % on the grid (ω_n·h = 7.5), 1.78 % worst;
  - RC ladders of 2, 3, 4 and 6 equal sections, τ = RC per section from h/32 (2, 3 sections) or
    h/256 (4, 6) to 10h: 1.49–1.59 % on the grid, 1.78–1.87 % worst, each where its slowest mode
    has h/τ ≈ 3–4 (2 sections: τ = h/8).

  The size depends on where the jump falls, through how the BE sub-steps end: at ω·h = 4 the
  critically damped R-L-C gives 2.69 % on the grid, 3.13 % at f = 1/16 − 1e-6 (16th BE sub-step
  on the grid, the jump acting for a sliver of the first), 0.14 % at f = 1/16 (trapezoidal h/16
  sub-steps follow the BE ones), 0.38 % at f = 0.35, 2.46 % at f = 15.5/16; 0.14–3.13 % over the
  scan. Not reported per run; a smaller h removes it (task 2.2 checks h ≤ τ_min/2).
* Costs: up to two more constant matrices (BE at h/16; trapezoidal at h/16 when a jump falls off
  the grid), each factorized once, before the step loop, when the run needs it; 16 solves per
  sub-stepped interval. A jump that splits a sub-step adds one solve and two matrices (the piece
  lengths), factorized when their solves come and kept in a cache of :data:`PIECE_CACHE`
  matrices (least recently used dropped), so memory stays bounded however many jumps split. A
  piece reuses a cached matrix only for a bit-identical length: at most two factorizations per
  split, fewer when edges repeat an offset (an ideal pulse with all 80 edges at one offset: 17 and
  18 piece factorizations at h = 1 and 0.7 ps; incommensurate edges: two per split).
  ``be_substeps=0`` disables BE (pure trapezoidal, for verification: a jump between grid times
  then acts from the next grid time).
* Jumps are static: a device lists its own (``jumps_s``) before the run and cannot see the
  others. A jump that ARRIVES through a delayed element (an ideal step reaching a stiff load
  through a line, at t_j + n·delay) is therefore integrated by the trapezoidal rule, undamped.
  Task 0.1b's decision: lines do not propagate jump times (``tline.py`` declares it, with a
  measured example of the ringing into a capacitor); task 0.1c keeps such arrivals undamped
  (coordinator ruling; measured into a clamp and a capacitor under "Nonlinear devices"), task 2.2
  enforces h ≤ τ_min/2.

Initial state
-------------
The DC operating point at t = 0: capacitors open, inductors short, every source at its t = 0
value (a waveform is left-continuous at a jump: the value before a jump at t = 0). An element's
initial condition, when given, is used as is (UIC-like): a capacitor with ``v0_v`` is a voltage
source v0_v, an inductor with ``i0_a`` a current source i0_a. The same solve gives the capacitor
currents and inductor voltages at t = 0 (consistent trapezoidal history). Before factorizing,
two checks name the elements at fault: a loop of branches that fix a voltage at DC (voltage
sources, inductors without ``i0_a``, capacitors with ``v0_v``) and a node held only by
current-defining branches (current sources, capacitors without ``v0_v``, inductors with
``i0_a``). A node with no DC path to ground is rejected earlier, by the IR (``circuit.py``);
An AC-coupling (series) capacitor is refused by the IR builder in 0.6 (Q12: a floating node at DC).

Time grid
---------
Outputs at t_k = k·h (computed as k·h, never accumulated), k = 0 … N with
N = ceil(stop_s/h − 1e-9); a stop that is not a multiple of h is rounded up, with a warning.
Sub-steps fall between grid points (t_k + j·h/16, computed as (k + j/16)·h), and a split
sub-step adds a solve at the jump time itself (any time between those); neither is recorded.

Element interface (how later element types plug in without touching the step loop)
---------------------------------------------------------------------------------
IR element types (``circuit.py``) carry no stamping. Each is mapped, through :func:`register_device`,
to a :class:`Device`: ONE object per element type holding every instance of that type in arrays,
so per-step work is vectorised per type and never one Python call per element. A device:

* ``n_branches``: the extra unknowns it needs (allocated contiguously; ``bind`` gets the first);
* ``bind(node_index, first_branch)``: receives the unknown indices (ground → −1, which the
  :class:`Triplets` builder drops; a device that indexes ``b`` or ``x`` itself masks −1);
* ``prepare(step_s)`` (added by task 0.1b): called once per run, after ``bind`` and before the
  operating point, with the fixed step h, which no other hook gives (``kind.dt_s`` is h or a
  sub-step or piece length); a device that cannot run at h raises ``ValueError`` naming its
  element (a Branin line with delay < h), and may size its buffers;
* ``stamp(kind, a, hist)``: the constant parts for a step kind (``kind.method`` "trap" | "be",
  ``kind.dt_s``): ``a`` the left matrix, ``hist`` the history matrix applied to the previous
  solution. Called once per kind the run uses: ("trap", h), ("be", h/16), ("trap", h/16) and the
  pieces of split sub-steps (either method, any ``dt_s`` below h/16), so a device keys on the
  method AND ``dt_s``; e.g. a Branin line (0.1b) stamps its characteristic equations
  v − Z0·i (two branch currents per line), a modal MTL (0.2) one such equation per mode and end
  (dense n × n blocks T_V⁻¹ and −diag(Z)·T_I⁻¹, two branch currents per conductor), the same for
  every kind;
* ``stamp_dc(a, b)``: the operating-point equations (a lossless line is a short at DC; a nonlinear
  table stamps nothing: it enters every solve, the operating point included, through ``linearize``);
* ``excitations()``: known time functions (rows, coefficients, waveform) that the engine samples
  at every solve time, the operating point included, with its jump policy above (snapping, the
  value before a snapped jump, a sub-step's mean, the split); with rows they enter the right-hand
  side (sources); without rows they are values the device itself reads (a table's k(t), task
  0.1c): a device with ``reads_excitations = True`` gets its excitations' samples, in order, from
  ``sampled(values)`` before each solve; ``jumps_s(stop_s, start_s)``: extra times in
  [start_s, stop_s) where a value the device computes itself jumps (none so far: a table's k(t) is
  an excitation); the engine asks from −1e-9·h, so a jump that rounds below 0 is taken at 0;
* ``rhs(b, t_s, kind)`` and ``commit(x, t_s, on_grid)`` for history that is not a linear map of the
  previous solution (``has_step_hooks = True``): ``rhs`` adds the step's history terms for the solve
  at ``t_s``, which is a grid time, a sub-step time (k + j/16)·h or, in a split sub-step, a jump
  time (any time between grid points; ``kind.dt_s`` is then the time since the previous solve);
  ``commit`` follows every solve, the operating point included (t = 0, ``on_grid`` True), every
  solve between grid points with ``on_grid`` False.
  A delayed-history element (Branin MoC line, modal MTL) therefore records samples with their
  times in ``commit`` and evaluates its history at the arbitrary time ``t_s − delay`` in ``rhs`` by
  interpolation (its delay must be >= h so that time is never later than the last committed
  sample); ``rhs`` must not change state, ``commit`` alone does (the Newton loop below calls ``rhs``
  once and the solver repeatedly before one ``commit``);
* ``dc_paths()``: its DC branches for the operating-point checks; ``recorded_currents()`` /
  ``imposed_currents()``: currents to report as source currents; ``initial_conditions()``: the
  initial conditions it uses as given (for the assumptions and the warning above);
  ``assumptions()`` / ``warnings()`` (added by task 0.1c): anything else it assumed, or found in
  the run (a table used outside its points), returned with the result;
* nonlinear devices (``nonlinear = True``, task 0.1c; none of these hooks may change state):
  ``jacobian_pattern()`` the fixed (rows, cols) of its Jacobian entries (−1 = ground, dropped);
  ``linearize(x, t_s, kind, jac)`` at the iterate ``x``: writes its partial derivatives into ``jac``
  (aligned with the pattern) and returns (rows, i_eq), the Norton currents leaving those KCL rows
  (i − J·x of its currents), which the engine subtracts from the right-hand side; ``kind`` is None
  at the operating point (t = 0); ``mismatch(x, x_lin, t_s, kind)``: per element, |i(x) − i_lin(x)|
  (i_lin its linearization at ``x_lin``) and the scale max(|i|, |i_lin|) for the residual test;
  ``control_change(dx)``: per element, the change of its controlling voltage under the update
  ``dx``, for the step limiting; ``currents(x, t_s, kind)``: (rows, currents) leaving those KCL rows
  at ``x``, for the residual of a trial step.

Nonlinear devices (task 0.1c)
-----------------------------
A nonlinear device (here the IR's :class:`~coppernicus.engine.si.circuit.TableConductance`, an
I(V) table scaled by k(t)) adds currents N(x) that are not linear in the unknowns, so each solve
becomes ``A_k·x + N(x) = b``, with ``b`` = H_k·x(t) + B·s(t + dt) + r(t + dt) built ONCE per solve:
the ``rhs`` hooks run once before the first iteration and ``commit`` once after the accepted one,
so iterations never touch history (a line's wave, a table's seen range). It is solved by
Newton–Raphson in companion form, each nonlinear element replaced at the iterate by its tangent
conductance g and the Norton current i − g·V, as SPICE does (L. W. Nagel, "SPICE2: A computer
program to simulate semiconductor circuits", UCB/ERL M520, Univ. of California, Berkeley, 1975;
not re-read for this module, no section number claimed):

    (A_k + G(x_j))·x' = b − i_eq(x_j),        x_(j+1) = x_j + α·(x' − x_j)

* Start: the previous accepted solution; the operating point starts from 0 V and is solved the
  same way with the DC matrix. Every solve of the plan iterates: grid times, BE and trapezoidal
  sub-steps, the pieces of a split sub-step.
* Voltage-step limiting (required by the brief): α starts at 1, or at the factor that brings the
  largest change of a nonlinear element's voltage v(a) − v(b) down to
  :data:`NEWTON_VOLTAGE_LIMIT_V` = 0.5 V (the whole update scaled, so its direction is kept and the
  linear rows' residual is scaled by 1 − α). Its value is not tuned. Piecewise-linear tables with
  linear extrapolation cannot overflow (SPICE's main reason for limiting), but the limit is what
  keeps the backtracking below short: a Newton step from a flat part of a table can be as long
  as R·ΔI (a 100 kΩ divider stepped 1000.25 → 0 V into the saturating table below: about 2 kV),
  and halving that down to the steep part takes more than the bounded halvings. Measured: with
  the limit, 1 / 10 / 100 kΩ converge with 1 halving and at most 3 iterations per solve; without
  it, 5 and 17 halvings at 1 and 10 kΩ, and 100 kΩ raises. It costs iterations elsewhere (clamp
  gate, ideal step at 50 ps: at most 12 per solve with it, 7 without).
* Backtracking (fix round 1, coordinator ruling): the step α·(x' − x_j) is accepted when the
  Newton correction its residual would cause, computed with this iteration's factorization,
  is small enough: |J_j⁻¹·F(x_j + α·dx)| <= (1 − α/2)·|dx|, F = A_k·x + N(x) − b, both norms over
  the node voltages (V). Otherwise α is halved, at most :data:`NEWTON_BACKTRACK_HALVINGS` = 10
  times; if none passes, the shortest step is taken. A trial evaluates only the devices'
  currents and one solve with the existing factorization (nothing is factorized, nothing
  committed). This is P. Deuflhard's natural monotonicity test (*Newton Methods for Nonlinear
  Problems: Affine Invariance and Adaptive Algorithms*, Springer Series in Computational
  Mathematics 35, 2004; chapter and section UNVERIFIED, the book not checked for this module: an
  open item for the G0 owner), with plain halving in place of its predicted damping
  factor. It is measured in volts because a residual norm over all rows mixes the branch rows'
  volts with the KCL rows' amperes: after a source step the source row dominates and shrinks by
  1 − α at every shortened step, so a decrease test on |F| (Armijo, factor 1 − 1e-4·α) was
  measured to pass 16 iterations of a 2-cycle before it engaged (100 Ω divider below), a delay
  expected (not measured) to grow with the ratio of the branch rows' volts to the KCL rows'
  amperes, i.e. with the resistances. Why it is needed: on a monotone, passive table whose root
  lies in a steep segment between flat ones (0.1 S for |V| < 0.1 V, ±10 mA flat beyond), plain
  Newton from a flat part lands on the other flat part and back, and the voltage limit only
  shortens that 2-cycle (review of task 0.1c: 100 Ω divider stepped 1.25 → 0 V, 30 Ω divider
  0.55 → 0 V, the same table at a 50 Ω line's far end with 0 or 0.1 pF; all raised
  :class:`ConvergenceError` with the limit on and off). With backtracking they converge in at most
  3 iterations per solve, with the limit on or off, to independently solved roots
  (``tests/test_si_newton.py``). For a smooth F and a nonsingular Jacobian a short enough step
  always passes (the correction shrinks as 1 − α); with a piecewise-linear table the Jacobian
  changes between segments and, at a table point, takes the slope above it, so no convergence
  proof is claimed: what can still fail is a table with no solution in the circuit (a flat end
  driven past its current), a non-monotonic table (several roots, or a residual minimum that is
  not a root, where the halvings run out every time), an element whose voltage must move more
  than NEWTON_MAX_ITERATIONS × NEWTON_VOLTAGE_LIMIT_V = 50 V in one solve (from the last solution,
  or from 0 V at the operating point: even a linear table; measured, a 2-point 100 Ω table behind
  100 Ω converges from 99 V and raises from 101 V), and progress too slow for the cap. Measured
  besides the gates: the review's 24 IBIS-like pulldown probes (steep clamp below 0 V, 10 Ω
  triode, flat saturation; at a line end under ideal steps; C_comp 0 / 0.1 / 1 pF; h = 5 and
  37 ps) converge with at most 7 iterations per solve (6 before backtracking).
* Convergence, both required, after a full (α = 1) iteration: the UPDATE, no node voltage changed
  by more than :data:`NEWTON_UPDATE_TOL_V` = 1e-9 V; the RESIDUAL, every nonlinear element's
  current at x_(j+1) is within :data:`NEWTON_ABS_TOL_A` = 1e-12 A + :data:`NEWTON_REL_TOL` = 1e-9 ×
  max(|i|, |i_lin|) of its linearization at x_j. After a full iteration the linear rows hold to
  rounding, so that difference is exactly the KCL residual the element leaves at its nodes: the
  test is in amperes, relative to the element's own current (a residual over all rows would mix
  the volts of branch rows with amperes, and count the rounding of large stamps). Node voltages
  converged imply the branch currents, linear functions of them and of the history.
* Cap: :data:`NEWTON_MAX_ITERATIONS` = 100 linear solves per solve time (SPICE's default DC
  iteration limit ITL1: SPICE3f5 User's Manual, "Simulator Variables (.OPTIONS)"; its transient
  limit ITL4 = 10 relies on cutting the step, which a fixed-step run cannot do), then
  :class:`ConvergenceError` naming the time, the solve, the nodes still moving and the elements
  not converged.
* LU reuse: ``A_k + G`` changes only when a conductance in ``G`` changes (a table's segment, or
  k(t)); it is factorized when (step kind, the bytes of ``G``) is new, and the last
  :data:`NEWTON_LU_CACHE` = 8 factorizations are kept (least recently used dropped; this bounds the
  memory of the nonlinear path, whose split-piece matrices are kept unfactorized in the
  :data:`PIECE_CACHE` LRU). A 2-point table has one conductance, so it factorizes once per step
  kind and piece, as the linear run does (equal counts measured with one split jump; with more
  distinct kinds than the caches hold, the two paths evict differently and the counts can differ);
  a k(t) ramp changes ``G`` at every solve on the ramp. A singular Jacobian (a node held only by
  tables at zero slope, or with k = 0) raises :class:`CircuitError` with the time and the nodes:
  no GMIN conductance is added (it would change every result). Circuits without nonlinear devices
  never enter this path: one factorization per matrix, as before.
* Measured (``tests/test_si_newton.py``): a 2-point table as a 100 Ω load behind a line, step in a
  split sub-step, reproduces the resistor to 1.3e-15 relative with the same 6 factorizations (at
  most 4 iterations per solve). Clamp gate (an open line, Z0 50 Ω, Td 1 ns, driven 0 → 5 V
  through 25 Ω, a 50-point exponential diode table to a 3.3 V rail at the far end; coordinator
  ruling on which h binds it): with a 100 ps linear edge, h vs h/2 differ by 1.8e-15 V at
  h = 5 ps (t_r/20; h divides Td, and every sample equals the exact continuous-time solution of
  the bounces to 2.5e-13 V) and by 0.26 % (near end) / 0.0087 % (far end) of the swing at the
  non-commensurate h = 4.7 ps (samples off the exact solution by up to 21 mV / 0.64 mV, the
  line's interpolation at the edge's corners, ``tline.py``); at most 8 iterations per solve; no
  sample at either end, at h or h/2, leaves the exact solution's range (the near end's physical
  maximum is 4.637 V: while the edge rises the clamp is still off and the far end reflects as an
  open end, a reflection that reaches the near end at 2·Td). With an ideal step at h = 50 ps
  (commensurate): at most 12 iterations per solve, every sample equal to the exact solution's
  left limit to 2.5e-13 V, the first far-end plateau to the independent root to 2e-16.
* Ideal edges through a line at a non-commensurate h (declared; review of task 0.1c): the line
  interpolates an ideal step's arrival between its samples (``tline.py``), so the sample next to
  each arrival carries an error of the order of the swing whose size is set by where that
  sample falls relative to the arrival, not by h: it does not shrink as h does. Behind a
  nonlinear load it can leave a sample outside both physical levels. Clamp gate with the ideal
  step, h = 29 ps run at h/2 = 14.5 ps: the far-end sample at 1.0005 ns, 0.5 ps after the
  arrival, reads 3.678 V (the plateau is 4.056 V), below the clamp's knee, so the line's
  reflected Branin wave v + Z0·i is 3.678 V there instead of the clamped 1.445 V, and the near end
  reads 4.534 V at 2.001 ns, 0.72 V (18 % of the swing) above its upper level
  3.815 V; at h = 2.899 ps, with a far-end sample 40 % into the source's first BE sub-step,
  0.40 V above (4.212 V; 4.221 V at h/2). A linear load cannot leave its levels this way. Overshoot
  and level metrics (tasks 2.x) therefore need the edges resolved by h (the gate's t_r/20 shows
  none outside), or h dividing every delay.
* Stiff nonlinear loads (declared; coordinator ruling: no damping added in 0.1c): an ideal step
  arriving through a line is not BE-damped (``tline.py``), and a conducting clamp in parallel with
  a capacitance is a very stiff mode (τ = C/(g_diode + 1/Z0)), so the trapezoidal rule leaves an
  undamped alternation there. Measured, clamp gate with a far-end capacitor to ground, deviation
  from the exact plateau (the far end's DC value once the capacitor is charged) on Td + 0.2 ns …
  3·Td, at h = 50 / 25 / 12.5 ps: 0.1 pF (τ = 0.022 ps): max 13 / 28 / 37 mV, the alternation's
  envelope decaying by 0.995 / 0.990 / 0.980 per step (fitted over the window), against the
  linearised |(2 − h/τ)/(2 + h/τ)| = 0.998 / 0.997 / 0.993; 1 pF (τ = 0.22 ps): max 11 / 6.7 / 1.3
  mV, envelope 0.950 / 0.950 / 0.931 per step against 0.983 / 0.966 / 0.933 (the convex diode
  makes the alternation asymmetric, e.g. −13 / +3.4 mV, and damps it a little faster than the
  linearised mode). The far end exceeds the exact plateau by at most 3.4–12 mV (≤ 0.3 % of the
  4.06 V swing). Task 2.2's h ≤ τ_min/2 removes it only if τ_min counts the clamp's on-state
  (sub-picosecond here).


Speed: per step one sparse product with ``H_k``, one with ``B`` and one LU solve; no Python work
per element (with nonlinear devices: per Newton iteration one vectorised evaluation per device
type, one LU solve, and a factorization when the Jacobian is new; a shortened or backtracked step
adds per trial one evaluation per device type and one solve with the same factorization; a
table's k(t) is sampled with the sources, once per run over all solve times). Task 2.2 cut the
Python work per step without changing a single number (every waveform bit-identical to the
engine before it, checked by ``tools/si_step_speed.py``): each Newton iterate is evaluated once
per device (``Device.evaluate``) and that evaluation serves its linearization, residual,
convergence test and commit, the accepted solution of one solve being the first iterate of the
next; the sparse products call SciPy's own CSR kernel without its operator dispatch (the same
sums in the same order); the lines' per-step arrays are built once and their history read with
fewer NumPy calls (same arithmetic).
"""

from __future__ import annotations

import functools
import math
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu

from coppernicus.engine.si.circuit import (
    GROUND,
    Capacitor,
    Circuit,
    CircuitError,
    CoupledInductors,
    CurrentSource,
    Inductor,
    Resistor,
    TableConductance,
    VoltageSource,
    Waveform,
)
from coppernicus.engine.solve import Cancelled

BE_SUBSTEPS = 16          # backward-Euler sub-steps of h/16 after each jump (module docstring)
PIECE_CACHE = 4           # split-piece matrices kept at once (least recently used dropped)
GRID_TOL = 1e-9           # a jump within GRID_TOL·h (+ 4 ulp) of a sub-grid time, either side, is at it

# Newton–Raphson for nonlinear devices (module docstring, "Nonlinear devices")
NEWTON_MAX_ITERATIONS = 100     # linear solves per solve time before ConvergenceError
NEWTON_UPDATE_TOL_V = 1e-9      # converged: no node voltage changed by more than this in the last iteration
NEWTON_ABS_TOL_A = 1e-12        # ... and each nonlinear current matches its linearization within
NEWTON_REL_TOL = 1e-9           # NEWTON_ABS_TOL_A + NEWTON_REL_TOL·|current|
NEWTON_VOLTAGE_LIMIT_V = 0.5    # an iteration moves no nonlinear element's voltage by more than this
NEWTON_LU_CACHE = 8             # Jacobian factorizations kept (least recently used dropped)
NEWTON_BACKTRACK_HALVINGS = 10  # halvings of a step whose residual does not shrink enough (then taken)
MAX_EXTRAPOLATION_SPANS = 1000  # own: stretches kept per table conductance; later ones widen the last (said)


def _checked_kernel(kernel):
    """``kernel`` (SciPy's private ``csr_matvec``) when a probe on a 1x1 CSR gives what ``a @ x``
    gives, else None (Step C fix wave E-M7: the kernel is private, so a later SciPy may change it;
    any exception, a TypeError from a changed signature say, or another result falls back to the
    operator, the same arithmetic)."""
    if kernel is None:
        return None
    try:
        a = sp.csr_matrix(np.array([[3.0]]))
        x = np.array([0.5])
        y = np.zeros(1)
        kernel(1, 1, a.indptr, a.indices, a.data, x, y)
        return kernel if np.array_equal(y, a @ x) else None
    except Exception:           # noqa: BLE001 - any failure of a private kernel: the operator
        return None


try:                            # SciPy's own CSR kernel, called without its dispatch (task 2.2)
    from scipy.sparse._sparsetools import csr_matvec as _csr_matvec
except ImportError:             # pragma: no cover - a SciPy without it: the operator, same result
    _csr_matvec = None
_csr_matvec = _checked_kernel(_csr_matvec)     # probed once, here


_max0 = functools.partial(np.maximum.reduce, initial=0.0)   # a.max(initial=0.0), without the wrapper


def _matvec(a: sp.csr_matrix, x: np.ndarray) -> np.ndarray:
    """``a @ x`` for a CSR matrix and a float vector: the kernel SciPy's ``@`` calls (``csr_matvec``
    into a zeroed vector), so the same sums in the same order, without the operator's dispatch."""
    if (_csr_matvec is None or a.format != "csr" or x.dtype != np.float64 or a.dtype != np.float64
            or x.ndim != 1 or not x.flags.c_contiguous):
        return a @ x
    y = np.zeros(a.shape[0])
    _csr_matvec(a.shape[0], a.shape[1], a.indptr, a.indices, a.data, x, y)
    return y


class ConvergenceError(CircuitError):
    """Newton–Raphson did not converge at a solve: the message names the time, the nodes and the
    nonlinear elements involved."""


@dataclass(frozen=True)
class StepKind:
    """The integration of one solve: ``method`` "trap" (trapezoidal) or "be" (backward Euler) over
    ``dt_s``."""

    method: str
    dt_s: float


@dataclass(frozen=True)
class Excitation:
    """A known time function the engine samples at every solve time (jumps placed and sampled as
    the module docstring's "Backward-Euler policy" says): ``b[rows] += coeffs · wave(t)``; ``name``
    the element it belongs to and ``what`` what it is (for warnings). With no rows it enters no
    equation: it is a value its device reads (``Device.sampled``), e.g. a table's k(t)."""

    rows: np.ndarray
    coeffs: np.ndarray
    wave: Waveform
    name: str = ""
    what: str = "source"


@dataclass(frozen=True)
class DcPath:
    """A DC branch of ``element`` between nodes ``a`` and ``b`` (names) at the operating point:
    ``fixes_voltage`` True for a branch that fixes v(a) − v(b) (voltage source, short, capacitor
    with an initial voltage), False for a conductance."""

    element: str
    a: str
    b: str
    fixes_voltage: bool


class Triplets:
    """Accumulates sparse matrix entries; entries on a ground index (−1) are dropped."""

    def __init__(self) -> None:
        self._r: List[np.ndarray] = []
        self._c: List[np.ndarray] = []
        self._v: List[np.ndarray] = []

    def add(self, rows, cols, vals) -> None:
        r, c, v = np.broadcast_arrays(np.asarray(rows, dtype=np.int64), np.asarray(cols, dtype=np.int64),
                                      np.asarray(vals, dtype=float))
        self._r.append(r.ravel())
        self._c.append(c.ravel())
        self._v.append(v.ravel())

    def matrix(self, n: int) -> sp.csr_matrix:
        if not self._r:
            return sp.csr_matrix((n, n))
        r, c, v = (np.concatenate(x) for x in (self._r, self._c, self._v))
        keep = (r >= 0) & (c >= 0)
        return sp.coo_matrix((v[keep], (r[keep], c[keep])), shape=(n, n)).tocsr()


class Device:
    """Engine side of one IR element type: every instance of the type, in arrays. See the module
    docstring ("Element interface") for the contract; the defaults do nothing."""

    n_branches: int = 0
    has_step_hooks: bool = False
    nonlinear: bool = False
    reads_excitations: bool = False

    def __init__(self, elements: Sequence[object]) -> None:
        self.elements = list(elements)

    def bind(self, node_index: Callable[[Sequence[str]], np.ndarray], first_branch: int) -> None:
        pass

    def prepare(self, step_s: float) -> None:
        pass

    def stamp(self, kind: StepKind, a: Triplets, hist: Triplets) -> None:
        pass

    def stamp_dc(self, a: Triplets, b: np.ndarray) -> None:
        pass

    def excitations(self) -> List[Excitation]:
        return []

    def jumps_s(self, stop_s: float, start_s: float = 0.0) -> List[float]:
        return []

    def dc_paths(self) -> List[DcPath]:
        return []

    def recorded_currents(self) -> Dict[str, int]:
        return {}

    def branch_names(self) -> List[str]:
        """A name for each of the device's branch unknowns, in order (:func:`linearized_matrices`)."""
        return [f"{type(self).__name__} branch {j}" for j in range(self.n_branches)]

    def wave_columns(self) -> Tuple[List[str], np.ndarray]:
        """For a device that keeps line waves in a history (``tline.History``): the name of each
        column and the delay (s) after which the other end reads it, for
        ``simulate(record_line_waves=True)``. None by default."""
        return [], np.empty(0)

    def last_wave(self) -> Optional[np.ndarray]:
        """The wave columns of the last committed solve (see :meth:`wave_columns`)."""
        return None

    def imposed_currents(self) -> Dict[str, Waveform]:
        return {}

    def initial_conditions(self) -> List[str]:
        return []

    def assumptions(self) -> List[str]:
        return []

    def warnings(self) -> List[str]:
        return []

    def extrapolations(self) -> List["TableExtrapolation"]:
        """For a table device: each element used outside its table in the run, with when
        (:class:`TableExtrapolation`, Step E fix I1). None by default."""
        return []

    def sampled(self, values: np.ndarray) -> None:
        pass

    def rhs(self, b: np.ndarray, t_s: float, kind: StepKind) -> None:
        pass

    def commit(self, x: np.ndarray, t_s: float, on_grid: bool) -> None:
        pass

    # ---- nonlinear devices (``nonlinear = True``); none of these may change state
    def jacobian_pattern(self) -> Tuple[np.ndarray, np.ndarray]:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)

    def linearize(self, x: np.ndarray, t_s: float, kind: Optional[StepKind],
                  jac: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        return np.empty(0, dtype=np.int64), np.empty(0)

    def mismatch(self, x: np.ndarray, x_lin: np.ndarray, t_s: float,
                 kind: Optional[StepKind]) -> Tuple[np.ndarray, np.ndarray]:
        return np.empty(0), np.empty(0)

    def control_change(self, dx: np.ndarray) -> np.ndarray:
        return np.empty(0)

    def currents(self, x: np.ndarray, t_s: float, kind: Optional[StepKind]) -> Tuple[np.ndarray, np.ndarray]:
        return np.empty(0, dtype=np.int64), np.empty(0)

    # ---- evaluation protocol of the Newton loop (task 2.2, a refactor of cost): the loop evaluates a
    # device once per iterate and passes that evaluation to the hooks above. The defaults keep the
    # plain hooks (the evaluation is the iterate itself); a device may override them to share work
    # between the hooks at one iterate. Same arithmetic either way: results are unchanged.
    def evaluate(self, x: np.ndarray, t_s: float, kind: Optional[StepKind]) -> object:
        return x

    def linearize_ev(self, ev: object, t_s: float, kind: Optional[StepKind],
                     jac: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        return self.linearize(ev, t_s, kind, jac)

    def currents_ev(self, ev: object, t_s: float, kind: Optional[StepKind]) -> Tuple[np.ndarray, np.ndarray]:
        return self.currents(ev, t_s, kind)

    def mismatch_ev(self, ev: object, ev_lin: object, t_s: float,
                    kind: Optional[StepKind]) -> Tuple[np.ndarray, np.ndarray]:
        return self.mismatch(ev, ev_lin, t_s, kind)


class _TwoTerminal(Device):
    """Shared set-up: node indices ``a``/``b`` (or ``p``/``n``) and one branch per element if
    ``n_branches`` is set to the count by the subclass."""

    def _nodes(self, node_index, first: str, second: str) -> None:
        self.ia = node_index([getattr(e, first) for e in self.elements])
        self.ib = node_index([getattr(e, second) for e in self.elements])
        self.names = [e.name for e in self.elements]

    def _kcl(self, a: Triplets) -> None:
        a.add(self.ia, self.k, 1.0)
        a.add(self.ib, self.k, -1.0)


class ResistorDevice(_TwoTerminal):
    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        self.g = np.array([1.0 / e.r_ohm for e in self.elements])

    def stamp(self, kind, a, hist):
        self.stamp_dc(a, None)

    def stamp_dc(self, a, b):
        a.add(self.ia, self.ia, self.g)
        a.add(self.ib, self.ib, self.g)
        a.add(self.ia, self.ib, -self.g)
        a.add(self.ib, self.ia, -self.g)

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, False) for e in self.elements]


class CapacitorDevice(_TwoTerminal):
    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = len(self.elements)

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        self.k = first_branch + np.arange(self.n_branches)
        self.c = np.array([e.c_f for e in self.elements])
        self.ic = np.array([e.v0_v is not None for e in self.elements])
        self.v0 = np.array([e.v0_v if e.v0_v is not None else 0.0 for e in self.elements])

    def stamp(self, kind, a, hist):
        g = (2.0 if kind.method == "trap" else 1.0) * self.c / kind.dt_s
        self._kcl(a)
        a.add(self.k, self.ia, -g)
        a.add(self.k, self.ib, g)
        a.add(self.k, self.k, 1.0)
        hist.add(self.k, self.ia, -g)
        hist.add(self.k, self.ib, g)
        if kind.method == "trap":
            hist.add(self.k, self.k, -1.0)

    def stamp_dc(self, a, b):
        self._kcl(a)
        ic, k = self.ic, self.k
        a.add(k[ic], self.ia[ic], 1.0)            # v(a) − v(b) = v0_v
        a.add(k[ic], self.ib[ic], -1.0)
        b[k[ic]] += self.v0[ic]
        a.add(k[~ic], k[~ic], 1.0)                # open: i = 0

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, True) for e in self.elements if e.v0_v is not None]

    def initial_conditions(self):
        return [f"{e.name} {e.v0_v:g} V" for e in self.elements if e.v0_v is not None]

    def branch_names(self):
        return [f"i({e.name})" for e in self.elements]


class InductorDevice(_TwoTerminal):
    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = len(self.elements)

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        self.k = first_branch + np.arange(self.n_branches)
        self.l_h = np.array([e.l_h for e in self.elements])
        self.ic = np.array([e.i0_a is not None for e in self.elements])
        self.i0 = np.array([e.i0_a if e.i0_a is not None else 0.0 for e in self.elements])

    def stamp(self, kind, a, hist):
        r = (2.0 if kind.method == "trap" else 1.0) * self.l_h / kind.dt_s
        self._kcl(a)
        a.add(self.k, self.ia, 1.0)
        a.add(self.k, self.ib, -1.0)
        a.add(self.k, self.k, -r)
        hist.add(self.k, self.k, -r)
        if kind.method == "trap":
            hist.add(self.k, self.ia, -1.0)
            hist.add(self.k, self.ib, 1.0)

    def stamp_dc(self, a, b):
        self._kcl(a)
        ic, k = self.ic, self.k
        a.add(k[ic], k[ic], 1.0)                  # i = i0_a
        b[k[ic]] += self.i0[ic]
        a.add(k[~ic], self.ia[~ic], 1.0)          # short: v(a) − v(b) = 0
        a.add(k[~ic], self.ib[~ic], -1.0)

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, True) for e in self.elements if e.i0_a is None]

    def initial_conditions(self):
        return [f"{e.name} {e.i0_a:g} A" for e in self.elements if e.i0_a is not None]

    def branch_names(self):
        return [f"i({e.name})" for e in self.elements]


class CoupledInductorsDevice(Device):
    """Every :class:`~coppernicus.engine.si.circuit.CoupledInductors`: one branch current per inductor
    (near to far), its row the inductor's with the whole row of L (:class:`InductorDevice`'s companion)."""

    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = sum(len(e.near_nodes) for e in self.elements)

    def bind(self, node_index, first_branch):
        self.ia = np.concatenate([node_index(list(e.near_nodes)) for e in self.elements])
        self.ib = np.concatenate([node_index(list(e.far_nodes)) for e in self.elements])
        self.k = first_branch + np.arange(self.n_branches)
        rows, cols, vals = [], [], []
        at = first_branch
        for e in self.elements:
            n = len(e.near_nodes)
            m = np.array(e.l_h)
            rows.append(np.repeat(at + np.arange(n), n))
            cols.append(np.tile(at + np.arange(n), n))
            vals.append((0.5 * (m + m.T)).ravel())
            at += n
        self.rows, self.cols, self.l_h = np.concatenate(rows), np.concatenate(cols), np.concatenate(vals)

    def _kcl(self, a):
        a.add(self.ia, self.k, 1.0)
        a.add(self.ib, self.k, -1.0)

    def stamp(self, kind, a, hist):
        r = (2.0 if kind.method == "trap" else 1.0) * self.l_h / kind.dt_s
        self._kcl(a)
        a.add(self.k, self.ia, 1.0)
        a.add(self.k, self.ib, -1.0)
        a.add(self.rows, self.cols, -r)
        hist.add(self.rows, self.cols, -r)
        if kind.method == "trap":
            hist.add(self.k, self.ia, -1.0)
            hist.add(self.k, self.ib, 1.0)

    def stamp_dc(self, a, b):
        self._kcl(a)
        a.add(self.k, self.ia, 1.0)               # each branch a short: v(near) − v(far) = 0
        a.add(self.k, self.ib, -1.0)

    def dc_paths(self):
        return [DcPath(f"{e.name} (branch {k + 1})", p, q, True)
                for e in self.elements for k, (p, q) in enumerate(zip(e.near_nodes, e.far_nodes))]

    def branch_names(self):
        return [f"i({e.name}, branch {k + 1})" for e in self.elements for k in range(len(e.near_nodes))]


class VoltageSourceDevice(_TwoTerminal):
    def __init__(self, elements):
        super().__init__(elements)
        self.n_branches = len(self.elements)

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "p", "n")
        self.k = first_branch + np.arange(self.n_branches)

    def stamp(self, kind, a, hist):
        self.stamp_dc(a, None)

    def stamp_dc(self, a, b):
        self._kcl(a)
        a.add(self.k, self.ia, 1.0)
        a.add(self.k, self.ib, -1.0)

    def excitations(self):
        return [Excitation(np.array([k]), np.array([1.0]), e.wave, e.name)
                for k, e in zip(self.k, self.elements)]

    def dc_paths(self):
        return [DcPath(e.name, e.p, e.n, True) for e in self.elements]

    def recorded_currents(self):
        return {e.name: int(k) for k, e in zip(self.k, self.elements)}

    def branch_names(self):
        return [f"i({e.name})" for e in self.elements]


class CurrentSourceDevice(_TwoTerminal):
    def bind(self, node_index, first_branch):
        self._nodes(node_index, "p", "n")

    def excitations(self):
        # current p → n through the source: it leaves node p and enters node n
        return [Excitation(np.array([p, n]), np.array([-1.0, 1.0]), e.wave, e.name)
                for p, n, e in zip(self.ia, self.ib, self.elements)]

    def imposed_currents(self):
        return {e.name: e.wave for e in self.elements}


def _listed(names: Sequence[str], limit: int = 10) -> str:
    shown = ", ".join(repr(nm) for nm in names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


class TableConductanceDevice(_TwoTerminal):
    """Every :class:`~coppernicus.engine.si.circuit.TableConductance`: current a → b equal to
    k(t)·I(V), V = v(a) − v(b), I piecewise linear through the table and extended linearly beyond
    its ends (the end segments' slopes). Tables of different lengths are padded into one array per
    quantity so that every evaluation is vectorised over the elements. At a table point the slope
    is the one of the segment above it. No stamps: the element enters only through
    :meth:`linearize`. ``commit`` records the range of V over the accepted solutions, for the
    extrapolation warning, and each stretch of consecutive accepted solves at which V lies outside
    the table (:meth:`extrapolations`, Step E fix I1: when the data was left, not only that it was)."""

    nonlinear = True
    has_step_hooks = True
    reads_excitations = True

    def bind(self, node_index, first_branch):
        self._nodes(node_index, "a", "b")
        m = len(self.elements)
        n_pts = np.array([len(e.v_points_v) for e in self.elements])
        width = int(n_pts.max())
        self.vp = np.zeros((m, width))
        self.ip = np.zeros((m, width))
        self.slope = np.zeros((m, width - 1))
        self.inner = np.full((m, width - 2), np.inf)      # interior points: count those <= V
        for j, e in enumerate(self.elements):
            v, i = np.array(e.v_points_v, dtype=float), np.array(e.i_points_a, dtype=float)
            self.vp[j, :len(v)], self.ip[j, :len(i)] = v, i
            self.slope[j, :len(v) - 1] = np.diff(i) / np.diff(v)
            self.inner[j, :len(v) - 2] = v[1:-1]
        self.v_first = self.vp[:, 0].copy()
        self.v_last = np.array([e.v_points_v[-1] for e in self.elements], dtype=float)
        self.row = np.arange(m)
        self.k_rows = np.array([j for j, e in enumerate(self.elements) if e.k is not None], dtype=np.int64)
        self.k = np.ones(m)                                 # k(t) of the current solve (1: none given)
        self.seen_lo = np.full(m, np.inf)
        self.seen_hi = np.full(m, -np.inf)
        self._outside = np.zeros(m, dtype=bool)             # V outside the table at the last commit
        self._n_outside = 0
        self._since = np.zeros(m)                           # the open stretch's first solve time
        self._t_last = 0.0                                  # the last commit's time
        self._spans: List[List[Tuple[float, float]]] = [[] for _ in range(m)]
        self._capped = np.zeros(m, dtype=bool)
        self.jumping: List[str] = []
        # index arrays and a flat table for the per-iterate work (task 2.2: fewer NumPy calls, the same
        # arithmetic). A ground (−1) terminal reads a 0.0 appended to the iterate: v(a) − 0.0 and
        # 0.0 − v(b), as the masked form gave. Each table row holds (V point, I point, slope above)
        self._grounded = bool((self.ia < 0).any() or (self.ib < 0).any())
        self._n_x = -1                                      # ground read at index len(x) (_volts)
        self._ia_x = self._ib_x = self.ia
        slope_pad = np.concatenate([self.slope, np.zeros((m, 1))], axis=1)
        self._tab = np.stack([self.vp, self.ip, slope_pad], axis=-1).reshape(m * width, 3)
        self._pt = self.row * width                         # row offsets into the flat table
        self._zero1 = np.zeros(1)
        self._lin_rows = np.concatenate([self.ia, self.ib])
        self._evs: List[list] = []                          # the last evaluations (:meth:`evaluate`)
        self._kver = 0
        self._sign4 = np.array([[1.0], [1.0], [-1.0], [-1.0]])
        self._sign2 = np.array([[1.0], [-1.0]])

    def excitations(self):
        """Each given k(t), a waveform with no rows: the engine samples it like a source (jumps
        placed, the value before a jump taken at a solve time, a sub-step's mean around a jump
        inside it) and hands the values to :meth:`sampled` before each solve."""
        return [Excitation(np.empty(0, dtype=np.int64), np.empty(0), e.k, e.name, "k(t) of table conductance")
                for e in self.elements if e.k is not None]

    def sampled(self, values):
        self.k[self.k_rows] = values
        self._kver += 1                                     # k-scaled values of kept evaluations are stale

    def _volts(self, x):
        """V = v(a) − v(b) of every element, ground (−1) at 0 V (a 0.0 appended to ``x`` and read
        at index len(x): exactly the masked form's v(a) − 0.0 and 0.0 − v(b))."""
        if not self._grounded:
            return x[self.ia] - x[self.ib]
        if len(x) != self._n_x:                             # the ground index is len(x)
            self._n_x = len(x)
            self._ia_x = np.where(self.ia >= 0, self.ia, len(x))
            self._ib_x = np.where(self.ib >= 0, self.ib, len(x))
        xe = np.concatenate((x, self._zero1))
        return xe[self._ia_x] - xe[self._ib_x]

    def _raw(self, v):
        """I(V) and dI/dV of every element at the voltages ``v``, before the k(t) factor."""
        row = self._tab[self._pt + np.add.reduce(v[:, None] >= self.inner, axis=1)]
        slope = row[:, 2]
        return row[:, 1] + slope * (v - row[:, 0]), slope

    def _eval(self, v):
        """Current k·I(V) and conductance k·dI/dV of every element at the voltages ``v`` (k as
        sampled for the current solve)."""
        i, slope = self._raw(v)
        return self.k * i, self.k * slope

    def evaluate(self, x, t_s, kind):
        """The evaluation at the iterate ``x``: ``[x, V, I(V), dI/dV, k version, k·I, k version,
        k·dI/dV]``, the k-scaled pair filled when first asked for (:meth:`_ki`, :meth:`_kg`) and
        redone after k changes (:meth:`sampled`). The last three evaluations are kept and reused when
        the engine passes the same array again (the accepted solution of a solve is committed and is
        the first iterate of the next solve): the engine never changes an iterate in place."""
        for ev in self._evs:
            if ev[0] is x:
                return ev
        v = self._volts(x)
        i_raw, s_raw = self._raw(v)
        ev = [x, v, i_raw, s_raw, -1, None, -1, None]
        self._evs.append(ev)
        if len(self._evs) > 3:
            del self._evs[0]
        return ev

    def _ki(self, ev):
        if ev[4] != self._kver:
            ev[4], ev[5] = self._kver, self.k * ev[2]
        return ev[5]

    def _kg(self, ev):
        if ev[6] != self._kver:
            ev[6], ev[7] = self._kver, self.k * ev[3]
        return ev[7]

    def linearize_ev(self, ev, t_s, kind, jac):
        g = self._kg(ev)
        np.multiply(self._sign4, g, out=jac.reshape(4, -1))   # [g, g, −g, −g]: ×(−1) is exact
        i_eq = self._ki(ev) - g * ev[1]                     # Norton: i ≈ g·V + i_eq
        return self._lin_rows, (self._sign2 * i_eq).ravel()  # [i_eq, −i_eq]

    def currents_ev(self, ev, t_s, kind):
        return self._lin_rows, (self._sign2 * self._ki(ev)).ravel()

    def mismatch_ev(self, ev, ev_lin, t_s, kind):
        i = self._ki(ev)
        lin = self._ki(ev_lin) + self._kg(ev_lin) * (ev[1] - ev_lin[1])
        return np.abs(i - lin), np.maximum(np.abs(i), np.abs(lin))

    def control_change(self, dx):
        return np.abs(self._volts(dx))

    def jacobian_pattern(self):
        ia, ib = self.ia, self.ib
        return np.concatenate([ia, ib, ia, ib]), np.concatenate([ia, ib, ib, ia])

    def linearize(self, x, t_s, kind, jac):
        v = self._volts(x)
        i, g = self._eval(v)
        jac[:] = np.concatenate([g, g, -g, -g])
        i_eq = i - g * v                                    # Norton: i ≈ g·V + i_eq
        return np.concatenate([self.ia, self.ib]), np.concatenate([i_eq, -i_eq])

    def mismatch(self, x, x_lin, t_s, kind):
        v, v0 = self._volts(x), self._volts(x_lin)
        i, _ = self._eval(v)
        i0, g0 = self._eval(v0)
        lin = i0 + g0 * (v - v0)
        return np.abs(i - lin), np.maximum(np.abs(i), np.abs(lin))

    def currents(self, x, t_s, kind):
        i, _ = self._eval(self._volts(x))
        return np.concatenate([self.ia, self.ib]), np.concatenate([i, -i])

    def commit(self, x, t_s, on_grid):
        v = self.evaluate(x, t_s, None)[1]
        np.minimum(self.seen_lo, v, out=self.seen_lo)
        np.maximum(self.seen_hi, v, out=self.seen_hi)
        out = (v < self.v_first) | (v > self.v_last)       # the warning's test, per solve
        if self._n_outside or out.any():
            for j in np.flatnonzero(out != self._outside).tolist():
                if out[j]:                                  # a stretch begins at this solve
                    self._since[j] = t_s
                else:                                       # it ended at the previous solve
                    self._close(j, self._t_last)
            self._outside = out
            self._n_outside = int(np.count_nonzero(out))
        self._t_last = t_s

    def _close(self, j: int, t_end: float) -> None:
        spans = self._spans[j]
        if len(spans) < MAX_EXTRAPOLATION_SPANS:
            spans.append((float(self._since[j]), float(t_end)))
        else:                                               # the cap: the last stretch widens to cover it
            spans[-1] = (spans[-1][0], float(t_end))
            self._capped[j] = True

    def extrapolations(self) -> List["TableExtrapolation"]:
        """Each element whose V left its table in the run: its range, its table's and the stretches
        of accepted solves outside the table (:class:`TableExtrapolation`). Call once, after the run."""
        for j in np.flatnonzero(self._outside).tolist():   # still outside at the run's last solve
            self._close(j, self._t_last)
        self._outside[:] = False
        self._n_outside = 0
        out = []
        for j, e in enumerate(self.elements):
            if self._spans[j]:
                out.append(TableExtrapolation(e.name, float(self.seen_lo[j]), float(self.seen_hi[j]),
                                              float(self.v_first[j]), float(self.v_last[j]),
                                              tuple(self._spans[j]), bool(self._capped[j])))
        return out

    def jumps_s(self, stop_s, start_s=0.0):
        """None of its own: k(t)'s jumps are its excitations', which the engine lists. Only notes
        which elements have one, for the assumptions."""
        self.jumping = [e.name for e in self.elements if e.k is not None and e.k.jumps_s(stop_s, start_s)]
        return []

    def dc_paths(self):
        return [DcPath(e.name, e.a, e.b, False) for e in self.elements]

    def assumptions(self):
        out = [f"table conductances ({len(self.names)}: {_listed(self.names)}): current k(t)·I(V) from "
               f"a to b, V = v(a) - v(b), I piecewise linear through each table's points and "
               f"extrapolated linearly outside them with the slopes of its end segments; at a table "
               f"point the Newton Jacobian takes the slope of the segment above it"]
        if self.k_rows.size:
            out.append("k(t) sampled by the engine exactly like a source waveform (the same solve "
                       "times, the same jump placement): its slope changes (ramp corners, PWL points) "
                       "are integrated by the trapezoidal rule at the grid times, as a source's are")
        if self.jumping:
            out.append(f"k(t) value jump(s) of {_listed(self.jumping)} in the run: handled as a source's "
                       f"jump (a jump within 1e-9·h of a solve time is taken there with the value "
                       f"before it, the operating point included; one in the last sub-step before a "
                       f"grid time splits it; the BE sub-steps follow); a jump inside an earlier "
                       f"sub-step enters it as k's mean over the sub-step, which multiplies I(V) at "
                       f"the sub-step's end: exact for the charge only while V is constant over the "
                       f"sub-step (h/16), first order otherwise, as the sub-step's BE is")
        return out

    def warnings(self):
        out = []
        for j, e in enumerate(self.elements):
            lo, hi = float(self.seen_lo[j]), float(self.seen_hi[j])
            if lo < self.v_first[j] or hi > self.v_last[j]:
                out.append(f"table conductance {e.name!r}: V = v(a) - v(b) reached {lo:.6g} … {hi:.6g} V, "
                           f"outside its table [{self.v_first[j]:.6g}, {self.v_last[j]:.6g}] V: the current "
                           f"there is extrapolated linearly (end segments' slopes), not data")
        return out


_DEVICES: Dict[type, type] = {
    Resistor: ResistorDevice,
    Capacitor: CapacitorDevice,
    Inductor: InductorDevice,
    CoupledInductors: CoupledInductorsDevice,
    VoltageSource: VoltageSourceDevice,
    CurrentSource: CurrentSourceDevice,
    TableConductance: TableConductanceDevice,
}


def register_device(element_type: type, device_class: type) -> None:
    """Map an IR element type to the :class:`Device` subclass that simulates it (done by the
    module that defines the device, e.g. ``tline.py`` for ``TLine``)."""
    _DEVICES[element_type] = device_class


@dataclass(frozen=True)
class TableExtrapolation:
    """A table conductance whose V = v(a) − v(b) left its table's points in the run (the extrapolation
    warning as data, Step E fix I1): ``element`` its name, the range reached ``v_min_v`` … ``v_max_v``,
    its table's first and last points ``table_first_v`` / ``table_last_v``, and ``spans_s``, each stretch
    of consecutive accepted solves (grid and sub-step solves, the operating point at t = 0 included) at
    which V lay outside the table, as (first, last) solve time in s (one solve: first == last). After
    :data:`MAX_EXTRAPOLATION_SPANS` stretches the last one widens to cover every later one
    (``spans_capped``): wider, never narrower, than the solves outside."""

    element: str
    v_min_v: float
    v_max_v: float
    table_first_v: float
    table_last_v: float
    spans_s: Tuple[Tuple[float, float], ...]
    spans_capped: bool = False


@dataclass
class TransientResult:
    """Waveforms on the grid ``times_s`` (k·h): ``node_voltages_v`` per probe, ``source_currents_a``
    per source (SPICE sign: positive into the + terminal through the source; a current source's is
    its waveform). Run facts: ``step_s`` h, ``end_s`` the last time, ``be_substeps``,
    ``be_intervals`` (grid intervals sub-stepped for a jump's BE damping), ``jumps_s`` (the value
    jumps in the run, as taken: one within 1e-9·h before t = 0 is listed at 0),
    ``n_factorizations`` (LU factorizations, the operating point included; with nonlinear devices
    one per distinct Newton Jacobian), ``n_solves`` (time-step solves), ``newton_iterations`` (linear
    solves of the Newton iterations, the operating point included; 0 without nonlinear devices) and
    ``newton_max_iterations`` (the most in one solve); ``assumptions`` and ``warnings`` as data;
    ``table_extrapolation``: each table conductance used outside its table, with the stretches of
    solves where it was (:class:`TableExtrapolation`; the warnings say the same in words)."""

    times_s: np.ndarray
    node_voltages_v: Dict[str, np.ndarray]
    source_currents_a: Dict[str, np.ndarray]
    step_s: float
    end_s: float
    be_substeps: int
    be_intervals: int
    jumps_s: Tuple[float, ...]
    n_factorizations: int
    n_solves: int
    assumptions: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    newton_iterations: int = 0
    newton_max_iterations: int = 0
    line_waves: Optional["LineWaves"] = None
    table_extrapolation: Tuple[TableExtrapolation, ...] = ()


@dataclass(frozen=True)
class LineWaves:
    """The waves the lines keep in their histories, at every accepted solve of a run
    (``simulate(record_line_waves=True)``, task 2.2: the interpolation bound of ``solve.py``):
    ``times_s`` the solve times (t = 0, the operating point, first; then every solve in order,
    sub-steps included), ``waves_v`` (one row per time, one column per wave) the wave v + Z·i of
    each column, ``columns`` what each column is (line and port, or line, mode and end) and
    ``delays_s`` the delay after which the other end reads it (at t − delay, by linear
    interpolation between the samples around that time). ``memory_bytes`` of the arrays."""

    times_s: np.ndarray
    waves_v: np.ndarray
    columns: Tuple[str, ...]
    delays_s: np.ndarray

    @property
    def memory_bytes(self) -> int:
        return int(self.times_s.nbytes + self.waves_v.nbytes)


def simulate(circuit: Circuit, step_s: float, stop_s: float, *, be_substeps: int = BE_SUBSTEPS,
             cancel: Optional[Callable[[], bool]] = None,
             progress: Optional[Callable[[float], None]] = None,
             check_every_steps: int = 1000, record_line_waves: bool = False) -> TransientResult:
    """Transient of ``circuit`` from t = 0 to ``stop_s`` at the fixed step ``step_s`` (both in s).

    ``be_substeps``: backward-Euler sub-steps after each jump (default :data:`BE_SUBSTEPS`; 0 =
    pure trapezoidal, for verification). Every ``check_every_steps`` grid steps ``cancel()`` is
    called (True raises :class:`coppernicus.engine.solve.Cancelled`) and ``progress(fraction)``
    gets the fraction of steps done (1.0 at the end). Raises :class:`CircuitError` naming the
    element when the initial operating point cannot be solved (or a Newton Jacobian is singular,
    with the time), :class:`ConvergenceError` (a :class:`CircuitError`) naming the time, the nodes
    and the nonlinear elements when Newton–Raphson does not converge within
    :data:`NEWTON_MAX_ITERATIONS`, and ``ValueError`` naming the element when a device cannot run at
    ``step_s`` (``Device.prepare``: a line shorter than h). ``record_line_waves`` (task 2.2, off by
    default) keeps the lines' waves at every solve in ``TransientResult.line_waves`` (8 bytes per
    wave and solve; the run's waveforms are unchanged)."""
    h, stop = float(step_s), float(stop_s)
    if not (math.isfinite(h) and h > 0):
        raise ValueError(f"step_s must be a finite value > 0, got {step_s!r}")
    if not (math.isfinite(stop) and stop >= h):
        raise ValueError(f"stop_s must be finite and >= step_s, got {stop_s!r}")
    if int(be_substeps) != be_substeps or be_substeps < 0:
        raise ValueError(f"be_substeps must be an integer >= 0, got {be_substeps!r}")
    if int(check_every_steps) != check_every_steps or check_every_steps < 1:
        raise ValueError(f"check_every_steps must be an integer >= 1, got {check_every_steps!r}")
    m = int(be_substeps)
    n_steps = int(math.ceil(stop / h - 1e-9))
    end = n_steps * h

    devices, n = _compile(circuit)
    for d in devices:
        d.prepare(h)
    nonlinear = [d for d in devices if d.nonlinear]
    newton = _Newton(nonlinear, n, circuit) if nonlinear else None   # linear circuits: no Newton
    excitations: List[Excitation] = []
    readers = []                                       # (device, its first and last excitation + 1)
    for d in devices:
        own = d.excitations()
        if d.reads_excitations and own:
            readers.append((d, len(excitations), len(excitations) + len(own)))
        excitations.extend(own)
    b_src = _excitation_matrix(excitations, n)

    # ---- value jumps and the step plan
    early = -GRID_TOL * h                          # a jump this close before t = 0 is taken at t = 0
    owned = [(t, j) for j, x in enumerate(excitations) for t in x.wave.jumps_s(end, early)]
    owned += [(t, None) for d in devices for t in d.jumps_s(end, early) if early <= t < end]
    jumps = tuple(sorted({max(t, 0.0) for t, _ in owned}))   # one just below 0 is taken at 0
    plan = _plan(owned, excitations, h, n_steps, m)
    s_all = None
    if excitations:
        s_all = np.stack([x.wave.at(plan.times) for x in excitations], axis=1)
        for (point, j), value in plan.overrides.items():
            if point >= 0:
                s_all[point, j] = value

    # ---- initial operating point
    _check_operating_point(circuit, devices)
    a_dc, b_dc = Triplets(), np.zeros(n)
    for d in devices:
        d.stamp_dc(a_dc, b_dc)
    s0 = np.zeros(len(excitations))
    if excitations:
        s0 = np.array([float(x.wave.at(np.array([0.0]))[0]) for x in excitations])
        for (point, j), value in plan.overrides.items():
            if point < 0:                                  # a jump taken at t = 0: value before it
                s0[j] = value
        b_dc += b_src @ s0
    for d, lo, hi in readers:
        d.sampled(s0[lo:hi])
    if newton is None:
        x = _factor(a_dc.matrix(n), "the initial operating point").solve(b_dc)
        n_fact = 1
    else:                                                  # factorizations counted by the Newton loop
        x = newton.solve("dc", a_dc.matrix(n), b_dc, np.zeros(n), 0.0, None, "the initial operating point")
        n_fact = 0
    hooked = [d for d in devices if d.has_step_hooks]
    for d in hooked:
        d.commit(x, 0.0, True)
    wave_rec = []                                      # (device, its first column) when recording
    wave_cols: List[str] = []
    wave_delays: List[np.ndarray] = []
    if record_line_waves:
        for d in devices:
            names, delays = d.wave_columns()
            if names:
                wave_rec.append((d, len(wave_cols), len(wave_cols) + len(names)))
                wave_cols.extend(names)
                wave_delays.append(np.asarray(delays, dtype=float))
    waves = np.empty((len(plan.times) + 1, len(wave_cols))) if wave_rec else None
    for d, lo, hi in wave_rec:
        waves[0, lo:hi] = d.last_wave()

    # ---- step matrices, each factorized once (with nonlinear devices: kept as matrices, the Newton
    # loop factorizes A_k + G(x) per distinct Jacobian)
    def system(kind: StepKind):
        a, hist = Triplets(), Triplets()
        for d in devices:
            d.stamp(kind, a, hist)
        if newton is not None:
            return a.matrix(n), hist.matrix(n), kind
        return (_factor(a.matrix(n), f"the {kind.method} step matrix (dt = {kind.dt_s:.6g} s)"),
                hist.matrix(n), kind)

    n_base = 3 if m > 0 else 1                          # kinds before the split pieces (_plan)
    systems = {}
    for kid in sorted(k for k in set(plan.kinds.tolist()) if k < n_base):
        systems[kid] = system(plan.step_kinds[kid])
        n_fact += newton is None
    pieces: "OrderedDict[int, tuple]" = OrderedDict()      # split-piece matrices, LRU

    # ---- recorded quantities
    probes = [p for p in circuit.probes]
    node_pos = {name: i for i, name in enumerate(circuit.nodes)}
    rec_names: List[Tuple[str, str]] = []
    rec_idx: List[int] = []
    for p in dict.fromkeys(probes):
        if p != GROUND:
            rec_names.append(("v", p))
            rec_idx.append(node_pos[p])
    for d in devices:
        for name, k in d.recorded_currents().items():
            rec_names.append(("i", name))
            rec_idx.append(k)
    rec_idx_arr = np.array(rec_idx, dtype=np.int64)
    rec = np.empty((len(rec_idx), n_steps + 1))
    rec[:, 0] = x[rec_idx_arr]

    # ---- the step loop
    k = 0
    for p, (kid, t, on_grid) in enumerate(zip(plan.kinds.tolist(), plan.times.tolist(),
                                              plan.on_grid.tolist())):
        if kid < n_base:
            op, hist, kind = systems[kid]
        elif kid in pieces:
            pieces.move_to_end(kid)
            op, hist, kind = pieces[kid]
        else:
            op, hist, kind = pieces[kid] = system(plan.step_kinds[kid])
            n_fact += newton is None
            if len(pieces) > PIECE_CACHE:
                pieces.popitem(last=False)
        b = _matvec(hist, x)                               # hist @ x, b_src @ s: SciPy's kernel, bit for bit
        if s_all is not None:
            b += _matvec(b_src, s_all[p])
        for d, lo, hi in readers:
            d.sampled(s_all[p, lo:hi])
        for d in hooked:                                   # once per solve, before any iteration
            d.rhs(b, t, kind)
        if newton is None:
            x = op.solve(b)
        else:
            x = newton.solve(kid, op, b, x, t, kind, f"the {kind.method} solve over dt = {kind.dt_s:.6g} s")
        for d in hooked:                                   # once per accepted solve
            d.commit(x, t, on_grid)
        if waves is not None:
            for d, lo, hi in wave_rec:
                waves[p + 1, lo:hi] = d.last_wave()
        if on_grid:
            k += 1
            rec[:, k] = x[rec_idx_arr]
            if k % check_every_steps == 0:
                if cancel is not None and cancel():
                    raise Cancelled(f"transient cancelled at t = {k * h:.6g} s")
                if progress is not None:
                    progress(k / n_steps)
    if progress is not None and n_steps % check_every_steps != 0:
        progress(1.0)

    # ---- result
    times = np.arange(n_steps + 1) * h
    volts = {p: (np.zeros(n_steps + 1) if p == GROUND else None) for p in probes}
    currents: Dict[str, np.ndarray] = {}
    for row, (what, name) in enumerate(rec_names):
        if what == "v":
            volts[name] = rec[row]
        else:
            currents[name] = rec[row]
    exc_of = {(x_.name, id(x_.wave)): j for j, x_ in enumerate(excitations)}
    for d in devices:
        for name, wave in d.imposed_currents().items():
            values = wave.at(times)                        # as sampled for the recorded solves
            for kk, j, v in plan.grid_values:
                if j == exc_of.get((name, id(wave))):
                    values[kk] = v
            currents[name] = values
    assumptions = [
        "initial state: the DC operating point at t = 0 (capacitors open, inductors short, every "
        "source at its t = 0 value; at a jump the value before it)",
        f"integration: trapezoidal at the fixed step h = {h:.6g} s; each value jump of a source or "
        f"of a table conductance's k(t) starts "
        f"{m} backward-Euler sub-steps of h/{m} at the sub-step that holds it, and trapezoidal "
        f"sub-steps of h/{m} fill the rest of the intervals those touch ({plan.be_intervals} "
        f"interval(s)); slope changes (ramp corners, PWL points) are integrated by the trapezoidal "
        f"rule, undamped, at the grid times" if m > 0 else
        f"integration: trapezoidal at the fixed step h = {h:.6g} s, backward-Euler damping off",
        "source waveforms (and table conductances' k(t)) sampled at the solve times; ideal jumps are "
        "left-continuous; a jump within 1e-9·h of a grid or sub-step time is taken at that time (the "
        f"value before it is sampled there); {plan.inside} jump(s) between sub-step times enter the "
        "sub-step holding them as the waveform's mean over it (exact for a source's linear pieces)",
    ]
    if plan.split:
        n_extra = len(set(plan.kinds.tolist()) - {0, 1, 2})
        assumptions.append(
            f"{plan.split} jump(s) fall inside the last sub-step before a grid time: that sub-step is "
            "split at the jump (trapezoidal before it, or BE when an earlier jump's sub-steps cover "
            "it; BE after), so the recorded sample is an ordinary solve; "
            f"{n_extra} distinct piece matrices")
    if plan.start_jumps:
        assumptions.append(f"{plan.start_jumps} jump(s) within {GRID_TOL:g}·h before t = 0 taken at "
                           "t = 0 (the operating point uses the value before the jump)")
    given = [ic for d in devices for ic in d.initial_conditions()]
    if given:
        assumptions.append(f"initial conditions used as given: {', '.join(given)}")
    if newton is not None:
        n_fact += newton.n_fact
        assumptions.append(
            f"nonlinear elements solved by Newton-Raphson at every solve (the operating point "
            f"included, from 0 V; each step from the previous solution): converged when no node "
            f"voltage changed by more than {NEWTON_UPDATE_TOL_V:g} V in the last iteration and each "
            f"nonlinear element's current at the new iterate is within {NEWTON_ABS_TOL_A:g} A + "
            f"{NEWTON_REL_TOL:g}·|current| of its linearization (the KCL residual it leaves); an "
            f"iteration that would move a nonlinear element's voltage by more than "
            f"{NEWTON_VOLTAGE_LIMIT_V:g} V is shortened to that (the whole update scaled) and never "
            f"counts as converged; a step is halved (at most {NEWTON_BACKTRACK_HALVINGS} times, then "
            f"taken) while the Newton correction its residual would cause exceeds (1 - α/2) times its "
            f"own, in node volts ({newton.halvings} halvings in the run); at most "
            f"{NEWTON_MAX_ITERATIONS} iterations per solve, else an error; {newton.iterations} "
            f"iterations in all, at most {newton.max_iterations} in one solve; a Jacobian is "
            f"factorized only when the nonlinear conductances change ({newton.n_fact} factorizations); "
            f"convergence is not proven for piecewise-linear tables: a table with no solution in the "
            f"circuit or a non-monotonic one can still fail")
    for d in devices:
        assumptions.extend(d.assumptions())
    warnings = [w for d in devices for w in d.warnings()]
    if given:
        warnings.append("initial conditions given: the start is not damped by backward Euler, so a "
                        "mode with h/τ > 2 they excite alternates in sign as it decays (trapezoidal "
                        "ringing); a smaller h, or a start from the operating point, avoids it")
    if end > stop * (1 + 1e-12):
        warnings.append(f"stop_s {stop:.6g} s is not a multiple of h: the run ends at {end:.6g} s")
    if m == 0:
        warnings.append("backward-Euler damping disabled (be_substeps = 0): trapezoidal ringing "
                        "after discontinuities is not damped, and a jump between grid times is "
                        "applied at the next grid time")
    for x_, used0 in zip(excitations, s0):
        before = float(x_.wave.at(np.array([-h]))[0])
        if before != used0:
            warnings.append(f"{x_.what} {x_.name!r} changes before t = 0 (its value at -h differs from "
                            f"its t = 0 value): the run starts from the DC operating point at its "
                            f"t = 0 value as if it had been constant before; a ramp in progress at "
                            f"t = 0 is a slope corner there, undamped")
    return TransientResult(
        times_s=times, node_voltages_v=volts, source_currents_a=currents, step_s=h, end_s=end,
        be_substeps=m, be_intervals=plan.be_intervals, jumps_s=jumps, n_factorizations=n_fact,
        n_solves=len(plan.times), assumptions=assumptions, warnings=warnings,
        newton_iterations=newton.iterations if newton else 0,
        newton_max_iterations=newton.max_iterations if newton else 0,
        table_extrapolation=tuple(e for d in devices for e in d.extrapolations()),
        line_waves=None if waves is None else LineWaves(
            np.concatenate([[0.0], plan.times]), waves, tuple(wave_cols), np.concatenate(wave_delays)))


def linearized_matrices(circuit: Circuit, at_v=None) -> Tuple[sp.csr_matrix, sp.csr_matrix, List[str]]:
    """The circuit linearized as ``C·dx/dt + G·x = 0`` (task 2.2: its generalized eigenvalues give the
    circuit's time constants, ``solve.py``): ``G`` and ``C`` (n × n, sparse) over ``unknowns``, the
    node voltages in the circuit's node order then each device's branch currents (named).

    They are the backward-Euler step matrix taken apart, A(dt) = G + C/dt: every stamp entry of an
    element is either independent of dt (G) or proportional to 1/dt (C), told apart exactly by
    stamping at dt = 1 s and dt = 2 s (an entry that is neither raises CircuitError). Sources are
    off: a voltage source is a short (its row kept), a current source open. A line enters as its
    Branin rows without history, so each port is its Z0 to ground (its own companion; its delay is
    not seen). A nonlinear device enters linearized at ``at_v`` (node voltages in V: a sequence in
    node order, or a mapping by node name with absent nodes at 0 V; None: the operating point at
    t = 0, solved as ``simulate`` does, with the sources at their t = 0 values), its k(t) at t = 0."""
    devices, n = _compile(circuit)
    stamped = []
    for dt in (1.0, 2.0):
        a, hist = Triplets(), Triplets()
        for d in devices:
            d.stamp(StepKind("be", dt), a, hist)
        if a._r:
            stamped.append([np.concatenate(x) for x in (a._r, a._c, a._v)])
        else:
            stamped.append([np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64), np.empty(0)])
    (r, c, v1), (r2, c2, v2) = stamped
    if not (np.array_equal(r, r2) and np.array_equal(c, c2)):
        raise CircuitError("internal error: a device's stamp pattern depends on the step")
    fixed = v1 == v2
    scaled = ~fixed & (v2 == v1 / 2.0)                     # c/dt at dt = 1 and 2: exact halves
    if not np.all(fixed | scaled):
        raise CircuitError("an element's step-matrix entry is neither constant nor proportional to 1/dt: "
                           "it cannot be written as G + C/dt")
    keep = (r >= 0) & (c >= 0)
    g_r, g_c, g_v = [r[keep & fixed]], [c[keep & fixed]], [v1[keep & fixed]]
    nonlinear = [d for d in devices if d.nonlinear]
    if nonlinear:
        x = _linearization_point(circuit, devices, n, at_v)
        for d in nonlinear:
            pr, pc = (np.asarray(z, dtype=np.int64) for z in d.jacobian_pattern())
            jac = np.zeros(len(pr))
            d.linearize(x, 0.0, None, jac)
            ok = (pr >= 0) & (pc >= 0)
            g_r.append(pr[ok])
            g_c.append(pc[ok])
            g_v.append(jac[ok])
    g = sp.coo_matrix((np.concatenate(g_v), (np.concatenate(g_r), np.concatenate(g_c))), shape=(n, n)).tocsr()
    cm = sp.coo_matrix((v1[keep & scaled], (r[keep & scaled], c[keep & scaled])), shape=(n, n)).tocsr()
    unknowns = list(circuit.nodes) + [name for d in devices for name in d.branch_names()]
    return g, cm, unknowns


def operating_point(circuit: Circuit) -> Dict[str, float]:
    """The node voltages (V) of the DC operating point at t = 0, as :func:`simulate` starts from: capacitors
    open, inductors and lines as shorts, sources and k(t) at their t = 0 values. Raises CircuitError when a
    node has no path at DC."""
    devices, n = _compile(circuit)
    x = _linearization_point(circuit, devices, n, None)
    return {GROUND: 0.0, **{nm: float(v) for nm, v in zip(circuit.nodes, x)}}


def _linearization_point(circuit: Circuit, devices: Sequence[Device], n: int, at_v) -> np.ndarray:
    """The unknowns at which :func:`linearized_matrices` linearizes the nonlinear devices: the given
    node voltages (branch currents 0), or the operating point at t = 0. The excitations are sampled
    at t = 0 and handed to the devices that read them (a table's k(t)) either way."""
    excitations: List[Excitation] = []
    readers = []
    for d in devices:
        own = d.excitations()
        if d.reads_excitations and own:
            readers.append((d, len(excitations), len(excitations) + len(own)))
        excitations.extend(own)
    s0 = np.array([float(x_.wave.at(np.array([0.0]))[0]) for x_ in excitations])
    for d, lo, hi in readers:
        d.sampled(s0[lo:hi])
    nodes = list(circuit.nodes)
    if at_v is not None:
        x = np.zeros(n)
        if isinstance(at_v, dict):
            unknown = sorted(set(at_v) - set(nodes) - {GROUND})
            if unknown:
                raise CircuitError(f"at_v names node(s) not in the circuit: {_listed(unknown)}")
            pos = {nm: i for i, nm in enumerate(nodes)}
            for nm, val in at_v.items():
                if nm != GROUND:
                    x[pos[nm]] = float(val)
        else:
            vals = np.asarray(at_v, dtype=float)
            if vals.shape != (len(nodes),):
                raise CircuitError(f"at_v must give one voltage per node ({len(nodes)}), got shape "
                                   f"{vals.shape}")
            x[:len(nodes)] = vals
        return x
    _check_operating_point(circuit, devices)
    a_dc, b_dc = Triplets(), np.zeros(n)
    for d in devices:
        d.stamp_dc(a_dc, b_dc)
    if excitations:
        b_dc += _excitation_matrix(excitations, n) @ s0
    nonlinear = [d for d in devices if d.nonlinear]
    if not nonlinear:
        return _factor(a_dc.matrix(n), "the initial operating point").solve(b_dc)
    newton = _Newton(nonlinear, n, circuit)
    return newton.solve("dc", a_dc.matrix(n), b_dc, np.zeros(n), 0.0, None, "the initial operating point")


# ---------------------------------------------------------------------------------------- helpers

def _compile(circuit: Circuit) -> Tuple[List[Device], int]:
    """One device per element type (in first-appearance order), bound to the unknown layout:
    nodes in declaration order, then each device's branches."""
    groups: Dict[type, List[object]] = {}
    for e in circuit.elements:
        groups.setdefault(type(e), []).append(e)
    node_pos = {name: i for i, name in enumerate(circuit.nodes)}
    node_pos[GROUND] = -1

    def node_index(names: Sequence[str]) -> np.ndarray:
        return np.array([node_pos[nm] for nm in names], dtype=np.int64)

    devices: List[Device] = []
    nxt = len(circuit.nodes)
    for etype, elements in groups.items():
        cls = _DEVICES.get(etype)
        if cls is None:
            raise CircuitError(f"no transient device is registered for {etype.__name__} (element "
                               f"{elements[0].name!r}): import the module that registers it")
        d = cls(elements)
        d.bind(node_index, nxt)
        nxt += d.n_branches
        devices.append(d)
    if nxt == 0:
        raise CircuitError("the circuit has no unknowns (no node other than ground)")
    return devices, nxt


def _excitation_matrix(excitations: List[Excitation], n: int) -> sp.csr_matrix:
    rows, cols, vals = [], [], []
    for j, x in enumerate(excitations):
        keep = x.rows >= 0
        rows.append(x.rows[keep])
        cols.append(np.full(int(keep.sum()), j))
        vals.append(x.coeffs[keep])
    if not excitations:
        return sp.csr_matrix((n, 0))
    return sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                         shape=(n, len(excitations))).tocsr()


@dataclass
class _Plan:
    """The solves of a run: ``times`` (s), ``kinds`` (indices into ``step_kinds``: 0 trapezoidal at
    h, 1 BE and 2 trapezoidal at h/m, then the pieces of split sub-steps), ``on_grid``; source
    ``overrides`` {(solve index, −1 = the operating point; excitation index): value};
    ``grid_values`` [(grid index k, excitation index, value)]: the source values the recorded
    samples used where they are not ``at(k·h)``; ``be_intervals`` grid intervals sub-stepped;
    ``inside`` source jumps entering their sub-step as its mean; ``split`` jumps a sub-step was split
    at; ``start_jumps`` jumps within the tolerance before t = 0, taken at t = 0."""

    times: np.ndarray
    kinds: np.ndarray
    on_grid: np.ndarray
    step_kinds: List[StepKind]
    overrides: Dict[Tuple[int, int], float]
    grid_values: List[Tuple[int, int, float]]
    be_intervals: int
    inside: int
    split: int
    start_jumps: int


def _plan(owned: Sequence[Tuple[float, Optional[int]]], excitations: Sequence[Excitation], h: float,
          n_steps: int, m: int) -> _Plan:
    """Place every value jump (module docstring, "Backward-Euler policy").

    Times live on the sub-grid T(i) = (i // M + (i % M)/M)·h, M = max(m, 1) (grid times are k·h
    exactly). A jump within GRID_TOL·h (+ 4 ulp of its time) of a sub-grid time T(i), on either
    side (t = 0 included), is taken at T(i): the solve at T(i) samples the value before the jump
    (``at(t_j)``, left-continuous) whatever the float rounding, and BE starts with sub-step i.
    Otherwise the jump lies inside sub-step i (T(i) < t_j < T(i+1)) and BE starts with it:

    * when T(i+1) is not a grid time, the sub-step samples the source's mean over it instead of
      its end value, so the jump acts for the right part of the sub-step;
    * when T(i+1) is a grid time (its solve is a recorded sample), the sub-step is split at the
      jump times inside it: trapezoidal up to the first (BE if an earlier jump's sub-steps cover
      it), BE after each, every piece a matrix of its own length; the recorded sample is an
      ordinary BE solve with the source's value at T(i+1).

    M BE sub-steps follow from the jump's; the intervals they touch are sub-stepped, their other
    sub-steps trapezoidal at h/M. Jumps a device lists (owner None) are placed the same way but
    never sampled here (no mean, no override): the device samples its own values."""
    mm = max(m, 1)
    dt = h / mm

    def sub_time(i):
        i = np.asarray(i)
        return (i // mm + (i % mm) / mm) * h

    n_sub = n_steps * mm
    be_sub = np.zeros(n_sub, dtype=bool)
    snapped: List[Tuple[int, Optional[int], float]] = []
    inside: List[Tuple[int, Optional[int]]] = []
    cuts: Dict[int, List[float]] = {}
    first_be: Dict[int, bool] = {}
    start_jumps = 0
    for t_j, owner in sorted(owned, key=lambda o: o[0]):
        tol = GRID_TOL * h + 4 * float(np.spacing(t_j))
        if not -tol <= t_j < n_steps * h:
            continue
        i = max(int(round(t_j / dt)), 0)
        if abs(t_j - float(sub_time(i))) <= tol:
            snapped.append((i, owner, t_j))
            start_jumps += t_j < 0
        else:
            i = int(math.floor(t_j / dt))
            while i > 0 and float(sub_time(i)) > t_j:
                i -= 1
            while float(sub_time(i + 1)) <= t_j:
                i += 1
            if m == 0:
                continue
            if (i + 1) % mm == 0:
                first_be.setdefault(i, bool(be_sub[i]))
                cuts.setdefault(i, []).append(t_j)
            else:
                inside.append((i, owner))
        if m > 0 and i < n_sub:
            be_sub[i:i + mm] = True

    # one solve per grid interval, or per sub-step in a sub-stepped interval
    sub = be_sub.reshape(n_steps, mm).any(axis=1) if m > 0 else np.zeros(n_steps, dtype=bool)
    counts = np.where(sub, mm, 1)
    k_of = np.repeat(np.arange(n_steps), counts)
    offset = np.arange(int(counts.sum())) - np.repeat(np.cumsum(counts) - counts, counts)
    in_sub = np.repeat(sub, counts)
    end_sub = np.where(in_sub, k_of * mm + offset + 1, (k_of + 1) * mm)
    kinds = np.where(in_sub, np.where(be_sub[end_sub - 1], 1, 2), 0)
    step_kinds = [StepKind("trap", h)] + ([StepKind("be", dt), StepKind("trap", dt)] if m > 0 else [])
    kind_ids = {(k.method, k.dt_s): q for q, k in enumerate(step_kinds)}

    def kind_id(method: str, length: float) -> int:
        return kind_ids.setdefault((method, length), len(kind_ids))

    def point(i: int) -> Optional[int]:              # the base solve ending at sub-grid time i
        if i == 0:
            return -1
        p = int(np.searchsorted(end_sub, i))
        return p if p < len(end_sub) and end_sub[p] == i else None

    # split the sub-steps ending on a grid time at the jumps inside them
    ins_pos: List[int] = []
    ins_time: List[float] = []
    ins_kind: List[int] = []
    n_split = 0
    for i in sorted(cuts):
        p = point(i + 1)
        times_in = sorted(set(cuts[i]))
        n_split += len(times_in)
        edges = [float(sub_time(i))] + times_in + [float(sub_time(i + 1))]
        for q, (a, b) in enumerate(zip(edges, edges[1:])):
            method = "be" if (q > 0 or first_be[i]) else "trap"
            kid = kind_id(method, b - a)
            if q < len(times_in):
                ins_pos.append(p)
                ins_time.append(b)
                ins_kind.append(kid)
            else:
                kinds[p] = kid
    for (method, length), q in kind_ids.items():
        if q >= len(step_kinds):
            step_kinds.append(StepKind(method, length))
    ins = np.array(ins_pos, dtype=np.int64)

    def final(p: int) -> int:                          # base solve index -> index after insertion
        return p if p < 0 else p + int(np.searchsorted(ins, p, side="right"))

    plan = _Plan(
        times=np.insert(sub_time(end_sub).astype(float), ins, ins_time),
        kinds=np.insert(kinds, ins, ins_kind),
        on_grid=np.insert(end_sub % mm == 0, ins, False),
        step_kinds=step_kinds, overrides={}, grid_values=[], be_intervals=int(sub.sum()),
        inside=len({(i, owner) for i, owner in inside if owner is not None}), split=n_split,
        start_jumps=start_jumps)
    for i, owner, t_j in snapped:
        p = point(i)
        if owner is not None and p is not None:
            value = float(excitations[owner].wave.at(np.array([t_j]))[0])
            plan.overrides[(final(p), owner)] = value
            if i % mm == 0:
                plan.grid_values.append((i // mm, owner, value))
    by_exc: Dict[int, List[float]] = {}
    for t_j, owner in owned:
        if owner is not None:
            by_exc.setdefault(owner, []).append(t_j)
    for i, owner in dict.fromkeys(inside):
        p = point(i + 1)
        if owner is not None and p is not None:
            a, b = float(sub_time(i)), float(sub_time(i + 1))
            plan.overrides[(final(p), owner)] = _mean(excitations[owner].wave, a, b, by_exc[owner])
    return plan


def _mean(wave: Waveform, a: float, b: float, jumps: Sequence[float]) -> float:
    """Mean of ``wave`` over (a, b], cut at its jumps inside: per piece the trapezoid of its right
    limit at the start and its (left-continuous) value at the end. Exact when each piece is linear;
    a slope corner inside a piece (a PWL point, a ramp's end) is not cut: the mean is then off by
    O(dt·Δslope) (at most Δslope·dt/8 for one corner), the sub-step's integral by O(dt²·Δslope)."""
    pts = [a] + sorted(t for t in set(jumps) if a < t < b) + [b]
    total = 0.0
    for p, q in zip(pts, pts[1:]):
        lv, rv = wave.at(np.array([np.nextafter(p, np.inf), q]))
        total += (q - p) * (lv + rv) / 2.0
    return total / (b - a)


def _factor(a: sp.csr_matrix, what: str):
    try:
        return splu(a.tocsc())
    except RuntimeError as exc:                           # SuperLU: "Factor is exactly singular"
        raise CircuitError(f"{what} is singular ({exc}): check for loops of voltage sources and "
                           f"for nodes held only by current sources") from exc


class _Newton:
    """Newton–Raphson at every solve of a run with nonlinear devices (module docstring, "Nonlinear
    devices"): the Jacobian ``A_k + G(x)`` (``G`` the devices' conductances at the iterate, at their
    fixed pattern) is factorized only when ``G`` changes, the factorizations kept in an LRU keyed by
    the step kind and the bytes of ``G``."""

    def __init__(self, devices: Sequence[Device], n: int, circuit: Circuit) -> None:
        self.devices = list(devices)
        self.n, self.nodes = n, list(circuit.nodes)
        rows, cols, self.slices, start = [], [], [], 0
        for d in self.devices:
            r, c = d.jacobian_pattern()
            rows.append(np.asarray(r, dtype=np.int64))
            cols.append(np.asarray(c, dtype=np.int64))
            self.slices.append(slice(start, start + len(rows[-1])))
            start += len(rows[-1])
        r, c = np.concatenate(rows), np.concatenate(cols)
        self.keep = (r >= 0) & (c >= 0)
        self.rows, self.cols = r[self.keep], c[self.keep]
        self.all_kept = bool(self.keep.all())
        self._rows_seen: List[Optional[np.ndarray]] = [None] * len(self.devices)
        self._keep_seen: List[tuple] = [(None, None)] * len(self.devices)
        self._one = self.devices[0] if len(self.devices) == 1 else None
        self.jac = np.zeros(start)
        self.lus: "OrderedDict[tuple, object]" = OrderedDict()
        self.n_fact = 0
        self.iterations = 0
        self.max_iterations = 0
        self.halvings = 0

    def _kept(self, j: int, rows: np.ndarray):
        """(``rows >= 0`` or None when all are kept, the kept rows) of device ``j``, remembered
        while the device returns the same rows array."""
        if rows is not self._rows_seen[j]:
            keep = rows >= 0
            self._rows_seen[j] = rows
            self._keep_seen[j] = (None, rows) if keep.all() else (keep, rows[keep])
        return self._keep_seen[j]

    def _linearize(self, evs, t_s, kind):
        """The devices' Norton currents (to subtract from the right-hand side) and conductances, from
        their evaluations ``evs`` at the iterate. The currents are accumulated in the devices' order
        and, within a device, in its rows' order, from 0: ``np.bincount`` adds exactly as the former
        ``np.add.at`` into zeros did."""
        g = self.jac if self.all_kept else None
        if self._one is not None:                          # one nonlinear device type: no lists
            rows, i_eq = self._one.linearize_ev(evs[0], t_s, kind, self.jac)
            keep, kept = self._kept(0, rows)
            b_nl = np.bincount(kept, weights=i_eq if keep is None else i_eq[keep], minlength=self.n)
            return b_nl, (self.jac[self.keep] if g is None else g)
        rows_all, vals_all = [], []
        for j, (d, sl, ev) in enumerate(zip(self.devices, self.slices, evs)):
            rows, i_eq = d.linearize_ev(ev, t_s, kind, self.jac[sl])
            keep, kept = self._kept(j, rows)
            rows_all.append(kept)
            vals_all.append(i_eq if keep is None else i_eq[keep])
        b_nl = np.bincount(np.concatenate(rows_all), weights=np.concatenate(vals_all), minlength=self.n)
        return b_nl, (self.jac[self.keep] if g is None else g)

    def _evaluate(self, x, t_s, kind) -> list:
        if self._one is not None:
            return [self._one.evaluate(x, t_s, kind)]
        return [d.evaluate(x, t_s, kind) for d in self.devices]

    def _lu(self, key, a, g, t_s, what):
        tag = (key, g.tobytes())
        lu = self.lus.get(tag)
        if lu is not None:
            self.lus.move_to_end(tag)
            return lu
        jac = (a + sp.csr_matrix((g, (self.rows, self.cols)), shape=a.shape)).tocsc()
        try:
            lu = splu(jac)
        except RuntimeError as exc:
            empty = np.flatnonzero(np.asarray(abs(jac).sum(axis=1)).ravel()[:len(self.nodes)] == 0.0)
            names = [self.nodes[i] for i in empty]
            raise CircuitError(
                f"the Jacobian of {what} at t = {t_s:.6g} s is singular ({exc})"
                + (f": node(s) {_listed(names)} have no conductance at this iterate" if names else "")
                + f"; nonlinear elements: {_listed(self._elements_at(set(names)))}. A table with zero "
                f"slope where it operates (or k(t) = 0) conducts nothing there: give the node another "
                f"path, or check the table") from exc
        self.n_fact += 1
        self.lus[tag] = lu
        if len(self.lus) > NEWTON_LU_CACHE:
            self.lus.popitem(last=False)
        return lu

    def _elements_at(self, nodes: set) -> List[str]:
        """Nonlinear elements with a terminal among ``nodes`` (all of them when ``nodes`` is empty)."""
        return [e.name for d in self.devices for e in d.elements
                if not nodes or nodes.intersection(e.terminals())]

    def _residual(self, a, b, x, evs, t_s, kind) -> np.ndarray:
        """F(x) = A·x + N(x) − b, every row (KCL rows in A, branch rows in V); N from the devices'
        evaluations ``evs`` at ``x``, added onto A·x − b row by row in the devices' order."""
        f = _matvec(a, x)
        f -= b
        for j, (d, ev) in enumerate(zip(self.devices, evs)):
            rows, cur = d.currents_ev(ev, t_s, kind)
            keep, kept = self._kept(j, rows)
            np.add.at(f, kept, cur if keep is None else cur[keep])
        return f

    def _mismatch_ok(self, evs, evs_lin, t_s, kind) -> bool:
        """The residual half of the convergence test (the update half is checked by the caller)."""
        for d, ev, ev_lin in zip(self.devices, evs, evs_lin):
            err, scale = d.mismatch_ev(ev, ev_lin, t_s, kind)
            if not (err <= NEWTON_ABS_TOL_A + NEWTON_REL_TOL * scale).all():
                return False
        return True

    def solve(self, key, a: sp.csr_matrix, b: np.ndarray, x0: np.ndarray, t_s: float,
              kind: Optional[StepKind], what: str) -> np.ndarray:
        """Solve ``A·x + N(x) = b`` from the iterate ``x0`` (the last accepted solution). Each
        iteration solves the companion system (A + G)·x' = b − i_eq; a full step (α = 1) that meets
        both tolerances is the solution; otherwise the step α·(x' − x) taken has α at most the voltage
        limit's, halved while the Newton correction its residual would cause (with this iteration's
        factorization) is not below (1 − α/2) times the step's, at most NEWTON_BACKTRACK_HALVINGS
        times (the last, shortest step is then taken). Trial points only evaluate the devices'
        currents and reuse the factorization: nothing is factorized or committed for them. Each
        iterate is evaluated once by every device (``Device.evaluate``) and that evaluation serves
        its linearization, its residual and the convergence test (task 2.2)."""
        nn = len(self.nodes)
        x = x0
        evs = self._evaluate(x, t_s, kind)
        limit = NEWTON_VOLTAGE_LIMIT_V
        for it in range(1, NEWTON_MAX_ITERATIONS + 1):
            b_nl, g = self._linearize(evs, t_s, kind)
            lu = self._lu(key, a, g, t_s, what)
            x_full = lu.solve(b - b_nl)
            dx = x_full - x
            if self._one is not None:
                change = float(_max0(self._one.control_change(dx)))
            else:                                          # max over the devices, as max() of them
                change = max((float(_max0(d.control_change(dx))) for d in self.devices),
                             default=0.0)
            alpha = 1.0 if change <= limit else limit / change
            dxn = dx[:nn]
            upd = float(_max0(np.abs(dxn)))
            evs_trial = None
            if alpha == 1.0:
                evs_trial = self._evaluate(x_full, t_s, kind)
                if upd <= NEWTON_UPDATE_TOL_V and self._mismatch_ok(evs_trial, evs, t_s, kind):
                    self.iterations += it
                    self.max_iterations = max(self.max_iterations, it)
                    return x_full
            trial = x_full if alpha == 1.0 else x + alpha * dx
            if upd > NEWTON_UPDATE_TOL_V:                  # else: noise, take it
                size = math.sqrt(float(dxn.dot(dxn)))      # np.linalg.norm of a 1-D array, as before
                for _ in range(NEWTON_BACKTRACK_HALVINGS):
                    if evs_trial is None:
                        evs_trial = self._evaluate(trial, t_s, kind)
                    # the correction the trial's residual would cause, with this iteration's Jacobian
                    again = lu.solve(-self._residual(a, b, trial, evs_trial, t_s, kind))[:nn]
                    if math.sqrt(float(again.dot(again))) <= (1.0 - alpha / 2.0) * size:
                        break
                    alpha /= 2.0
                    trial = x + alpha * dx
                    evs_trial = None
                    self.halvings += 1
            last = (x_full, x)
            x = trial
            evs = evs_trial if evs_trial is not None else self._evaluate(x, t_s, kind)
        raise ConvergenceError(self._not_converged(*last, t_s, kind, what))

    def _not_converged(self, x_full, x_lin, t_s, kind, what) -> str:
        nn = len(self.nodes)
        upd = np.abs(x_full[:nn] - x_lin[:nn])
        moving = [i for i in np.argsort(-upd) if upd[i] > NEWTON_UPDATE_TOL_V][:5]
        parts = [f"{self.nodes[i]!r} (last full Newton update {upd[i]:.3g} V)" for i in moving]
        bad = []
        for d in self.devices:
            err, scale = d.mismatch(x_full, x_lin, t_s, kind)
            for e, er, sc in zip(d.elements, err, scale):
                if er > NEWTON_ABS_TOL_A + NEWTON_REL_TOL * sc:
                    bad.append(f"{e.name!r} (current off its linearization by {er:.3g} A; nodes "
                               f"{', '.join(repr(t) for t in e.terminals())})")
        return (f"Newton-Raphson did not converge at t = {t_s:.6g} s ({what}) after "
                f"{NEWTON_MAX_ITERATIONS} iterations: nodes still moving: {', '.join(parts) or 'none'}; "
                f"nonlinear elements not converged: {', '.join(bad[:10]) or 'none'}. The iteration "
                f"(voltage-limited, with backtracking on the residual) cannot converge when an element's "
                f"voltage must move more than {NEWTON_MAX_ITERATIONS} iterations × the voltage limit "
                f"{NEWTON_VOLTAGE_LIMIT_V:g} V = {NEWTON_MAX_ITERATIONS * NEWTON_VOLTAGE_LIMIT_V:g} V in "
                f"one solve (from the last solution, or from 0 V at the operating point), even on a "
                f"linear table (a node's last full update above the limit: it was still travelling); it "
                f"can also fail on a table with no solution in this circuit (a flat end driven past its "
                f"current), on a non-monotonic table (several roots, or a residual minimum that is not a "
                f"root) and, rarely, on slow progress across many table segments: check those tables")


def _check_operating_point(circuit: Circuit, devices: Sequence[Device]) -> None:
    """Name the elements that make the operating point unsolvable (module docstring)."""
    paths = [pth for d in devices for pth in d.dc_paths()]
    parent: Dict[str, str] = {nm: nm for nm in circuit.nodes}
    parent[GROUND] = GROUND

    def find(nm: str) -> str:
        while parent[nm] != nm:
            parent[nm] = parent[parent[nm]]
            nm = parent[nm]
        return nm

    members: Dict[str, List[str]] = defaultdict(list)     # voltage-fixing elements per component
    for pth in paths:
        if not pth.fixes_voltage:
            continue
        ra, rb = find(pth.a), find(pth.b)
        if ra == rb:
            loop = members[ra] + [pth.element]
            raise CircuitError(
                f"the initial operating point is singular: {pth.element!r} closes a loop of branches "
                f"that fix a voltage at DC (the loop is among: {', '.join(loop)}): voltage sources, "
                f"inductors without "
                f"an initial current (shorts at DC) and capacitors with an initial voltage; give "
                f"an inductor an initial current i0_a, or remove a capacitor's v0_v")
        parent[ra] = rb
        members[rb].extend(members.pop(ra, []) + [pth.element])
    for pth in paths:
        if not pth.fixes_voltage:
            parent[find(pth.a)] = find(pth.b)
    ground = find(GROUND)
    attached: Dict[str, List[str]] = defaultdict(list)
    for e in circuit.elements:
        for t in dict.fromkeys(e.terminals()):
            attached[t].append(e.name)
    for nm in circuit.nodes:
        if find(nm) != ground:
            raise CircuitError(
                f"the initial operating point leaves node {nm!r} undetermined: no resistor, table "
                f"conductance, line, voltage source, inductor without an initial current or capacitor "
                f"with an initial voltage connects it to ground (attached: {', '.join(attached[nm])})")


# Element types whose devices live in other modules register themselves when imported; importing
# them here makes ``simulate`` work for every IR element without the caller importing them. They
# import this module, which is complete by this line, so the cycle is harmless in either order.
from coppernicus.engine.si import mtl as _mtl  # noqa: E402,F401
from coppernicus.engine.si import tline as _tline  # noqa: E402,F401
